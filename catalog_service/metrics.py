from fastapi import Response
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST

# Счётчик: сколько всего пришло запросов (растёт только вверх)
REQUESTS_TOTAL = Counter(
    "http_requests_total",
    "Количество HTTP-запросов",
    ["method", "endpoint", "status"]
)

# Гистограмма: сколько секунд занял запрос (раскладывает по «корзинам»)
REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "Время обработки HTTP-запроса в секундах",
    ["method", "endpoint"]
)

# Счётчик ошибок
ERRORS_TOTAL = Counter(
    "errors_total",
    "Количество ошибок",
    ["type"]
)


def save_request_metrics(request, status_code, seconds):
    """Записывает метрики одного запроса."""
    # Берём шаблон маршрута (/orders/{order_id}), а не реальный путь (/orders/a1b2c3),
    # иначе на каждый заказ появится своя строчка метрики
    route = request.scope.get("route")
    if route is not None:
        endpoint = route.path
    else:
        endpoint = request.scope["path"]

    REQUESTS_TOTAL.labels(request.method, endpoint, str(status_code)).inc()
    REQUEST_DURATION.labels(request.method, endpoint).observe(seconds)

    if status_code >= 500:
        ERRORS_TOTAL.labels("http_5xx").inc()


def metrics_response():
    """Отдаёт все метрики в текстовом формате Prometheus."""
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)