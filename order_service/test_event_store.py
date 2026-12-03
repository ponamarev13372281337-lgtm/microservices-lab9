import os

# Для проверки используем отдельный временный файл базы,
# чтобы не засорять настоящую базу.
os.environ["EVENT_DB_PATH"] = "test_events.db"
if os.path.exists("test_events.db"):
    os.remove("test_events.db")

import event_store

event_store.init_db()

# Записываем три события одного заказа
e1 = event_store.save_event("order-1", "OrderCreated",
                            {"items": ["phone", "case"], "totalAmount": 1500.0, "userId": "ivan"}, 0)
e2 = event_store.save_event("order-1", "OrderPaid", {}, 1)
e3 = event_store.save_event("order-1", "OrderCancelled", {"reason": "передумал"}, 2)

# Читаем их обратно
events = event_store.load_events("order-1")
print("Событий в хранилище:", len(events))
for e in events:
    print(e["version"], e["eventType"], e["payload"])

assert len(events) == 3
assert [e["version"] for e in events] == [1, 2, 3]
assert events[0]["eventType"] == "OrderCreated"

# Проверяем защиту от одновременной записи:
# пытаемся записать событие с версией 3 ещё раз (она уже занята)
try:
    event_store.save_event("order-1", "OrderPaid", {}, 2)
    print("ОШИБКА: дубликат версии был записан!")
except event_store.ConcurrencyError as err:
    print("Конфликт версий пойман правильно:", err)

# Событий другого заказа не должно быть видно
assert event_store.load_events("order-2") == []

print("Все проверки пройдены")
os.remove("test_events.db")