# Архитектура системы

## 1. Контекст (C4, уровень 1)

Пользователь работает с интернет-магазином через единую точку входа — API Gateway.
Разработчик или дежурный инженер наблюдает за системой через Grafana, Jaeger и Consul.

```mermaid
flowchart LR
    user(["👤 Покупатель<br/>(браузер, Swagger, скрипты)"])
    ops(["👤 Инженер<br/>(мониторинг)"])
    shop["Интернет-магазин<br/>на микросервисах"]
    user -- "HTTP / JSON + JWT" --> shop
    ops -- "дашборды, трейсы, логи" --> shop
```

## 2. Контейнеры (C4, уровень 2)

```mermaid
flowchart TB
    client(["Клиент"])

    subgraph edge["Вход"]
        gw["API Gateway<br/>FastAPI · JWT · rate limit<br/>:80"]
    end

    subgraph business["Бизнес-сервисы"]
        auth["Auth<br/>FastAPI, PyJWT, bcrypt"]
        cat1["Catalog-1<br/>FastAPI"]
        cat2["Catalog-2<br/>FastAPI"]
        order["Order<br/>CQRS + Event Sourcing"]
        pay["Payment<br/>gRPC-сервер"]
        notif["Notification"]
        analytics["Analytics<br/>CQRS read-side"]
    end

    subgraph infra["Инфраструктура"]
        consul[("Consul<br/>service discovery")]
        pg[("PostgreSQL<br/>каталог")]
        sqlite[("SQLite<br/>Event Store + read-модель")]
        kafka[["Kafka<br/>топик orders-events"]]
        rabbit[["RabbitMQ<br/>exchange payment_events (fanout)"]]
    end

    subgraph obs["Наблюдаемость"]
        prom["Prometheus"]
        loki["Loki + Promtail"]
        jaeger["Jaeger"]
        grafana["Grafana"]
    end

    client --> gw
    gw -->|HTTP| auth
    gw -->|"HTTP, живой инстанс из Consul"| cat1 & cat2
    gw -->|HTTP| order
    gw -->|HTTP| analytics
    gw -.->|"health/service"| consul
    auth & cat1 & cat2 & order -.->|регистрация| consul
    cat1 & cat2 --> pg
    order --> sqlite
    order -->|"gRPC (Circuit Breaker)"| pay
    order -->|"OrderCreated / Paid / Confirmed"| kafka
    kafka --> analytics
    kafka -->|проекция read-модели| order
    pay -->|"PaymentCompleted / Failed"| rabbit
    rabbit --> notif
    rabbit -->|"подтверждение заказа"| order

    business -.->|/metrics| prom
    business -.->|JSON-логи stdout| loki
    business -.->|"span'ы OTLP"| jaeger
    prom & loki & jaeger --> grafana
```

## 3. Сценарий «создать заказ» (UML, диаграмма последовательности)

```mermaid
sequenceDiagram
    actor U as Клиент
    participant G as API Gateway
    participant O as Order
    participant P as Payment
    participant R as RabbitMQ
    participant N as Notification
    participant K as Kafka
    participant A as Analytics

    U->>G: POST /order/orders (JWT)
    G->>G: проверка JWT и rate limit
    G->>O: POST /orders (X-User-Id)
    O->>K: OrderCreated
    O->>P: gRPC CheckPaymentStatus
    P->>R: PaymentCompleted (fanout)
    P-->>O: SUCCESS
    O->>K: OrderPaid
    O-->>G: 201 Created
    G-->>U: 201 {orderId, payment: SUCCESS}
    R->>N: PaymentCompleted → уведомление
    R->>O: PaymentCompleted → команда confirm
    O->>K: OrderConfirmed
    K->>A: события → статистика (CONFIRMED +1)
    K->>O: события → read-модель (status = CONFIRMED)
```

## 4. Описание сервисов

