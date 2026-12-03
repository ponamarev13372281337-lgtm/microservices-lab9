import os
import json
import sqlite3
from logger import logger

# Read-модель лежит в ОТДЕЛЬНОМ файле базы, не там, где события.
# Так видно, что запись (Event Store) и чтение (read-модель) разделены.
READ_DB_PATH = os.getenv("READ_DB_PATH", "read_model.db")


def get_connection():
    return sqlite3.connect(READ_DB_PATH)


def init_read_db():
    """Создаёт таблицу для чтения: одна строка = один заказ в готовом виде."""
    conn = get_connection()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS orders_read (
            order_id     TEXT PRIMARY KEY,
            username     TEXT NOT NULL,
            product_ids  TEXT NOT NULL,
            total_amount REAL NOT NULL,
            status       TEXT NOT NULL,
            created_at   TEXT NOT NULL,
            updated_at   TEXT NOT NULL,
            version      INTEGER NOT NULL
        )
    """)
    conn.commit()
    conn.close()


def row_to_order(row):
    """Превращает строку таблицы в словарь для ответа API."""
    return {
        "id": row[0],
        "username": row[1],
        "product_ids": json.loads(row[2]),
        "total_amount": row[3],
        "status": row[4],
        "created_at": row[5],
        "updated_at": row[6],
        "version": row[7],
    }


SELECT_ORDER = (
    "SELECT order_id, username, product_ids, total_amount, status, created_at, updated_at, version "
    "FROM orders_read"
)


def get_order(order_id):
    """Возвращает один заказ из read-модели или None, если его там нет."""
    conn = get_connection()
    row = conn.execute(SELECT_ORDER + " WHERE order_id = ?", (order_id,)).fetchone()
    conn.close()
    if row is None:
        return None
    return row_to_order(row)


def list_orders(username):
    """Возвращает все заказы пользователя."""
    conn = get_connection()
    rows = conn.execute(
        SELECT_ORDER + " WHERE username = ? ORDER BY created_at", (username,)
    ).fetchall()
    conn.close()
    return [row_to_order(row) for row in rows]


def apply_event(event):
    """
    PROJECTION HANDLER: обновляет read-модель по одному событию.
    Повторная обработка того же события безопасна (проверяем версию).
    Возвращает True, если read-модель изменилась, и False, если событие пропущено.
    """
    order_id = event["orderId"]
    event_type = event["eventType"]
    payload = event["payload"]
    version = event["version"]
    timestamp = event["timestamp"]

    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT version FROM orders_read WHERE order_id = ?", (order_id,)
        ).fetchone()

        if event_type == "OrderCreated":
            if row is not None:
                return False  # такой заказ уже есть, событие уже обработано
            conn.execute(
                "INSERT INTO orders_read (order_id, username, product_ids, total_amount, "
                "status, created_at, updated_at, version) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    order_id,
                    payload["userId"],
                    json.dumps(payload["items"], ensure_ascii=False),
                    payload["totalAmount"],
                    "CREATED",
                    timestamp,
                    timestamp,
                    version,
                ),
            )

        elif event_type in ("OrderPaid", "OrderCancelled", "OrderConfirmed"):
            if row is None:
                logger.warning(f"Read Model: событие {event_type} для неизвестного заказа {order_id}, пропускаем")
                return False
            if version <= row[0]:
                return False  # это событие уже было обработано раньше
            if event_type == "OrderPaid":
                new_status = "PAID"
            elif event_type == "OrderConfirmed":
                new_status = "CONFIRMED"
            else:
                new_status = "CANCELLED"
            conn.execute(
                "UPDATE orders_read SET status = ?, updated_at = ?, version = ? WHERE order_id = ?",
                (new_status, timestamp, version, order_id),
            )

        conn.commit()
        return True
    finally:
        conn.close()
