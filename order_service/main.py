import os
import uuid
import atexit
import threading
import requests
from typing import Optional
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel
import time
from logger import logger

from event_store import init_db, load_events, load_all_events, ConcurrencyError
from order_aggregate import BusinessRuleError, OrderNotFoundError
from command_handlers import handle_create, handle_pay, handle_cancel
import read_model
from projection import run_projection_consumer
from payment_consumer import run_payment_consumer
from order_client_cb import client
from tracing import setup_tracing
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from metrics import save_request_metrics, metrics_response, ERRORS_TOTAL
from prometheus_client import Counter

# Создание экземпляра приложения
app = FastAPI(
    title="Order Service",
    description="Сервис заказов: CQRS + Event Sourcing (команды и запросы).",
    version="4.0.0",
    root_path="/order"
)

# Трассировка: span на каждый входящий запрос
tracer = setup_tracing("order")
FastAPIInstrumentor.instrument_app(app, excluded_urls="metrics", exclude_spans=["receive", "send"])

# Бизнес-метрики: сколько заказов создано, оплачено и отменено
ORDERS_CREATED = Counter("orders_created_total", "Сколько заказов создано")
ORDERS_PAID = Counter("orders_paid_total", "Сколько заказов оплачено")
ORDERS_CANCELLED = Counter("orders_cancelled_total", "Сколько заказов отменено")

INSTANCE_NAME = os.getenv("INSTANCE_NAME", "order-service")
CONSUL_HOST = os.getenv("CONSUL_HOST", "consul")


# Регистрация в Consul
def register_in_consul():
    payload = {
        "Name": "order-service",
        "ID": INSTANCE_NAME,
        "Address": INSTANCE_NAME,
        "Port": 8000,
    }
    try:
        requests.put(
            f"http://{CONSUL_HOST}:8500/v1/agent/service/register",
            json=payload,
            timeout=5
        )
        logger.info("Зарегистрирован в Consul")
    except requests.RequestException as e:
        logger.warning(f"Не удалось зарегистрироваться в Consul: {e}")


def deregister_from_consul():
    try:
        requests.put(
            f"http://{CONSUL_HOST}:8500/v1/agent/service/deregister/{INSTANCE_NAME}",
            timeout=5
        )
        logger.info("Удален из Consul")
    except requests.RequestException:
        pass


register_in_consul()
atexit.register(deregister_from_consul)

# Создаём таблицу событий при запуске сервиса
init_db()

# Создаём таблицу read-модели
read_model.init_read_db()

# Запускаем в фоне подписку на Kafka: она обновляет read-модель
threading.Thread(target=run_projection_consumer, daemon=True).start()

# Запускаем в фоне подписку на события оплаты из RabbitMQ: она подтверждает заказы (CONFIRMED)
threading.Thread(target=run_payment_consumer, daemon=True).start()

# Записываем в лог каждый запрос
@app.middleware("http")
async def log_requests(request: Request, call_next):
    # Запросы Prometheus к /metrics не логируем и не считаем
    if request.scope["path"] == "/metrics":
        return await call_next(request)

    start = time.time()
    response = await call_next(request)
    seconds = time.time() - start
    duration = round(seconds * 1000)

    # Метрики: счётчик запросов, время ответа, ошибки
    save_request_metrics(request, response.status_code, seconds)

    text = f"{request.method} {request.scope['path']} - {response.status_code} ({duration} мс)"
    if response.status_code >= 500:
        logger.error(text)
    elif response.status_code >= 400:
        logger.warning(text)
    else:
        logger.info(text)

    return response

# Метрики для Prometheus
@app.get("/metrics", include_in_schema=False)
def metrics():
    return metrics_response()

# Проверка заголовков пользователя от API Gateway (вместо локальной проверки JWT)
def get_gateway_user(request: Request):
    user_id = request.headers.get("x-user-id")
    role = request.headers.get("x-user-role", "")

    if not user_id:
        raise HTTPException(status_code=401, detail="Отсутствует заголовок X-User-Id от Gateway")

    if role not in ("user", "admin"):
        raise HTTPException(status_code=403, detail="Недостаточно прав для работы с заказами")

    return user_id, role


# Описание тел запросов
class OrderIn(BaseModel):
    product_ids: list[str]
    total_amount: Optional[float] = None  # если не указана, посчитаем сами
    simulate_payment_failure: bool = False  # для демонстрации ошибки оплаты

