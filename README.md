# Интернет-магазин на микросервисах (ЛР9, «Архитектура ИС»)

Учебная микросервисная система, собранная за курс: авторизация (JWT), каталог товаров, заказы
(CQRS + Event Sourcing), оплата (gRPC + Circuit Breaker), уведомления (RabbitMQ), аналитика (Kafka),
API Gateway с rate limiting, service discovery (Consul) и полный стек наблюдаемости
(Prometheus, Grafana, Loki, Jaeger). Архитектура описана в [ARCHITECTURE.md](ARCHITECTURE.md).

Автор: Понамарев Д.А., группа 8И42, ТПУ, 2026.

## Требования

- Docker Desktop (Docker Engine 24+ и Docker Compose v2)
- Свободные порты: 80, 3000, 3100, 5672, 8090, 8500, 9090, 15672, 16686, 4318
- Около 4 ГБ свободной памяти для контейнеров

## Запуск одной командой

```bash
git clone <ссылка-на-репозиторий>
cd <папка-проекта>
docker compose up -d
```

Первый запуск собирает образы (2–5 минут). Сервисы стартуют в правильном порядке благодаря
health checks: инфраструктура → бизнес-сервисы → API Gateway. Проверить, что всё поднялось:

```bash
docker compose ps
```

У всех сервисов статус `Up (healthy)`, у одноразового `kafka-init` — `Exited (0)` (он только создаёт топик Kafka).

Секреты и настройки (JWT_SECRET, пароли PostgreSQL, RabbitMQ, Grafana, лимиты Gateway) лежат в файле `.env`.

## Адреса

| Что | Адрес | Логин |
|---|---|---|
| API Gateway (Swagger) | http://localhost/docs | — |
| Grafana (дашборды в папке «ЛР9») | http://localhost:3000 | admin / admin |
| Jaeger (трейсы) | http://localhost:16686 | — |
| Prometheus | http://localhost:9090 | — |
| Consul (реестр сервисов) | http://localhost:8500 | — |
| RabbitMQ | http://localhost:15672 | guest / guest |
| Kafka UI | http://localhost:8090 | — |

## Основные эндпоинты (через Gateway)

| Метод | Путь | Описание |
|---|---|---|
| POST | `/auth/register` | регистрация `{"email", "password"}` |
| POST | `/auth/login` | вход, ответ `access_token` (JWT) |
| GET | `/catalog/products` | список товаров (нужен токен) |
| POST | `/order/orders` | создать и оплатить заказ `{"product_ids": ["1","2"]}` |
| GET | `/order/orders/{id}` | заказ из read-модели (статус `CONFIRMED` после оплаты) |
| POST | `/order/orders/{id}/cancel` | отмена заказа |
| GET | `/analytics/summary` | статистика заказов по статусам |

Токен передаётся в заголовке `Authorization: Bearer <token>` (в Swagger — поле `token`).

## End-to-end сценарий

Автоматический скрипт (Windows PowerShell): регистрация → логин → товары → заказ → оплата →
ожидание `CONFIRMED` → проверка аналитики.

```powershell
powershell -ExecutionPolicy Bypass -File .\e2e.ps1
```

Код выхода 0 — все 7 шагов пройдены.

## Нагрузочное тестирование (k6)

k6 запускается в Docker, устанавливать его не нужно. Нагрузка растёт от 10 до 100 виртуальных
пользователей за 3,5 минуты; сценарий: логин → просмотр товаров → создание заказа.

```powershell
powershell -ExecutionPolicy Bypass -File .\k6\run-k6.ps1
```

- во время теста: живые графики k6 на http://localhost:5665 и дашборды Grafana;
- после теста: `k6/report.html` (графики) и `k6/summary.json` (итоговые цифры).

Результаты (100 VU): **52 RPS, p50 = 0,62 с, p95 = 1,35 с, p99 = 1,74 с, ошибок 0 %**.
Подробности, узкие места и оптимизация — в [ARCHITECTURE.md](ARCHITECTURE.md#результаты-нагрузочного-тестирования).

## Проверка отказоустойчивости

```bash
docker stop catalog-1     # Gateway перестаёт выбирать инстанс: Consul видит его недоступным
# запросы к /catalog/products продолжают обслуживаться catalog-2
docker start catalog-1
```

## Остановка

```bash
docker compose down       # остановить
docker compose down -v    # остановить и удалить данные (чистый запуск)
```

## Структура проекта

```
api_gateway/          API Gateway: JWT, rate limiting, проксирование, выбор инстанса через Consul
auth_service/         регистрация и вход, выдача JWT
catalog_service/      каталог товаров (PostgreSQL), 2 инстанса
order_service/        заказы: CQRS + Event Sourcing, Kafka, gRPC-клиент, подтверждение по событию оплаты
payment_service/      оплата: gRPC-сервер, публикация событий в RabbitMQ
notification_service/ уведомления: читает события оплаты из RabbitMQ
analytics_service/    аналитика: читает события заказов из Kafka
postgres/init.sql     создание таблицы каталога
grafana/              provisioning источников данных и два дашборда
k6/                   нагрузочный тест и результаты
e2e.ps1               end-to-end сценарий
load.ps1              генератор трафика и ошибок для дашбордов (из ЛР8)
docker-compose.yml    вся система
prometheus.yml        цели сбора метрик
promtail-config.yml   сбор логов контейнеров в Loki
```
