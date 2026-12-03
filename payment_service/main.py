import os
import json
import time
import pika

# Получение хоста RabbitMQ из переменных окружения Docker
RABBITMQ_HOST = os.getenv("RABBITMQ_HOST", "rabbitmq")

def get_rabbitmq_connection():
    """Установка соединения с брокером сообщений RabbitMQ."""
    params = pika.ConnectionParameters(host=RABBITMQ_HOST)
    return pika.BlockingConnection(params)

def publish_event(queue_name: str, message: dict):
    """
    Публикация результатов обработки платежа в брокер.
    """
    connection = get_rabbitmq_connection()
    channel = connection.channel()
    channel.queue_declare(queue=queue_name, durable=True)
    channel.basic_publish(
        # Cортировачный центр, брокер ссылается в него 
        exchange='',
        routing_key=queue_name,
        body=json.dumps(message),
        properties=pika.BasicProperties(delivery_mode=2)
    )
    connection.close()
    print(f"[Payment Service] Опубликовано в '{queue_name}': {message}")

def start_consuming():
    """
    Сервис подписывается на очередь 'order_created_queue' и ждет события от Order Service.
    """
    while True:
        try:
            connection = get_rabbitmq_connection()
            channel = connection.channel()
            channel.queue_declare(queue="order_created_queue", durable=True)

            def callback(ch, method, properties, body):
                """Обработчик входящего сообщения (события создания заказа)."""
                data = json.loads(body)
                order_id = data.get("orderId")
                total_amount = data.get("totalAmount", 0)

                print(f"[Payment Service] Получено событие OrderCreated для заказа {order_id}, сумма: {total_amount}")

                # Имитация бизнес-логики: проверка суммы заказа для реализации сценариев
                if total_amount < 0:
                    # Сценарий с ошибкой: инициирует компенсацию в Order Service
                    print(f"[Payment Service] Оплата отклонена для заказа {order_id}")
                    publish_event("payment_results_queue", {
                        "event": "PaymentFailed",
                        "orderId": order_id,
                        "reason": "Недостаточно средств или отрицательная сумма"
                    })
                else:
                    # Успешный сценарий: подтверждение транзакции
                    transaction_id = "txn_" + order_id[:4]
                    print(f"[Payment Service] Оплата успешна! Транзакция: {transaction_id}")
                    publish_event("payment_results_queue", {
                        "event": "PaymentCompleted",
                        "orderId": order_id,
                        "transactionId": transaction_id
                    })

                # Ручное подтверждение получения сообщения брокеру 
                ch.basic_ack(delivery_tag=method.delivery_tag)

            channel.basic_consume(queue="order_created_queue", on_message_callback=callback)
            print("[Payment Service] Ожидание событий OrderCreated...")
            channel.start_consuming()
        except Exception as e:
            # Механизм повторного подключения при недоступности брокера 
            print(f"[Payment Service] Ошибка подключения к RabbitMQ, повтор через 5 сек: {e}")
            time.sleep(5)

if __name__ == "__main__":
    start_consuming()