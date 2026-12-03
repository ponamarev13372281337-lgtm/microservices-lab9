import os
import sys
import json
import logging
from datetime import datetime, timezone
from opentelemetry import trace

# Имя сервиса берём из docker-compose
SERVICE_NAME = os.getenv("SERVICE_NAME", "unknown")

def get_trace_id():
    """Номер текущего трейса или пустая строка, если трейса сейчас нет."""
    span_context = trace.get_current_span().get_span_context()
    if span_context.is_valid:
        # trace_id хранится числом, переводим в 32 hex-символа, как в Jaeger
        return format(span_context.trace_id, "032x")
    return ""


class JsonFormatter(logging.Formatter):
    """Превращает запись лога в одну строку JSON."""

    def format(self, record):
        log = {
            "time": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname.lower(),
            "service_name": SERVICE_NAME,
            "trace_id": get_trace_id(),
            "message": record.getMessage(),
        }
        # Если произошла ошибка, добавляем её полный текст
        if record.exc_info:
            log["error"] = self.formatException(record.exc_info)
        return json.dumps(log, ensure_ascii=False)


# Пишем логи в консоль, оттуда их заберёт Promtail
handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JsonFormatter())

# Логгер нашего сервиса
logger = logging.getLogger("app")
logger.setLevel(logging.INFO)
logger.addHandler(handler)

# Сообщения самого uvicorn тоже делаем в JSON
uvicorn_logger = logging.getLogger("uvicorn")
uvicorn_logger.handlers = [handler]

# Обычный лог запросов uvicorn выключаем: запросы пишем сами
logging.getLogger("uvicorn.access").disabled = True

# Сообщения библиотек Kafka и RabbitMQ тоже пишем в JSON
logging.getLogger("kafka").addHandler(handler)
logging.getLogger("pika").addHandler(handler)

# И предупреждения Python
logging.captureWarnings(True)
logging.getLogger("py.warnings").addHandler(handler)