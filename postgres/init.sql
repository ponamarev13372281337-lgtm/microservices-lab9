-- Выполняется один раз, при первом запуске PostgreSQL (пустой том)
-- Таблица товаров каталога и три стартовых товара

CREATE TABLE IF NOT EXISTS products (
    id    TEXT PRIMARY KEY,
    name  TEXT NOT NULL,
    price DOUBLE PRECISION NOT NULL
);

INSERT INTO products (id, name, price) VALUES
    ('1', 'Кефир', 89.5),
    ('2', 'Хлеб', 45.0),
    ('3', 'Молоко', 72.9)
ON CONFLICT (id) DO NOTHING;
