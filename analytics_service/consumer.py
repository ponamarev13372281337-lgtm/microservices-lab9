import os
import json
import time

from stats import apply_event
from logger import logger

KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")
KAFKA_TOPIC = os.getenv("KAFKA_TOPIC", "orders-events")

# Своя группа читателей: Kafka хранит прогресс аналитики отдельно от read-модели
GROUP_ID = "analytics-service"


def handle_message(event):
    """Обрабатывает одно событие. Ошибка в одном событии не останавливает чтение."""
    try:
        changed = apply_event(event)
        if changed:
            logger.info(f"Учтено {event['eventType']} (заказ {event['orderId']}, версия {event['version']})")
        else:
            logger.info(f"Пропущено {event['eventType']} (заказ {event['orderId']}): уже учтено")
    except Exception as e:
        logger.error(f"Ошибка при обработке события: {e}")


def run_consumer():
    """Бесконечно читает топик Kafka и обновляет статистику (работает в фоновом потоке)."""
    while True:
        try:
            from kafka import KafkaConsumer

            consumer = KafkaConsumer(
                KAFKA_TOPIC,
                bootstrap_servers=KAFKA_BOOTSTRAP,
                group_id=GROUP_ID,
                # Если группа читает впервые, начинаем с самого начала топика
                auto_offset_reset="earliest",
                value_deserializer=lambda data: json.loads(data.decode("utf-8")),
            )
            logger.info("Подписка на Kafka запущена")

            for message in consumer:
                handle_message(message.value)
        except Exception as e:
            logger.warning(f"Нет связи с Kafka, повтор через 5 секунд: {e}")
            time.sleep(5)