class CancelIn(BaseModel):
    reason: Optional[str] = None


# Преобразование ошибок в ответы HTTP
def run_command(command, *args):
    """Выполняет команду и превращает наши ошибки в понятные ответы HTTP."""
    try:
        return command(*args)
    except OrderNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except BusinessRuleError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ConcurrencyError as e:
        raise HTTPException(status_code=409, detail=f"Конфликт версий, повторите запрос: {e}")


@app.post("/orders", status_code=201, tags=["Commands"], summary="Создать заказ")
def create_order(body: OrderIn, request: Request):
    user_id, _role = get_gateway_user(request)

    # Свой span: вся бизнес-логика создания заказа
    with tracer.start_as_current_span("create_order") as span:
        # Если сумму не передали, считаем её сами: 500 за каждый товар
        total_amount = body.total_amount
        if total_amount is None:
            total_amount = 500.0 * len(body.product_ids)

        # 16 hex-символов: при 8 символах на нагрузочном тесте случилось совпадение номеров (1 на ~7300 заказов)
        order_id = uuid.uuid4().hex[:16]
        span.set_attribute("order.id", order_id)

        event = run_command(handle_create, order_id, user_id, body.product_ids, total_amount)
        logger.info(f"Заказ {order_id} создан, сумма {total_amount}")
        ORDERS_CREATED.inc()  

        # Сразу оплачиваем заказ через Payment Service (gRPC)
        payment = client.check_payment(order_id, total_amount, body.simulate_payment_failure)
        span.set_attribute("payment.status", payment["status"])

        if payment["status"] == "SUCCESS":
            run_command(handle_pay, order_id)
            ORDERS_PAID.inc()
            logger.info(f"Заказ {order_id} оплачен, транзакция {payment['transaction_id']}")
        else:
            logger.warning(f"Заказ {order_id} не оплачен: {payment['message']}")
            ERRORS_TOTAL.labels("payment").inc() 

        return {"orderId": order_id, "event": event, "payment": payment}


@app.post("/orders/{order_id}/pay", tags=["Commands"], summary="Оплатить заказ")
def pay_order(order_id: str, request: Request):
    get_gateway_user(request)
    event = run_command(handle_pay, order_id)
    ORDERS_PAID.inc()
    return {"orderId": order_id, "event": event}


@app.post("/orders/{order_id}/cancel", tags=["Commands"], summary="Отменить заказ")
def cancel_order(order_id: str, request: Request, body: Optional[CancelIn] = None):
    get_gateway_user(request)
    reason = "Отмена по запросу"
    if body is not None and body.reason:
        reason = body.reason
    event = run_command(handle_cancel, order_id, reason)
    ORDERS_CANCELLED.inc()
    return {"orderId": order_id, "event": event}


# Просмотр Event Store (для отладки и демонстрации на защите)
@app.get("/orders/{order_id}/events", tags=["Event Store"], summary="События одного заказа")
def get_order_events(order_id: str):
    events = load_events(order_id)
    if len(events) == 0:
        raise HTTPException(status_code=404, detail=f"Для заказа {order_id} нет событий")
    return {"orderId": order_id, "events": events}


@app.get("/events", tags=["Event Store"], summary="Все события в хранилище")
def get_all_events():
    return {"events": load_all_events()}


# ЗАПРОСЫ (Read Side): читаем ТОЛЬКО из read-модели
@app.get("/orders", tags=["Queries"], summary="Все заказы текущего пользователя")
def list_orders(request: Request):
    user_id, _role = get_gateway_user(request)
    orders = read_model.list_orders(user_id)
    return {"username": user_id, "orders": orders}


@app.get("/orders/{order_id}", tags=["Queries"], summary="Один заказ из read-модели")
def get_order(order_id: str, request: Request):
    user_id, _role = get_gateway_user(request)
    order = read_model.get_order(order_id)
    # Чужой заказ показываем так же, как несуществующий
    if order is None or order["username"] != user_id:
        raise HTTPException(
            status_code=404,
            detail=f"Заказ {order_id} не найден в read-модели (возможно, она ещё не обновилась)"
        )
    return order


# Служебное: пересобрать read-модель из Event Store
@app.post("/read-model/rebuild", tags=["Event Store"], summary="Пересобрать read-модель из событий")
def rebuild_read_model():
    count = 0
    for event in load_all_events():
        read_model.apply_event(event)
        count += 1
    return {"processedEvents": count}