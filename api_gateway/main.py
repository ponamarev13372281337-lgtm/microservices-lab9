import os
import time
import random
from typing import Any, Optional

import jwt
import requests
from fastapi import Body, FastAPI, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool
from logger import logger
from metrics import save_request_metrics, metrics_response
from tracing import setup_tracing
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.requests import RequestsInstrumentor


app = FastAPI(title="API Gateway")

# Трассировка: span на каждый входящий запрос и на каждый запрос к другим сервисам
tracer = setup_tracing("gateway")
FastAPIInstrumentor.instrument_app(app, excluded_urls="metrics", exclude_spans=["receive", "send"])
RequestsInstrumentor().instrument()

# Секретный ключ для проверки подписи JWT 
SECRET_KEY = os.getenv("JWT_SECRET") or os.getenv("SECRET_KEY") or "dev-secret-change-in-env"
ALGORITHM = "HS256"  # Ожидаемый алгоритм подписи токена

# Адреса внутренних микросервисов по имени из пути 
SERVICE_URLS = {
    "auth": os.getenv("AUTH_URL", "http://auth-service:8000"),
    "catalog": os.getenv("CATALOG_URL", "http://catalog-1:8000"),
    "order": os.getenv("ORDER_URL", "http://order-service:8000"),
    "analytics": os.getenv("ANALYTICS_URL", "http://analytics-service:8000"),
}

# Consul: из него берём живые инстансы каталога
CONSUL_HOST = os.getenv("CONSUL_HOST", "consul")


def get_service_urls(service):
    """Список адресов, куда можно отправить запрос.
    Для catalog — только здоровые инстансы из Consul (service discovery), в случайном порядке."""
    if service == "catalog":
        try:
            resp = requests.get(
                f"http://{CONSUL_HOST}:8500/v1/health/service/catalog-service",
                params={"passing": "true"},  # только инстансы, у которых health check зелёный
                timeout=2,
            )
            urls = [f"http://{item['Service']['Address']}:{item['Service']['Port']}" for item in resp.json()]
            if urls:
                random.shuffle(urls)  # простая балансировка нагрузки между инстансами
                return urls
        except requests.RequestException as e:
            logger.warning(f"Consul недоступен, берём адрес каталога из настроек: {e}")
    return [SERVICE_URLS[service]]


# Маршруты, куда можно попасть без JWT-токена
PUBLIC_PATHS = {
    "/auth/register",
    "/auth/login",
    "/auth/docs",
    "/auth/openapi.json",
    "/docs",
    "/openapi.json",
}


# Лимиты берём из .env (для нагрузочного теста их поднимаем), по умолчанию как в ЛР7
GENERAL_LIMIT = int(os.getenv("RATE_LIMIT_GENERAL", "100"))
LOGIN_LIMIT = int(os.getenv("RATE_LIMIT_LOGIN", "5"))
WINDOW_SECONDS = 15 * 60
rate_buckets = {}  # Счётчики в памяти


def check_rate_limit(client_ip: str, full_path: str):
    now = time.time()

    # Для /auth/login отдельный строгий счётчик
    if full_path == "/auth/login":
        limit = LOGIN_LIMIT
        bucket_key = f"login:{client_ip}"
    else:
        limit = GENERAL_LIMIT
        bucket_key = f"all:{client_ip}"

    # Создаём или обновляем окно, если счётчика ещё нет или время окна вышло
    bucket = rate_buckets.get(bucket_key)
    if bucket is None or now >= bucket["reset_at"]:
        bucket = {"count": 0, "reset_at": now + WINDOW_SECONDS}
        rate_buckets[bucket_key] = bucket

    reset_ts = int(bucket["reset_at"])

    # Если лимит исчерпан — отдаём 429 и заголовки X-RateLimit-*
    if bucket["count"] >= limit:
        headers = {
            "X-RateLimit-Limit": str(limit),
            "X-RateLimit-Remaining": "0",
            "X-RateLimit-Reset": str(reset_ts),
        }
        raise HTTPException(
            status_code=429,
            detail="Слишком много запросов, попробуйте позже",
            headers=headers,
        )

    # Засчитываем запрос и возвращаем актуальные заголовки лимита
    bucket["count"] += 1
    remaining = max(0, limit - bucket["count"])
    return {
        "X-RateLimit-Limit": str(limit),
        "X-RateLimit-Remaining": str(remaining),
        "X-RateLimit-Reset": str(reset_ts),
    }


