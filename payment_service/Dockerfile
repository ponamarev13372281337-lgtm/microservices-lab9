FROM python:3.10-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Генерируем gRPC код прямо при сборке контейнера (на всякий случай)
RUN python -m grpc_tools.protoc -I. --python_out=. --grpc_python_out=. payment.proto

# Запускаем наш gRPC сервер (проверь, main.py это или payment_service.py)
CMD ["python", "payment_service.py"]