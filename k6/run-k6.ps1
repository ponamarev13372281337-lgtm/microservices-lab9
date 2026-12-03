# Запуск нагрузочного теста k6 в Docker (устанавливать k6 не нужно)
# Из папки LB-9:  powershell -ExecutionPolicy Bypass -File .\k6\run-k6.ps1
# Во время теста графики в реальном времени: http://localhost:5665
# После теста: k6\report.html (графики RPS, latency, ошибок) и k6\summary.json (итоговые цифры)

$k6dir = Join-Path $PSScriptRoot ""

docker run --rm -i `
  --network lb-9_micro-net `
  -p 5665:5665 `
  -v "${k6dir}:/scripts" `
  -e K6_WEB_DASHBOARD=true `
  -e K6_WEB_DASHBOARD_EXPORT=/scripts/report.html `
  grafana/k6:0.54.0 run --summary-export=/scripts/summary.json /scripts/load-test.js $args