| Сервис | Зона ответственности | Порт | Технологии |
|---|---|---|---|
| API Gateway | единая точка входа, проверка JWT, rate limiting, проксирование, выбор живого инстанса Catalog через Consul | 80 → 8000 | FastAPI, requests, PyJWT |
| Auth | регистрация, вход, выдача JWT | 8000 (внутр.) | FastAPI, PyJWT, passlib/bcrypt |
| Catalog ×2 | CRUD товаров, роль admin на изменение | 8000 (внутр.) | FastAPI, PostgreSQL (psycopg2) |
| Order | заказы: команды и запросы (CQRS), Event Sourcing, оплата через Payment, подтверждение по событию | 8000 (внутр.) | FastAPI, SQLite, kafka-python, gRPC, pybreaker, pika |
| Payment | проведение оплаты, публикация событий оплаты | 50051 gRPC, 8000 /metrics | gRPC, pika |
| Notification | уведомления по событиям оплаты | 8000 /metrics | pika |
| Analytics | статистика заказов по событиям Kafka | 8000 (внутр.) | FastAPI, SQLite, kafka-python |
| PostgreSQL | база каталога | 5432 (внутр.) | postgres:16 |
| Kafka | журнал событий заказов (`orders-events`) | 9092 (внутр.) | Apache Kafka 3.7 (KRaft) |
| RabbitMQ | события оплаты (`payment_events`, fanout) | 5672, 15672 | RabbitMQ 3 |
| Consul | реестр сервисов и health checks | 8500 | Consul 1.15 |
| Prometheus | сбор метрик (pull, 8 целей) | 9090 | Prometheus 2.47 |
| Loki + Promtail | централизованные JSON-логи | 3100 | Loki 2.9 |
| Jaeger | распределённые трейсы (OpenTelemetry) | 16686, 4318 | Jaeger 1.50 |
| Grafana | дашборды, переход лог ↔ трейс | 3000 | Grafana 10.1 (provisioning) |

## 5. Ключевые решения

- **Порядок запуска.** У каждого сервиса есть health check, `depends_on` использует
  `condition: service_healthy`, поэтому система поднимается одной командой на чистой машине.
  Одноразовый контейнер `kafka-init` заранее создаёт топик `orders-events`.
- **Оплата через события.** Payment публикует `PaymentCompleted` в fanout-exchange RabbitMQ;
  копию получают Notification (уведомление) и Order (переводит заказ в `CONFIRMED`).
- **Идемпотентность.** Повторное событие оплаты не меняет заказ (`AlreadyConfirmedError` → пропуск);
  read-модель и аналитика применяют событие только если его версия больше уже учтённой;
  E2E-скрипт создаёт уникального пользователя на каждый запуск.
- **Отказоустойчивость.** Catalog работает в двух экземплярах с общей базой PostgreSQL;
  Gateway берёт из Consul только здоровые инстансы и при ошибке пробует следующий.
  Order вызывает Payment через Circuit Breaker.
- **Наблюдаемость.** JSON-логи с `trace_id`, трейс через HTTP → gRPC → RabbitMQ,
  метрики RED и бизнес-метрики; Grafana настраивается автоматически.

## 6. Результаты нагрузочного тестирования

Инструмент — k6 (`k6/load-test.js`). Сценарий: логин → просмотр товаров → создание заказа → пауза 1 с.
Нагрузка: 10 → 50 → 100 VU, всего 3 мин 30 с.

| Метрика | До оптимизации | После оптимизации |
|---|---|---|
| Запросов | 1 918 | 11 017 |
| RPS (средний / пиковый) | 9 / 10,7 | 52,1 / 64 |
| p50 | 5,74 с | 0,62 с |
| p95 | 11,49 с | 1,35 с |
| p99 | 12,88 с | 1,74 с |
| Ошибки | 0 % | 0 % |

Отказоустойчивость под нагрузкой: при остановке `catalog-1` во время теста — 10 783 запроса, 0 % ошибок.

**Найденные узкие места:**

1. **API Gateway** (исправлено): обработчики `async` вызывали синхронную библиотеку `requests`,
   event loop блокировался, запросы обрабатывались по одному. Решение — `run_in_threadpool`;
   RPS вырос в 5,7 раза, p95 упал с 11,5 до 1,35 с.
2. **Auth**: проверка пароля bcrypt намеренно медленная (около 0,25 с CPU); при логине на каждой
   итерации CPU сервиса доходит до 500–650 %.
3. **Order**: запись событий в SQLite, публикация в Kafka и синхронный gRPC-вызов Payment
   (p95 сервиса около 1 с на пике).
4. Редкое совпадение 8-символьных номеров заказов (1 из ~7300) — номер удлинён до 16 символов.

**Рекомендации по масштабированию (×10):** несколько реплик Auth и Gateway (несколько воркеров
uvicorn или контейнеров за балансировщиком), повторное использование токена вместо логина на каждый
запрос, асинхронный HTTP-клиент в Gateway, перевод Order на PostgreSQL и несколько его инстансов,
больше партиций Kafka и consumer'ов в группе.
