# Генератор трафика и ошибок для дашбордов (ЛР8)
# Запуск из папки LB-8:  powershell -ExecutionPolicy Bypass -File .\load.ps1
# Делает ~40 запросов (лимит Gateway: 100 за 15 минут, на login: 5)

$base = "http://localhost"
$email = "load@mail.ru"
$password = "123"

# Отправить запрос и вернуть код ответа (даже если это ошибка)
function Send-Request($method, $url, $body, $token) {
    $headers = @{}
    if ($token) { $headers["Authorization"] = "Bearer $token" }
    try {
        if ($body) {
            $r = Invoke-WebRequest -UseBasicParsing -Method $method -Uri $url -Headers $headers -ContentType "application/json" -Body $body
        } else {
            $r = Invoke-WebRequest -UseBasicParsing -Method $method -Uri $url -Headers $headers
        }
        return [int]$r.StatusCode
    } catch {
        return [int]$_.Exception.Response.StatusCode
    }
}

Write-Host "1. Регистрация и вход"
Send-Request "POST" "$base/auth/register" "{`"email`": `"$email`", `"password`": `"$password`"}" $null | Out-Null
try {
    $login = Invoke-RestMethod -Method Post -Uri "$base/auth/login" -ContentType "application/json" -Body "{`"email`": `"$email`", `"password`": `"$password`"}"
} catch {
    Write-Host "Не удалось войти (возможно, лимит 5 логинов за 15 минут). Подожди и запусти снова."
    exit
}
$token = $login.access_token

Write-Host "2. Обычные запросы и заказы"
$lastOrder = ""
for ($i = 1; $i -le 8; $i++) {
    $c = Send-Request "GET" "$base/catalog/products" $null $token
    $o = Invoke-RestMethod -Method Post -Uri "$base/order/orders" -Headers @{Authorization = "Bearer $token"} -ContentType "application/json" -Body '{"product_ids": ["1", "2"]}'
    $lastOrder = $o.orderId
    Write-Host "   каталог: $c, заказ $($o.orderId): $($o.payment.status)"
    Start-Sleep -Seconds 2
}

Write-Host "3. Отмена последнего заказа"
Send-Request "POST" "$base/order/orders/$lastOrder/cancel" '{"reason": "передумал"}' $token | Out-Null

Write-Host "4. Сбои оплаты (после каждого сбоя обычный заказ: успех обнуляет счётчик Circuit Breaker)"
for ($i = 1; $i -le 3; $i++) {
    $bad = Invoke-RestMethod -Method Post -Uri "$base/order/orders" -Headers @{Authorization = "Bearer $token"} -ContentType "application/json" -Body '{"product_ids": ["3"], "simulate_payment_failure": true}'
    $good = Invoke-RestMethod -Method Post -Uri "$base/order/orders" -Headers @{Authorization = "Bearer $token"} -ContentType "application/json" -Body '{"product_ids": ["1"]}'
    Write-Host "   сбой: $($bad.payment.status), следом обычный: $($good.payment.status)"
    Start-Sleep -Seconds 2
}

Write-Host "5. Ошибки клиента: 401 (без токена) и 404 (нет товара)"
for ($i = 1; $i -le 3; $i++) {
    $a = Send-Request "GET" "$base/order/orders" $null $null
    $b = Send-Request "GET" "$base/catalog/products/nope" $null $token
    Write-Host "   без токена: $a, нет товара: $b"
}

Write-Host "6. Ошибка 502: останавливаем analytics и обращаемся к нему"
docker compose stop analytics | Out-Null
for ($i = 1; $i -le 3; $i++) {
    $e = Send-Request "GET" "$base/analytics/summary" $null $token
    Write-Host "   analytics: $e"
    Start-Sleep -Seconds 1
}
docker compose start analytics | Out-Null

Write-Host "Готово. Подожди 15-30 секунд и смотри дашборды в Grafana."
