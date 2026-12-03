from event_store import load_events, save_event
from order_aggregate import rehydrate
from kafka_publisher import publish_event


def save(order, event_type, payload):
    """Сохраняет новое событие в Event Store, а затем публикует его в Kafka.
    order.version - версия последнего события, которое мы видели при загрузке."""
    event = save_event(order.order_id, event_type, payload, order.version)
    publish_event(event)  # публикуем ПОСЛЕ успешного сохранения
    return event


def handle_create(order_id, user_id, items, total_amount):
    """Команда 'создать заказ'."""
    events = load_events(order_id)                  # 1. загрузили события
    order = rehydrate(order_id, events)             # 2. восстановили состояние
    event_type, payload = order.create(user_id, items, total_amount)  # 3. проверили правила
    return save(order, event_type, payload)         # 4. сохранили событие и отправили в Kafka


def handle_pay(order_id):
    """Команда 'оплатить заказ'."""
    events = load_events(order_id)
    order = rehydrate(order_id, events)
    event_type, payload = order.pay()
    return save(order, event_type, payload)


def handle_confirm(order_id):
    """Команда 'подтвердить заказ' (приходит из события PaymentCompleted в RabbitMQ)."""
    events = load_events(order_id)
    order = rehydrate(order_id, events)
    event_type, payload = order.confirm()
    return save(order, event_type, payload)


def handle_cancel(order_id, reason):
    """Команда 'отменить заказ'."""
    events = load_events(order_id)
    order = rehydrate(order_id, events)
    event_type, payload = order.cancel(reason)
    return save(order, event_type, payload)