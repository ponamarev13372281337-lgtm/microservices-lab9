import os
import json
from logger import logger

# Адрес Kafka внутри Docker-сети и имя топика.
# Значения по умолчанию подходят для нашего docker-compose.
KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")
KAFKA_TOPIC = os.getenv("KAFKA_TOPIC", "orders-events")

# Переключатель: "false" отключает отправку (нужно для локальных тестов без Kafka)
KAFKA_ENABLED = os.getenv("KAFKA_ENABLED", "true").lower() == "true"

# Здесь будет храниться созданный производитель сообщений (producer).
# Сначала его нет, мы создадим его при первой отправке.
_producer = None


def get_producer():
    """Создаёт producer при первом обращении и дальше использует его же."""
    global _producer
    if _producer is None:
        # Импорт внутри функции: так остальной код можно запускать без библиотеки Kafka
        from kafka import KafkaProducer

        _producer = KafkaProducer(
            bootstrap_servers=KAFKA_BOOTSTRAP,
            # Значение (событие) превращаем из словаря в байты JSON
            value_serializer=lambda value: json.dumps(value, ensure_ascii=False).encode("utf-8"),
            # Ключ (номер заказа) превращаем из текста в байты
            key_serializer=lambda key: key.encode("utf-8"),
        )
    return _producer


def publish_event(event):
    """
    Отправляет событие в Kafka-топик.
    Возвращает True, если Kafka подтвердила получение, иначе False.
    Событие уже сохранено в Event Store, поэтому ошибка Kafka
    не должна ломать выполнение команды: мы только пишем её в лог.
    """
    if not KAFKA_ENABLED:
        return False

    try:
        producer = get_producer()
        # Ключ = номер заказа. Все события одного заказа попадают в одну
        # часть топика (partition), поэтому их порядок сохраняется.
        future = producer.send(KAFKA_TOPIC, key=event["orderId"], value=event)
        # Ждём подтверждения от Kafka (не дольше 10 секунд)
        future.get(timeout=10)
        logger.info(f"Событие {event['eventType']} (заказ {event['orderId']}) отправлено в Kafka")
        return True
    except Exception as e:
        logger.error(f"Не удалось отправить событие в Kafka: {e}")
        return False