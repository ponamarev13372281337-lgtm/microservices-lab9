import os
import json
from concurrent import futures
import time
import grpc
import pika

# Импортируем сгенерированные gRPC файлы
import payment_pb2
import payment_pb2_grpc
from logger import logger
from tracing import setup_tracing
from opentelemetry.propagate import inject, extract
from prometheus_client import Counter, start_http_server

# Трассировка: Payment отправляет свои span'ы в Jaeger
tracer = setup_tracing("payment")

# Метрики Payment
PAYMENTS_TOTAL = Counter("payments_total", "Сколько платежей обработано", ["status"])
ERRORS_TOTAL = Counter("errors_total", "Количество ошибок", ["type"])

# Адрес брокера RabbitMQ
RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "rabbitmq")


def send_notification(order_id, event, text):
    """Публикует событие оплаты в exchange payment_events (тип fanout).
    Fanout раздаёт копию сообщения во ВСЕ привязанные очереди:
    notifications_queue (Notification) и order_payments_queue (Order подтверждает заказ)."""
    message = {"event": event, "orderId": order_id, "message": text}
    # Кладём номер трейса (traceparent) в заголовки сообщения RabbitMQ
    headers = {}
    inject(headers)
    try:
        connection = pika.BlockingConnection(pika.ConnectionParameters(host=RABBITMQ_HOST))
        channel = connection.channel()
        channel.exchange_declare(exchange="payment_events", exchange_type="fanout", durable=True)
        channel.basic_publish(
            exchange="payment_events",
            routing_key="",  # для fanout ключ не нужен
            body=json.dumps(message, ensure_ascii=False),
            # delivery_mode=2: сообщение переживёт перезапуск RabbitMQ
            properties=pika.BasicProperties(delivery_mode=2, headers=headers)
        )
        connection.close()
        logger.info(f"Уведомление {event} по заказу {order_id} отправлено в RabbitMQ")
    except Exception as e:
        # Оплату из-за уведомления не ломаем, только пишем ошибку
        logger.error(f"Не удалось отправить уведомление по заказу {order_id}: {e}")
        ERRORS_TOTAL.labels("rabbitmq").inc()



class PaymentServicer(payment_pb2_grpc.PaymentServiceServicer):
    """Реализация gRPC-сервера для обработки платежей."""
    
    def CheckPaymentStatus(self, request, context):
        order_id = request.order_id
        amount = request.amount
        simulate_failure = request.simulate_failure

        # Достаём номер трейса, который Order положил в метаданные gRPC
        headers = dict(context.invocation_metadata())
        parent = extract(headers)

        # Свой span, продолжаем трейс Order'а
        with tracer.start_as_current_span("process_payment", context=parent) as span:
            span.set_attribute("order.id", order_id)
            logger.info(f"Получен запрос для заказа: {order_id}, сумма: {amount}, симуляция сбоя: {simulate_failure}")

            # Шаг 2 требований: если флаг simulate_failure установлен в true, имитируем сбой
            if simulate_failure:
                logger.error(f"Имитация сбоя для заказа {order_id}: возвращаем статус UNAVAILABLE")
                send_notification(order_id, "PaymentFailed", f"Оплата заказа {order_id} не прошла")
                PAYMENTS_TOTAL.labels("failed").inc()
                ERRORS_TOTAL.labels("payment_failed").inc()
                # Возвращаем gRPC-ошибку (код UNAVAILABLE), чтобы клиент сработал как при падении сервиса
                context.abort(grpc.StatusCode.UNAVAILABLE, "Платежный шлюз временно недоступен (симуляция сбоя)")

            # Успешный сценарий обработки платежа
            transaction_id = f"txn_{order_id[:8]}_{int(time.time())}"
            logger.info(f"Оплата для заказа {order_id} успешно проведена. Транзакция: {transaction_id}")
            send_notification(order_id, "PaymentCompleted", f"Заказ {order_id} оплачен на сумму {amount}")
            PAYMENTS_TOTAL.labels("success").inc()

            return payment_pb2.PaymentResponse(
                transaction_id=transaction_id,
                status="SUCCESS",
                message="Платёж успешно обработан через gRPC"
            )

def serve():
    # У Payment нет HTTP, поэтому для Prometheus поднимаем маленький HTTP-сервер с /metrics
    start_http_server(8000)

    # Создаем gRPC-сервер с пулом потоков на 10 воркеров
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    
    # Регистрируем наш сервис в сервере
    payment_pb2_grpc.add_PaymentServiceServicer_to_server(PaymentServicer(), server)
    
    # Запускаем сервер на порту 50051
    server.add_insecure_port('[::]:50051')
    server.start()
    logger.info("Сервер запущен и слушает порт 50051...")
    
    try:
        server.wait_for_termination()
    except KeyboardInterrupt:
        logger.info("Остановка сервера...")

if __name__ == '__main__':
    serve()