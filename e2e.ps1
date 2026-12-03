# End-to-end сценарий ЛР9: полный бизнес-процесс без ручных шагов
# Запуск из папки LB-9:  powershell -ExecutionPolicy Bypass -File .\e2e.ps1
# Код выхода 0 — все проверки пройдены, 1 — есть ошибка

$base = "http://localhost"
# Уникальный пользователь на каждый запуск: повторный запуск не ломается из-за «уже зарегистрирован»
$email = "e2e_$(Get-Date -Format 'yyyyMMdd_HHmmss')_$(Get-Random -Maximum 1000)@mail.ru"
$password = "123456"
$failed = $false

function Show-Step($number, $title) {
    Write-Host ""
    Write-Host "=== Шаг $number. $title ===" -ForegroundColor Cyan
}

function Show-Result($ok, $text) {
    if ($ok) {
        Write-Host "  [OK]   $text" -ForegroundColor Green
    } else {
        Write-Host "  [FAIL] $text" -ForegroundColor Red
        $script:failed = $true
    }
}

# Запрос к API: ответ читаем как байты и декодируем UTF-8 (иначе PowerShell 5.1 портит русский текст)
function Invoke-Api($method, $path, $body, $token) {
    $headers = @{}
    if ($token) { $headers["Authorization"] = "Bearer $token" }
    if ($body) {
        $r = Invoke-WebRequest -UseBasicParsing -Method $method -Uri "$base$path" -Headers $headers -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body))
    } else {
        $r = Invoke-WebRequest -UseBasicParsing -Method $method -Uri "$base$path" -Headers $headers
    }
    $text = [Text.Encoding]::UTF8.GetString($r.RawContentStream.ToArray())
    return @{ Text = $text; Data = ($text | ConvertFrom-Json) }
}

# Отправить запрос, показать его и ответ (для отчёта)
function Send-Api($method, $path, $body, $token) {
    Write-Host "  -> $method $path" -ForegroundColor DarkGray
    if ($body) { Write-Host "     body: $body" -ForegroundColor DarkGray }
    $resp = Invoke-Api $method $path $body $token
    $json = $resp.Text
    if ($json.Length -gt 300) { $json = $json.Substring(0, 300) + "..." }
    Write-Host "  <- $json" -ForegroundColor DarkGray
    return $resp.Data
}

try {
    Show-Step 1 "Регистрация пользователя"
    $reg = Send-Api "POST" "/auth/register" "{`"email`": `"$email`", `"password`": `"$password`"}" $null
    Show-Result ($reg -ne $null) "пользователь $email зарегистрирован"

    Show-Step 2 "Логин и получение JWT"
    $login = Send-Api "POST" "/auth/login" "{`"email`": `"$email`", `"password`": `"$password`"}" $null
    $token = $login.access_token
    Show-Result ($token -and $token.Length -gt 20) "получен JWT-токен"

    Show-Step 3 "Просмотр товаров"
    $catalog = Send-Api "GET" "/catalog/products" $null $token
    Show-Result ($catalog.products.Count -gt 0) "товаров в каталоге: $($catalog.products.Count) (ответил $($catalog.instance_id))"

    # Запоминаем статистику ДО заказа, чтобы потом убедиться, что она изменилась
    $before = (Invoke-Api "GET" "/analytics/summary" $null $token).Data.ordersByStatus.CONFIRMED

    Show-Step 4 "Создание заказа"
    $productIds = @($catalog.products[0].id, $catalog.products[1].id)
    $order = Send-Api "POST" "/order/orders" "{`"product_ids`": [`"$($productIds[0])`", `"$($productIds[1])`"]}" $token
    $orderId = $order.orderId
    Show-Result ($orderId -ne $null) "заказ $orderId создан"

    Show-Step 5 "Оплата (Payment по gRPC, событие PaymentCompleted в RabbitMQ)"
    Show-Result ($order.payment.status -eq "SUCCESS") "оплата: $($order.payment.status), транзакция $($order.payment.transaction_id)"

    Show-Step 6 "Ожидание статуса CONFIRMED"
    $status = ""
    # До 50 секунд: сразу после перезапуска Order Kafka-consumer около 40 с заново входит в группу
    for ($i = 1; $i -le 100; $i++) {
        Start-Sleep -Milliseconds 500
        try { $status = (Invoke-Api "GET" "/order/orders/$orderId" $null $token).Data.status } catch { $status = "ещё нет в read-модели" }
        Write-Host "  попытка $i : $status" -ForegroundColor DarkGray
        if ($status -eq "CONFIRMED") { break }
    }
    Send-Api "GET" "/order/orders/$orderId" $null $token | Out-Null
    Show-Result ($status -eq "CONFIRMED") "статус заказа: $status"

    Show-Step 7 "Проверка аналитики"
    $after = $before
    for ($i = 1; $i -le 100; $i++) {
        $summary = (Invoke-Api "GET" "/analytics/summary" $null $token).Data
        $after = $summary.ordersByStatus.CONFIRMED
        if ($after -gt $before) { break }
        Start-Sleep -Milliseconds 500
    }
    Send-Api "GET" "/analytics/summary" $null $token | Out-Null
    Show-Result ($after -gt $before) "подтверждённых заказов в аналитике: было $before, стало $after"
}
catch {
    Show-Result $false "запрос завершился ошибкой: $($_.Exception.Message)"
}

Write-Host ""
if ($failed) {
    Write-Host "E2E: ЕСТЬ ОШИБКИ" -ForegroundColor Red
    exit 1
} else {
    Write-Host "E2E: ВСЕ 7 ШАГОВ ПРОЙДЕНЫ (заказ $orderId)" -ForegroundColor Green
    exit 0
}
