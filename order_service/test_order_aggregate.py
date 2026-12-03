import os

# Временная база для проверки
os.environ["EVENT_DB_PATH"] = "test_agg.db"
if os.path.exists("test_agg.db"):
    os.remove("test_agg.db")

import event_store
from order_aggregate import rehydrate, BusinessRuleError, OrderNotFoundError

event_store.init_db()


def run_command(order_id, command_name, *args):
    """Мини-версия обработчика команды: загрузить -> восстановить -> проверить -> сохранить."""
    events = event_store.load_events(order_id)      # 1. загрузили события
    order = rehydrate(order_id, events)              # 2. восстановили состояние
    event_type, payload = getattr(order, command_name)(*args)  # 3. проверили правила
    return event_store.save_event(order_id, event_type, payload, order.version)  # 4. сохранили


def expect_error(error_class, order_id, command_name, *args):
    """Проверяет, что команда отклонена и новое событие НЕ записалось."""
    before = len(event_store.load_events(order_id))
    try:
        run_command(order_id, command_name, *args)
        print("ОШИБКА: команда должна была быть отклонена:", command_name)
        raise SystemExit(1)
    except error_class as err:
        after = len(event_store.load_events(order_id))
        assert before == after, "событие не должно записываться"
        print("Отклонено правильно:", err)


# ---- Сценарий 1: создать -> оплатить -> отменить ----
run_command("o1", "create", "ivan", ["phone", "case"], 1500.0)
run_command("o1", "pay")
run_command("o1", "cancel", "передумал")

order = rehydrate("o1", event_store.load_events("o1"))
print("Статус:", order.status, "| версия:", order.version, "| сумма:", order.total_amount)
assert order.status == "CANCELLED"
assert order.version == 3
assert len(event_store.load_events("o1")) == 3

# ---- Сценарий 2: нарушения правил ----
expect_error(BusinessRuleError, "o1", "cancel")               # отмена отменённого
expect_error(BusinessRuleError, "o1", "pay")                  # оплата отменённого
expect_error(OrderNotFoundError, "нет-такого", "pay")         # заказа нет
expect_error(BusinessRuleError, "o1", "create", "ivan", ["x"], 100.0)  # повторное создание

run_command("o2", "create", "anna", ["book"], 300.0)
run_command("o2", "pay")
expect_error(BusinessRuleError, "o2", "pay")                  # двойная оплата

expect_error(BusinessRuleError, "o3", "create", "anna", [], 100.0)     # пустой заказ
expect_error(BusinessRuleError, "o3", "create", "anna", ["x"], -5.0)   # сумма <= 0

print("Все проверки пройдены")
os.remove("test_agg.db")