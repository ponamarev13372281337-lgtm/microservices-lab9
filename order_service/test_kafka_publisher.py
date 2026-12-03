import os

# Проверяем логику отправки на "поддельном" producer, настоящая Kafka не нужна
os.environ["KAFKA_ENABLED"] = "true"

import kafka_publisher


class FakeFuture:
    def get(self, timeout=None):
        return "ok"


class FakeProducer:
    def __init__(self):
        self.sent = []

    def send(self, topic, key, value):
        self.sent.append((topic, key, value))
        return FakeFuture()


class BrokenProducer:
    def send(self, topic, key, value):
        raise RuntimeError("Kafka недоступна")


event = {"eventId": "e-1", "orderId": "o-1", "eventType": "OrderCreated",
         "payload": {}, "timestamp": "2026-01-01T00:00:00", "version": 1}

# 1. Успешная отправка
fake = FakeProducer()
kafka_publisher._producer = fake
assert kafka_publisher.publish_event(event) is True
topic, key, value = fake.sent[0]
print("Топик:", topic, "| ключ:", key)
assert topic == "orders-events"
assert key == "o-1"
assert value == event

# 2. Kafka недоступна: ошибка не должна падать наружу
kafka_publisher._producer = BrokenProducer()
assert kafka_publisher.publish_event(event) is False

print("Все проверки пройдены")