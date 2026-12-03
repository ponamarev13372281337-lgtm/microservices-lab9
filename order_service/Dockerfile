FROM python:3.10-slim

# Папка называется как пакет, чтобы работали импорты "from order_service import ..."
WORKDIR /order_service
ENV PYTHONPATH=/

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Команда запуска FastAPI-приложения заказов
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]