import time
import threading
from fastapi import FastAPI, Request

from stats import init_db, get_summary
from consumer import run_consumer
from logger import logger
from metrics import save_request_metrics, metrics_response
from tracing import setup_tracing
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

# Адреса документации заданы вручную, чтобы они работали через API Gateway
# по адресу http://localhost/analytics/docs
app = FastAPI(
    title="Analytics Service",
    description="Сервис аналитики: читает события заказов из Kafka и строит статистику.",
    version="1.0.0",
    docs_url="/analytics/docs",
    openapi_url="/analytics/openapi.json",
)

# Трассировка: span на каждый входящий запрос
tracer = setup_tracing("analytics")
FastAPIInstrumentor.instrument_app(app, excluded_urls="metrics", exclude_spans=["receive", "send"])

# Создаём таблицу при запуске
init_db()

# Запускаем в фоне подписку на Kafka
threading.Thread(target=run_consumer, daemon=True).start()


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

@app.get("/summary", tags=["Analytics"], summary="Сводная статистика по заказам")
def summary():
    return get_summary()