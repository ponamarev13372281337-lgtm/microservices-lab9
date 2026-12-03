// Нагрузочный тест ЛР9 (k6): логин -> просмотр товаров -> создание заказа
// Запуск (из папки LB-9): см. k6/run-k6.ps1
import http from 'k6/http';
import { check, sleep } from 'k6';

// Адрес Gateway внутри Docker-сети (k6 запускается в контейнере в той же сети)
const BASE = __ENV.BASE_URL || 'http://gateway:8000';

export const options = {
  // Возрастающая нагрузка: 10 -> 50 -> 100 виртуальных пользователей, всего 3,5 минуты
  stages: [
    { duration: '30s', target: 10 },   // разогрев
    { duration: '1m', target: 50 },    // рост
    { duration: '1m', target: 100 },   // пиковая нагрузка
    { duration: '30s', target: 100 },  // держим пик
    { duration: '30s', target: 0 },    // остывание
  ],
  // Какие перцентили времени ответа показать в итогах
  summaryTrendStats: ['avg', 'min', 'med', 'p(95)', 'p(99)', 'max'],
  // Пороги (критерии успеха теста): ошибок меньше 5 %, p95 меньше 2 секунд
  thresholds: {
    http_req_failed: ['rate<0.05'],
    http_req_duration: ['p(95)<2000'],
  },
};

const JSON_HEADERS = { 'Content-Type': 'application/json' };

// setup() выполняется ОДИН раз перед тестом: регистрируем тестового пользователя
export function setup() {
  const email = `k6_${Date.now()}@mail.ru`;
  const password = '123456';
  const res = http.post(`${BASE}/auth/register`, JSON.stringify({ email, password }), { headers: JSON_HEADERS });
  check(res, { 'register 201': (r) => r.status === 201 });
  return { email, password };
}

// Эту функцию каждый виртуальный пользователь выполняет снова и снова
export default function (user) {
  // 1. Логин
  const loginRes = http.post(`${BASE}/auth/login`, JSON.stringify(user), {
    headers: JSON_HEADERS,
    tags: { name: 'login' },
  });
  check(loginRes, { 'login 200': (r) => r.status === 200 });
  if (loginRes.status !== 200) {
    sleep(1);
    return;
  }
  const token = loginRes.json('access_token');
  const authHeaders = { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` };

  // 2. Просмотр товаров
  const productsRes = http.get(`${BASE}/catalog/products`, { headers: authHeaders, tags: { name: 'products' } });
  check(productsRes, { 'products 200': (r) => r.status === 200 });

  // 3. Создание заказа (с оплатой через Payment)
  const orderRes = http.post(`${BASE}/order/orders`, JSON.stringify({ product_ids: ['1', '2'] }), {
    headers: authHeaders,
    tags: { name: 'create_order' },
  });
  check(orderRes, { 'order 201': (r) => r.status === 201 });

  // Пауза «пользователь думает»
  sleep(1);
}
