import os
import uuid
import atexit
import psycopg2
from psycopg2.extras import RealDictCursor
import requests
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel
import time
from logger import logger
from metrics import save_request_metrics, metrics_response
from tracing import setup_tracing
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

app = FastAPI(
    title="Catalog Service",
    description="Сервис каталога товаров. Полный CRUD: создать, прочитать, изменить, удалить.",
    version="1.0.0",
    root_path="/catalog"  # Префикс пути при работе за шлюзом/прокси
)

# Трассировка: span на каждый входящий запрос
tracer = setup_tracing("catalog")
FastAPIInstrumentor.instrument_app(app, excluded_urls="metrics", exclude_spans=["receive", "send"])

# Настройки экземпляра, Consul и адрес базы PostgreSQL из переменных окружения
INSTANCE_NAME = os.getenv("INSTANCE_NAME", "catalog-unknown")
CONSUL_HOST = os.getenv("CONSUL_HOST", "consul")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://catalog:catalog@postgres:5432/catalog")


def get_connection():
    # Открываем соединение с PostgreSQL; RealDictCursor отдаёт строки как словари {колонка: значение}
    return psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)

# Таблицу products и стартовые товары создаёт postgres/init.sql при первом запуске базы


def register_in_consul():
    # Регистрируем текущий экземпляр сервиса в Consul (если Consul недоступен — не падаем)
    payload = {
        "Name": "catalog-service",
        "ID": INSTANCE_NAME,
        "Address": INSTANCE_NAME,
        "Port": 8000,
        # Health check: Consul сам каждые 5 секунд проверяет инстанс.
        # Если он не отвечает — инстанс становится «critical», и Gateway перестаёт его выбирать
        "Check": {
            "HTTP": f"http://{INSTANCE_NAME}:8000/metrics",
            "Interval": "5s",
            "Timeout": "2s",
            "DeregisterCriticalServiceAfter": "1m",
        },
    }
    try:
        requests.put(
            f"http://{CONSUL_HOST}:8500/v1/agent/service/register",
            json=payload,
            timeout=5
        )
    except requests.RequestException:
        pass


def deregister_from_consul():
    # Снимаем экземпляр с регистрации в Consul при штатном завершении процесса
    try:
        requests.put(
            f"http://{CONSUL_HOST}:8500/v1/agent/service/deregister/{INSTANCE_NAME}",
            timeout=5
        )
    except requests.RequestException:
        pass


# Регистрация в Consul и хук очистки при выходе
register_in_consul()
atexit.register(deregister_from_consul)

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

# Проверка роли из заголовка, который прокинул API Gateway
def require_admin(request: Request):
    role = request.headers.get("x-user-role", "")
    if role != "admin":
        raise HTTPException(status_code=403, detail="Доступ запрещён: требуется роль admin")


class ProductIn(BaseModel):
    # Модель входных данных для создания и обновления товара
    name: str
    price: float


def product_to_response(p):
    # Добавляем к данным товара идентификатор текущего экземпляра сервиса
    return {**p, "instance_id": INSTANCE_NAME}


@app.get("/products", tags=["Products"], summary="Получить список всех товаров")
def list_products():
    # Чтение всех товаров из БД (без проверки на admin)
    connection = get_connection()
    cursor = connection.cursor()
    cursor.execute("SELECT id, name, price FROM products ORDER BY id")
    rows = cursor.fetchall()
    connection.close()

    products = [dict(row) for row in rows]
    return {"instance_id": INSTANCE_NAME, "products": products}


@app.get("/products/{product_id}", tags=["Products"], summary="Получить один товар по id")
def get_product(product_id: str):
    # Поиск товара по id; если не найден — возвращаем 404
    connection = get_connection()
    cursor = connection.cursor()
    # %s — место для параметра в psycopg2 (в SQLite было ?)
    cursor.execute("SELECT id, name, price FROM products WHERE id = %s", (product_id,))
    row = cursor.fetchone()
    connection.close()

    if row is None:
        raise HTTPException(status_code=404, detail="Товар не найден")

    return product_to_response(dict(row))


@app.post("/products", status_code=201, tags=["Products"], summary="Создать товар")
def create_product(body: ProductIn, request: Request):
    # Создавать товар может только admin (иначе 403 из require_admin)
    require_admin(request)

    product_id = str(uuid.uuid4())[:8]

    connection = get_connection()
    cursor = connection.cursor()
    cursor.execute(
        "INSERT INTO products (id, name, price) VALUES (%s, %s, %s)",
        (product_id, body.name, body.price)
    )
    connection.commit()
    connection.close()

    product = {"id": product_id, "name": body.name, "price": body.price}
    return product_to_response(product)


@app.put("/products/{product_id}", tags=["Products"], summary="Изменить товар")
def update_product(product_id: str, body: ProductIn, request: Request):
    # Изменять товар может только admin
    require_admin(request)

    connection = get_connection()
    cursor = connection.cursor()
    cursor.execute(
        "UPDATE products SET name = %s, price = %s WHERE id = %s",
        (body.name, body.price, product_id)
    )
    connection.commit()
    changed_rows = cursor.rowcount
    connection.close()

    # Если ни одна строка не обновилась — товар с таким id не существует
    if changed_rows == 0:
        raise HTTPException(status_code=404, detail="Товар не найден")

    product = {"id": product_id, "name": body.name, "price": body.price}
    return product_to_response(product)


@app.delete("/products/{product_id}", tags=["Products"], summary="Удалить товар")
def delete_product(product_id: str, request: Request):
    # Удалять товар может только admin
    require_admin(request)

    connection = get_connection()
    cursor = connection.cursor()
    cursor.execute("DELETE FROM products WHERE id = %s", (product_id,))
    connection.commit()
    deleted_rows = cursor.rowcount
    connection.close()

    if deleted_rows == 0:
        raise HTTPException(status_code=404, detail="Товар не найден")

    return {
        "message": f"Товар {product_id} удален",
        "instance_id": INSTANCE_NAME
    }