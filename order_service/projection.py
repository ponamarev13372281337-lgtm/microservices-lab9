import os
import json
import time
from logger import logger

from read_model import apply_event

KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")
KAFKA_TOPIC = os.getenv("KAFKA_TOPIC", "orders-events")

# Имя группы читателей. Kafka запоминает, до какого сообщения дочитала эта группа.
GROUP_ID = "order-read-model"


def handle_message(event):
    """Обрабатывает одно событие из Kafka. Ошибка в одном событии не должна останавливать чтение."""
    try:
        changed = apply_event(event)
        if changed:
            logger.info(f"Read Model: обработано {event['eventType']} (заказ {event['orderId']}, версия {event['version']})")
        else:
            logger.info(f"Read Model: пропущено {event['eventType']} (заказ {event['orderId']}): уже учтено или заказ неизвестен")
    except Exception as e:
        logger.error(f"Read Model: ошибка при обработке события: {e}")


def run_projection_consumer():
    """Бесконечно читает топик Kafka и обновляет read-модель (запускается в фоновом потоке)."""
    while True:
        try:
            from kafka import KafkaConsumer

            consumer = KafkaConsumer(
                KAFKA_TOPIC,
                bootstrap_servers=KAFKA_BOOTSTRAP,
                group_id=GROUP_ID,
                # Если группа ещё ничего не читала, начинаем с самого начала топика
                auto_offset_reset="earliest",
                # Превращаем байты из Kafka обратно в словарь
                value_deserializer=lambda data: json.loads(data.decode("utf-8")),
            )
            logger.info("Read Model: подписка на Kafka запущена")

            # Цикл ждёт новые сообщения и отдаёт их по одному
            for message in consumer:
                handle_message(message.value)
        except Exception as e:
            logger.warning(f"Read Model: нет связи с Kafka, повтор через 5 секунд: {e}")
            time.sleep(5)