def check_jwt(auth_header: str, raw_token: Optional[str] = None):
    token = None

    # Приоритет у query-параметра token 
    if raw_token and raw_token.strip():
        val = raw_token.strip()
        token = val.split(" ", 1)[1].strip() if val.startswith("Bearer ") else val
    elif auth_header and auth_header.startswith("Bearer "):
        token = auth_header.split(" ", 1)[1].strip()

    if not token:
        raise HTTPException(status_code=401, detail="Требуется токен Bearer")

    # Проверяем подпись (HS256) и срок жизни (exp)
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Срок действия токена истёк")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Невалидный токен")

    # Достаём идентификатор пользователя и роль (по умолчанию "user")
    user_id = payload.get("sub")
    role = payload.get("role", "user")
    if not user_id:
        raise HTTPException(status_code=401, detail="В токене нет userId (sub)")

    return str(user_id), str(role)


async def _forward(
    method: str,
    service: str,
    path: str,
    request: Request,
    token: Optional[str] = None,
):
    # Проверяем, что запрашиваемый микросервис известен шлюзу
    if service not in SERVICE_URLS:
        raise HTTPException(status_code=404, detail="Неизвестный сервис")

    full_path = f"/{service}/{path}" if path else f"/{service}"
    client_ip = request.client.host if request.client else "unknown"

    # Проверяем rate limit до проксирования во внутренний сервис
    rate_headers = check_rate_limit(client_ip, full_path)

    # Копируем заголовки и убираем Host, чтобы корректно обратиться к целевому сервису
    forward_headers = dict(request.headers)
    forward_headers.pop("host", None)

    # Для защищённых маршрутов валидируем JWT и прокидываем контекст пользователя в заголовках
    if full_path not in PUBLIC_PATHS:
        user_id, role = check_jwt(request.headers.get("authorization", ""), token)
        forward_headers["X-User-Id"] = user_id
        forward_headers["X-User-Role"] = role

    # Тело запроса и query-параметры (без служебного token)
    raw_body = await request.body()
    query_params = {k: v for k, v in request.query_params.items() if k != "token"}

    # Пробуем инстансы по очереди: если один не ответил — идём к следующему (отказоустойчивость)
    # requests — синхронная библиотека. Если вызвать её прямо в async-функции, она «заморозит»
    # весь Gateway, пока ждёт ответа, и запросы пойдут строго по одному (узкое место из k6-теста).
    # run_in_threadpool выполняет вызов в отдельном потоке, и Gateway обслуживает запросы параллельно.
    resp = None
    service_urls = await run_in_threadpool(get_service_urls, service)
    for base_url in service_urls:
        target_url = f"{base_url}/{path}" if path else base_url
        try:
            resp = await run_in_threadpool(
                requests.request,
                method=method,
                url=target_url,
                params=query_params,
                headers=forward_headers,
                data=raw_body,
                timeout=10,
            )
            break
        except requests.RequestException as e:
            logger.warning(f"{base_url} не ответил, пробуем следующий инстанс: {e}")

    if resp is None:
        logger.error(f"Сервис {service} недоступен: ни один инстанс не ответил")
        raise HTTPException(status_code=502, detail=f"Сервис {service} недоступен")

    # Возвращаем клиенту ответ сервиса вместе с заголовками X-RateLimit-*
    return Response(
        content=resp.content,
        status_code=resp.status_code,
        headers={
            "Content-Type": resp.headers.get("Content-Type", "application/json"),
            **rate_headers,
        },
    )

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

# Общие прокси-маршруты для основных HTTP-методов ко всем сервисам
@app.get("/{service}/{path:path}", operation_id="proxy_get")
async def proxy_get(service: str, path: str, request: Request, token: Optional[str] = None):
    return await _forward("GET", service, path, request, token)


@app.post("/{service}/{path:path}", operation_id="proxy_post")
async def proxy_post(
    service: str,
    path: str,
    request: Request,
    body: Optional[Any] = Body(default=None),
    token: Optional[str] = None,
):
    return await _forward("POST", service, path, request, token)


@app.put("/{service}/{path:path}", operation_id="proxy_put")
async def proxy_put(
    service: str,
    path: str,
    request: Request,
    body: Optional[Any] = Body(default=None),
    token: Optional[str] = None,
):
    return await _forward("PUT", service, path, request, token)


@app.delete("/{service}/{path:path}", operation_id="proxy_delete")
async def proxy_delete(service: str, path: str, request: Request, token: Optional[str] = None):
    return await _forward("DELETE", service, path, request, token)


@app.patch("/{service}/{path:path}", operation_id="proxy_patch")
async def proxy_patch(
    service: str,
    path: str,
    request: Request,
    body: Optional[Any] = Body(default=None),
    token: Optional[str] = None,
):
    return await _forward("PATCH", service, path, request, token)