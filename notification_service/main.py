import os
import json
import time
import pika
from logger import logger
from tracing import setup_tracing
from opentelemetry.propagate import extract
from prometheus_client import Counter, start_http_server

# Трассировка: Notification отправляет свои span'ы в Jaeger
tracer = setup_tracing("notification")

# Метрика: сколько уведомлений отправлено, по типу события
NOTIFICATIONS_TOTAL = Counter("notifications_sent_total", "Сколько уведомлений отправлено", ["event"])

# Получение хоста RabbitMQ из переменных окружения 
RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "rabbitmq")

def get_rabbitmq_connection():
    """Установка соединения с брокером сообщений RabbitMQ."""
    params = pika.ConnectionParameters(host=RABBITMQ_HOST)
    return pika.BlockingConnection(params)

def start_consuming():
    """
    Основной цикл потребителя для Notification Service.
    Сервис оформлен как независимый контейнер, подписанный на очередь уведомлений.
    """
    while True:
        try:
            connection = get_rabbitmq_connection()
            channel = connection.channel()
            
            # Объявляем очередь 'notifications_queue', куда поступают 
            # события успешной оплаты или отмены заказа 
            channel.queue_declare(queue="notifications_queue", durable=True)
            # Привязываем свою очередь к exchange с событиями оплаты (Payment публикует туда)
            channel.exchange_declare(exchange="payment_events", exchange_type="fanout", durable=True)
            channel.queue_bind(queue="notifications_queue", exchange="payment_events")

            def callback(ch, method, properties, body):
                """Обработчик входящих событий для отправки уведомлений."""
                data = json.loads(body)
                message = data.get("message", "Нет текста уведомления")
                event_type = data.get("event", "Notification")
                
                # Достаём номер трейса из заголовков сообщения (их положил Payment)
                headers = properties.headers or {}
                parent = extract(headers)

                # Свой span, продолжаем тот же трейс
                with tracer.start_as_current_span("send_notification", context=parent) as span:
                    span.set_attribute("notification.event", event_type)
                    # Логирование в консоль информации об уведомлении
                    logger.info(f"Получено событие '{event_type}': {message}")
                    NOTIFICATIONS_TOTAL.labels(event_type).inc()
                    
                # Подтверждение успешной обработки сообщения брокеру 
                ch.basic_ack(delivery_tag=method.delivery_tag)

            # Подписка на очередь уведомлений
            channel.basic_consume(queue="notifications_queue", on_message_callback=callback)
            logger.info("Ожидание уведомлений...")
            channel.start_consuming()

        # Перехват ошибки (любые)
        except Exception as e:
            # Механизм отказоустойчивости при старте брокера 
            logger.warning(f"Ошибка подключения к RabbitMQ, повтор через 5 сек: {e}")
            time.sleep(5)

if __name__ == "__main__":
    # HTTP-сервер только для /metrics, чтобы Prometheus мог забирать метрики
    start_http_server(8000)
    start_consuming()