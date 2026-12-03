import os
import sqlite3
from logger import logger

# База аналитики. В ней по одной строке на каждый заказ: сумма и текущий статус.
DB_PATH = os.getenv("ANALYTICS_DB_PATH", "analytics.db")


def get_connection():
    return sqlite3.connect(DB_PATH)


def init_db():
    conn = get_connection()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS orders_stats (
            order_id     TEXT PRIMARY KEY,
            total_amount REAL NOT NULL,
            status       TEXT NOT NULL,
            version      INTEGER NOT NULL
        )
    """)
    conn.commit()
    conn.close()


def apply_event(event):
    """
    Учитывает одно событие в статистике.
    Возвращает True, если данные изменились, и False, если событие пропущено.
    Повторная обработка того же события безопасна (проверяем версию).
    """
    order_id = event["orderId"]
    event_type = event["eventType"]
    version = event["version"]

    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT version FROM orders_stats WHERE order_id = ?", (order_id,)
        ).fetchone()

        if event_type == "OrderCreated":
            if row is not None:
                return False  # заказ уже учтён
            conn.execute(
                "INSERT INTO orders_stats (order_id, total_amount, status, version) "
                "VALUES (?, ?, ?, ?)",
                (order_id, event["payload"]["totalAmount"], "CREATED", version),
            )

        elif event_type in ("OrderPaid", "OrderCancelled", "OrderConfirmed"):
            if row is None:
                logger.warning(f"Событие {event_type} для неизвестного заказа {order_id}, пропускаем")
                return False
            if version <= row[0]:
                return False  # это событие уже учтено
            if event_type == "OrderPaid":
                new_status = "PAID"
            elif event_type == "OrderConfirmed":
                new_status = "CONFIRMED"
            else:
                new_status = "CANCELLED"
            conn.execute(
                "UPDATE orders_stats SET status = ?, version = ? WHERE order_id = ?",
                (new_status, version, order_id),
            )

        else:
            return False  # неизвестный тип события

        conn.commit()
        return True
    finally:
        conn.close()


def get_summary():
    """Считает итоговую статистику по всем заказам."""
    conn = get_connection()

    total_orders = conn.execute("SELECT COUNT(*) FROM orders_stats").fetchone()[0]

    # Количество заказов по статусам (сначала нули, потом подставляем найденное)
    by_status = {"CREATED": 0, "PAID": 0, "CONFIRMED": 0, "CANCELLED": 0}
    rows = conn.execute("SELECT status, COUNT(*) FROM orders_stats GROUP BY status").fetchall()
    for status, count in rows:
        by_status[status] = count

    # Сумма оплаченных заказов (PAID и уже подтверждённые CONFIRMED)
    paid_amount = conn.execute(
        "SELECT COALESCE(SUM(total_amount), 0) FROM orders_stats WHERE status IN ('PAID', 'CONFIRMED')"
    ).fetchone()[0]

    # Средняя сумма по всем заказам (если заказов нет, считаем 0)
    average = conn.execute("SELECT AVG(total_amount) FROM orders_stats").fetchone()[0]
    if average is None:
        average = 0

    conn.close()

    return {
        "totalOrders": total_orders,
        "ordersByStatus": by_status,
        "paidOrdersAmount": round(paid_amount, 2),
        "averageOrderAmount": round(average, 2),
    }