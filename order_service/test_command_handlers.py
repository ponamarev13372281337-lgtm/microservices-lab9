import os

os.environ["EVENT_DB_PATH"] = "test_handlers.db"
os.environ["KAFKA_ENABLED"] = "false"  # в этом тесте Kafka не нужна
if os.path.exists("test_handlers.db"):
    os.remove("test_handlers.db")

import event_store
from order_aggregate import BusinessRuleError, OrderNotFoundError
from command_handlers import handle_create, handle_pay, handle_cancel

event_store.init_db()

# Создать -> оплатить -> отменить
handle_create("a1", "ivan", ["phone"], 500.0)
handle_pay("a1")
handle_cancel("a1", "передумал")
events = event_store.load_events("a1")
print([e["eventType"] for e in events])
assert [e["eventType"] for e in events] == ["OrderCreated", "OrderPaid", "OrderCancelled"]

# Повторная отмена должна быть отклонена, а событий не должно прибавиться
try:
    handle_cancel("a1", "ещё раз")
    raise SystemExit("ОШИБКА: повторная отмена прошла")
except BusinessRuleError as err:
    print("Отклонено:", err)
assert len(event_store.load_events("a1")) == 3

# Оплата несуществующего заказа
try:
    handle_pay("нет-такого")
    raise SystemExit("ОШИБКА: оплата несуществующего заказа прошла")
except OrderNotFoundError as err:
    print("Отклонено:", err)

print("Все проверки пройдены")
os.remove("test_handlers.db")