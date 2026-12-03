import os
import time
import uuid
import atexit
from datetime import datetime, timedelta, timezone
import requests
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel
from passlib.context import CryptContext
import jwt

from logger import logger
from metrics import save_request_metrics, metrics_response
from tracing import setup_tracing
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

# Экземпляр приложения
app = FastAPI(
    title="Auth Service",
    description="Сервис регистрации и входа. Выдаёт JWT-токены.",
    version="1.0.0",
    root_path="/auth",
)

# Трассировка: span на каждый входящий запрос
tracer = setup_tracing("auth")
FastAPIInstrumentor.instrument_app(app, excluded_urls="metrics", exclude_spans=["receive", "send"])

# Хранилище пользователей в памяти: ключ — email, значение — словарь с данными
users_db = {}

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# Секрет берём из переменной окружения
SECRET_KEY = os.getenv("JWT_SECRET") or os.getenv("SECRET_KEY") or "dev-secret-change-in-env"
ALGORITHM = "HS256"

INSTANCE_NAME = os.getenv("INSTANCE_NAME", "auth")
CONSUL_HOST = os.getenv("CONSUL_HOST", "consul")


class RegisterRequest(BaseModel):
    email: str
    password: str
    role: str = "user"


class LoginRequest(BaseModel):
    email: str
    password: str


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def create_token(user_id: str, role: str) -> str:
    # В payload кладём sub (userId), role и время жизни exp
    payload = {
        "sub": user_id,
        "role": role,
        "exp": datetime.now(timezone.utc) + timedelta(hours=1),
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def register_in_consul():
    payload = {
        "Name": "auth-service",
        "ID": INSTANCE_NAME,
        "Address": INSTANCE_NAME,
        "Port": 8000,
    }
    try:
        requests.put(
            f"http://{CONSUL_HOST}:8500/v1/agent/service/register",
            json=payload,
            timeout=5,
        )
    except requests.RequestException:
        pass


def deregister_from_consul():
    try:
        requests.put(
            f"http://{CONSUL_HOST}:8500/v1/agent/service/deregister/{INSTANCE_NAME}",
            timeout=5,
        )
    except requests.RequestException:
        pass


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

@app.post("/register", status_code=201, tags=["Auth"], summary="Регистрация")
def register(body: RegisterRequest):
    if body.email in users_db:
        raise HTTPException(status_code=400, detail="Пользователь с таким email уже существует")

    # Разрешаем только user или admin, остальное приводим к user
    role = body.role if body.role in ("user", "admin") else "user"
    user_id = str(uuid.uuid4())[:8]

    users_db[body.email] = {
        "id": user_id,
        "email": body.email,
        "password_hash": hash_password(body.password),
        "role": role,
    }
    return {"id": user_id, "email": body.email, "role": role, "message": "Пользователь зарегистрирован"}


@app.post("/login", tags=["Auth"], summary="Вход и получение JWT")
def login(body: LoginRequest):
    user = users_db.get(body.email)
    if not user or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Неверный email или пароль")

    token = create_token(user["id"], user["role"])
    return {"access_token": token, "token_type": "bearer"}