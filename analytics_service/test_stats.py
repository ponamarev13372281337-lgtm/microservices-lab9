import os

os.environ["ANALYTICS_DB_PATH"] = "test_analytics.db"
if os.path.exists("test_analytics.db"):
    os.remove("test_analytics.db")

import stats
from consumer import handle_message

stats.init_db()

# Пустая статистика
empty = stats.get_summary()
print("Пустая статистика:", empty)
assert empty["totalOrders"] == 0
assert empty["averageOrderAmount"] == 0


def make(order_id, event_type, version, payload=None):
    return {"eventId": f"{order_id}-{version}", "orderId": order_id, "eventType": event_type,
            "payload": payload or {}, "timestamp": "2026-01-01T00:00:00", "version": version}


events = [
    make("o1", "OrderCreated", 1, {"userId": "ivan", "items": ["a"], "totalAmount": 1000.0}),
    make("o1", "OrderPaid", 2),
    make("o2", "OrderCreated", 1, {"userId": "ivan", "items": ["b"], "totalAmount": 300.0}),
    make("o2", "OrderPaid", 2),
    make("o2", "OrderCancelled", 3),
    make("o3", "OrderCreated", 1, {"userId": "anna", "items": ["c"], "totalAmount": 50.0}),
    make("o4", "OrderCreated", 1, {"userId": "anna", "items": ["d"], "totalAmount": 650.0}),
]

for event in events:
    handle_message(event)

summary = stats.get_summary()
print("Статистика:", summary)
assert summary["totalOrders"] == 4
assert summary["ordersByStatus"] == {"CREATED": 2, "PAID": 1, "CANCELLED": 1}
assert summary["paidOrdersAmount"] == 1000.0
assert summary["averageOrderAmount"] == 500.0

# Повторная доставка тех же событий не меняет результат
for event in events:
    handle_message(event)
assert stats.get_summary() == summary

print("Все проверки пройдены")
os.remove("test_analytics.db")