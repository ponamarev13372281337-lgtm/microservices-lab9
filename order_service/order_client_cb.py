import os
import logging
import grpc
import pybreaker
from opentelemetry.propagate import inject

from order_service import payment_pb2
from order_service import payment_pb2_grpc

# Берём логгер нашего сервиса (его настраивает logger.py)
logger = logging.getLogger("app")

# Circuit Breaker: после 2 ошибок подряд перестаём звать Payment на 5 секунд
payment_breaker = pybreaker.CircuitBreaker(fail_max=2, reset_timeout=5)


class PaymentClient:
    def __init__(self):
        host = os.getenv("PAYMENT_HOST", "localhost")
        port = os.getenv("PAYMENT_PORT", "50051")

        self.server_address = f"{host}:{port}"
        logger.info(f"Подключение к Payment по адресу {self.server_address}")

        self.channel = grpc.insecure_channel(self.server_address)
        self.stub = payment_pb2_grpc.PaymentServiceStub(self.channel)

    def check_payment(self, order_id: str, amount: float, simulate_failure: bool):
        try:
            # Вызываем Payment через предохранитель
            return payment_breaker.call(
                self._execute_grpc_call,
                order_id=order_id,
                amount=amount,
                simulate_failure=simulate_failure
            )
        except pybreaker.CircuitBreakerError:
            # Предохранитель открыт: Payment не зовём, сразу отвечаем запасным вариантом
            logger.warning(f"Предохранитель открыт, оплата заказа {order_id} отложена")
            return {
                "transaction_id": "",
                "status": "PROCESSING",
                "message": "Платёжная система временно недоступна. Платёж поставлен в очередь."
            }
        except grpc.RpcError as e:
            # Payment ответил ошибкой или не ответил вовсе
            logger.error(f"Ошибка оплаты заказа {order_id}: {e.details()}")
            return {
                "transaction_id": "",
                "status": "FAILED",
                "message": e.details()
            }

    def _execute_grpc_call(self, order_id: str, amount: float, simulate_failure: bool):
        request = payment_pb2.PaymentRequest(
            order_id=order_id,
            amount=amount,
            simulate_failure=simulate_failure
        )
        # Кладём номер трейса (заголовок traceparent) в метаданные gRPC
        headers = {}
        inject(headers)
        metadata = list(headers.items())

        response = self.stub.CheckPaymentStatus(request, timeout=2.0, metadata=metadata)
        
        return {
            "transaction_id": response.transaction_id,
            "status": response.status,
            "message": response.message
        }


client = PaymentClient()