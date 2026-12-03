import os
import json
import uuid
import sqlite3
from datetime import datetime, timezone

# Путь к файлу базы данных с событиями.
DB_PATH = os.getenv("EVENT_DB_PATH", "event_store.db")


class ConcurrencyError(Exception):
    """Ошибка: событие с такой версией для этого заказа уже записано."""
    pass


def get_connection():
    # Каждый раз открываем новое соединение: так проще и безопаснее,
    # потому что FastAPI обрабатывает запросы в разных потоках.
    return sqlite3.connect(DB_PATH)


def init_db():
    """Создаёт таблицу событий, если её ещё нет."""
    conn = get_connection()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS events (
            event_id   TEXT PRIMARY KEY,
            order_id   TEXT NOT NULL,
            event_type TEXT NOT NULL,
            payload    TEXT NOT NULL,
            timestamp  TEXT NOT NULL,
            version    INTEGER NOT NULL,
            UNIQUE (order_id, version)
        )
    """)
    conn.commit()
    conn.close()


def row_to_event(row):
    """Превращает строку из таблицы в обычный словарь-событие."""
    return {
        "eventId": row[0],
        "orderId": row[1],
        "eventType": row[2],
        "payload": json.loads(row[3]),
        "timestamp": row[4],
        "version": row[5],
    }


def save_event(order_id, event_type, payload, expected_version):
    """
    Добавляет новое событие в конец списка событий заказа.
    expected_version - версия последнего события, которое мы видели.
    У нового события версия будет на 1 больше.
    """
    event = {
        "eventId": str(uuid.uuid4()),
        "orderId": order_id,
        "eventType": event_type,
        "payload": payload,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "version": expected_version + 1,
    }

    conn = get_connection()
    try:
        conn.execute(
            "INSERT INTO events (event_id, order_id, event_type, payload, timestamp, version) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                event["eventId"],
                event["orderId"],
                event["eventType"],
                json.dumps(payload, ensure_ascii=False),
                event["timestamp"],
                event["version"],
            ),
        )
        conn.commit()
    except sqlite3.IntegrityError:
        # Такая пара (заказ, версия) уже есть: кто-то успел раньше нас
        raise ConcurrencyError(
            f"Для заказа {order_id} версия {event['version']} уже занята"
        )
    finally:
        conn.close()

    return event


def load_events(order_id):
    """Возвращает все события одного заказа по порядку версий."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT event_id, order_id, event_type, payload, timestamp, version "
        "FROM events WHERE order_id = ? ORDER BY version",
        (order_id,),
    ).fetchall()
    conn.close()
    return [row_to_event(row) for row in rows]


def load_all_events():
    """Возвращает вообще все события (в порядке записи). Нужно для отладки."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT event_id, order_id, event_type, payload, timestamp, version "
        "FROM events ORDER BY rowid"
    ).fetchall()
    conn.close()
    return [row_to_event(row) for row in rows]