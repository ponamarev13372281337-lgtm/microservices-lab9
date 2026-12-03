# Статусы заказа
STATUS_CREATED = "CREATED"
STATUS_PAID = "PAID"
STATUS_CANCELLED = "CANCELLED"
STATUS_CONFIRMED = "CONFIRMED"  # оплата подтверждена событием из брокера


class BusinessRuleError(Exception):
    """Нарушено бизнес-правило (например, оплата уже оплаченного заказа)."""
    pass


class AlreadyConfirmedError(BusinessRuleError):
    """Заказ уже подтверждён: повторное событие PaymentCompleted просто пропускаем."""
    pass


class OrderNotFoundError(Exception):
    """Заказа с таким номером нет: для него не записано ни одного события."""
    pass


class OrderAggregate:
    """
    Заказ, собранный из событий.
    Состояние хранится только в памяти, пока обрабатывается команда.
    В базе лежат только события.
    """

    def __init__(self, order_id):
        # "Пустой" заказ: пока ни одно событие не проиграно
        self.order_id = order_id
        self.exists = False
        self.status = None
        self.user_id = None
        self.items = []
        self.total_amount = 0.0
        self.created_at = None
        self.version = 0  # версия последнего проигранного события

    # ВОССТАНОВЛЕНИЕ СОСТОЯНИЯ 
    def apply(self, event):
        """Применяет ОДНО событие к заказу и меняет его состояние."""
        event_type = event["eventType"]
        payload = event["payload"]

        if event_type == "OrderCreated":
            self.exists = True
            self.status = STATUS_CREATED
            self.user_id = payload["userId"]
            self.items = payload["items"]
            self.total_amount = payload["totalAmount"]
            self.created_at = event["timestamp"]
        elif event_type == "OrderPaid":
            self.status = STATUS_PAID
        elif event_type == "OrderCancelled":
            self.status = STATUS_CANCELLED
        elif event_type == "OrderConfirmed":
            self.status = STATUS_CONFIRMED

        # Запоминаем, до какой версии мы дошли
        self.version = event["version"]

    # КОМАНДЫ: проверяют правила и возвращают новое событие 
    def create(self, user_id, items, total_amount):
        if self.exists:
            raise BusinessRuleError("Заказ уже создан")
        if len(items) == 0:
            raise BusinessRuleError("В заказе нет товаров")
        if total_amount <= 0:
            raise BusinessRuleError("Сумма заказа должна быть больше нуля")

        payload = {"userId": user_id, "items": items, "totalAmount": total_amount}
        return "OrderCreated", payload

    def pay(self):
        self.check_exists()
        if self.status == STATUS_PAID:
            raise BusinessRuleError("Заказ уже оплачен")
        if self.status == STATUS_CANCELLED:
            raise BusinessRuleError("Нельзя оплатить отменённый заказ")

        return "OrderPaid", {"amount": self.total_amount}

    def confirm(self):
        """Подтвердить заказ после события PaymentCompleted из брокера."""
        self.check_exists()
        if self.status == STATUS_CONFIRMED:
            raise AlreadyConfirmedError("Заказ уже подтверждён")
        if self.status != STATUS_PAID:
            raise BusinessRuleError(f"Подтвердить можно только оплаченный заказ (сейчас {self.status})")

        return "OrderConfirmed", {}

    def cancel(self, reason="Отмена по запросу"):
        self.check_exists()
        if self.status == STATUS_CANCELLED:
            raise BusinessRuleError("Заказ уже отменён")

        return "OrderCancelled", {"reason": reason}

    def check_exists(self):
        if not self.exists:
            raise OrderNotFoundError(f"Заказ {self.order_id} не найден")


def rehydrate(order_id, events):
    """Берёт список событий и 'проигрывает' их по порядку, собирая заказ."""
    order = OrderAggregate(order_id)
    for event in events:
        order.apply(event)
    return order