import os
import json
import time
import pika
from opentelemetry import trace
from opentelemetry.propagate import extract

from logger import logger
from command_handlers import handle_confirm
from order_aggregate import AlreadyConfirmedError, BusinessRuleError, OrderNotFoundError
from event_store import ConcurrencyError

RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "rabbitmq")
EXCHANGE = "payment_events"          # сюда Payment публикует события оплаты
QUEUE = "order_payments_queue"       # своя очередь Order'а

tracer = trace.get_tracer("order")


def confirm_order(order_id):
    """Подтверждает заказ. Несколько попыток: событие может прийти раньше,
    чем Order успел записать OrderPaid (оплата и событие идут параллельно)."""
    for attempt in range(10):
        try:
            handle_confirm(order_id)
            logger.info(f"Заказ {order_id} подтверждён (CONFIRMED) по событию PaymentCompleted")
            return
        except AlreadyConfirmedError:
            # Идемпотентность: повторное событие ничего не меняет
            logger.info(f"Заказ {order_id} уже подтверждён, повторное событие пропущено")
            return
        except (BusinessRuleError, OrderNotFoundError, ConcurrencyError) as e:
            # Заказ ещё не в статусе PAID (или идёт параллельная запись) — ждём и пробуем снова
            last_error = e
            time.sleep(0.5)
    logger.error(f"Не удалось подтвердить заказ {order_id}: {last_error}")


def run_payment_consumer():
    """Бесконечно слушает события оплаты из RabbitMQ (запускается в фоновом потоке)."""
    while True:
        try:
            connection = pika.BlockingConnection(pika.ConnectionParameters(host=RABBITMQ_HOST))
            channel = connection.channel()
            # Своя очередь, привязанная к общему exchange с событиями оплаты
            channel.exchange_declare(exchange=EXCHANGE, exchange_type="fanout", durable=True)
            channel.queue_declare(queue=QUEUE, durable=True)
            channel.queue_bind(queue=QUEUE, exchange=EXCHANGE)

            def callback(ch, method, properties, body):
                data = json.loads(body)
                # Подтверждаем только успешные оплаты, PaymentFailed пропускаем
                if data.get("event") == "PaymentCompleted":
                    # Продолжаем тот же трейс: traceparent положил Payment
                    parent = extract(properties.headers or {})
                    with tracer.start_as_current_span("confirm_order", context=parent) as span:
                        span.set_attribute("order.id", data["orderId"])
                        confirm_order(data["orderId"])
                ch.basic_ack(delivery_tag=method.delivery_tag)

            channel.basic_consume(queue=QUEUE, on_message_callback=callback)
            logger.info("Подписка на события оплаты (RabbitMQ) запущена")
            channel.start_consuming()
        except Exception as e:
            logger.warning(f"Нет связи с RabbitMQ, повтор через 5 секунд: {e}")
            time.sleep(5)
