# MVP Persea Courses · решение Astra на W92

**NO-GO для полноценного внутреннего голосового пилота.** Пока нет одного внешнего голоса с доказанным безопасным полным путём обоих уроков и обоих режимов. Для ограниченной инженерной проверки Astra рекомендует локальную репетицию на синтетике. Полная приёмка AT-01–06 остаётся открытой.

## Основания

По [сценариям](mvp-scenarios.md) и [замерам](mvp-latency.md) закрыты 10 блоков R1. Начаты 27 ходов R1 и 3 исторических хода Matrix2 из 2016, ещё 1986 вне среза. В R1 есть 13 полных пар, только 4 пригодны для C4 с обеих сторон. У D3 пригодны 8/13 ходов, из них 1/8 укладывается в 2500 мс. У A пригодны 5/14, из них 0/5 укладываются. Исторические ходы учитываются в знаменателе, времена D2 и D3 не объединяются.

Технический старт звука не подтверждает первое содержательное слово. У восьми ходов Gemini акустическая граница неизвестна. [Проверка onset](onset-study.md) не установила исходные часы начала слова. Отдельный D3/G в кафе показал 8860,6 мс до звука и 2677,1 мс на одном разрешении. Эти интервалы не доказывают причинную связь.

У Fish единственный проход D3 в личном кафе составил 2495,2 мс. В личной гостинице D3 получил таймаут Memory и не прошёл C4. В роли Fish показал 4147,4 мс в кафе и 3013,9 мс в гостинице. У Grok личное кафе дало 4192,3 мс, личная гостиница D3 ещё не измерена. В роли Grok дал 5356,5 и 3660,2 мс. Для локального контроля D3 личные кафе и гостиница дали 4168,3 и 3541,3 мс. Полного сопоставимого пути одного внешнего голоса эти наблюдения не дают.

По 13 ходам D3 браузерные p50/p95 составили 2245,5/3616,6 мс до ответа, 64,6/223,5 мс от ответа до команды речи и 1344,5/5977,7 мс от команды до PCM. Для 11 внешних ходов D3 серверный completion HTTP составил 966,6/1666,5 мс, dispatch → provider PCM 1150,7/2094,9 мс. Максимум permission на ход дал 143,6/2677,1 мс, Courses authorize 2,5/9,4 мс. Полный HTTP Hindsight не позволяет выделить время embeddings. Вложенные интервалы и часы разных процессов не складываются. Малые группы и неизвестные границы не подтверждают пороги p50 ≤ 2500 и p95 ≤ 4000 мс.

## Почему сохраняем D3

Во всех 13 парах R1 у пакета D3 сократился reply → speak, но разности C4 неоднородны. Вклад отдельного флага этим сравнением не установлен. Время ответа в основном занимает ожидание Memory, завершения модели и синтеза. Для безопасного локального изменения сопоставимого масштаба доказательств нет. Переиспользование HTTP-клиента добавляет состояние и риски изоляции. Проверки прав, полноту контекста и модели сохраняем. Флаг `COURSES_TURN_DISPATCH_REUSE` по умолчанию выключен.

Локальная синтетика HTTP/1.1 на loopback сравнила штатный `Hindsight.recall_document_ids` и упрощённый `requests.Session` с `trust_env=False` и очисткой cookies. Второй клиент использовал упрощённый разбор, поэтому сравнение не полностью эквивалентно. Два отдельных запуска по три чередующиеся серии из 30 запросов дали p50 свежего соединения 0,413/0,367/0,348 и 0,345/0,313/0,289 мс. Для reuse получено 0,184/0,177/0,208 и 0,190/0,179/0,180 мс. Этот тест измеряет транспорт без Hindsight и внешних моделей. Выигрыш на пользовательском пути не доказан.

<details>
<summary>Повтор локального HTTP-теста</summary>

Из корня проекта выполнить команду дважды. Сервер слушает только loopback на свободном порту и останавливается после теста.

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD" NO_PROXY=127.0.0.1 no_proxy=127.0.0.1 \
  services/voice-input/.venv/bin/python -B - <<'PY'
import socket, statistics, threading, time, requests
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from services.memory.hindsight import Hindsight

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def setup(self):
        super().setup()
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = b'{"results":[{"document_id":"synthetic"}]}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass

server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
thread = threading.Thread(target=server.serve_forever, daemon=True)
thread.start()
engine = Hindsight(f"http://127.0.0.1:{server.server_port}", timeout=(.08, 2))
session = requests.Session()
session.trust_env = False
try:
    for i in range(3):
        for mode in (("fresh", "reuse") if i % 2 == 0 else ("reuse", "fresh")):
            times = []
            for _ in range(30):
                start = time.perf_counter_ns()
                if mode == "fresh":
                    result = engine.recall_document_ids("synthetic", "synthetic")
                else:
                    try:
                        r = session.post(engine.root + "/synthetic/memories/recall",
                            json={"query":"synthetic", "max_tokens":1500},
                            timeout=(.08, 2), allow_redirects=False)
                        r.raise_for_status()
                        result = [v["document_id"] for v in r.json()["results"]]
                    finally:
                        session.cookies.clear()
                times.append((time.perf_counter_ns() - start) / 1e6)
                assert result == ["synthetic"]
            print(i, mode, round(statistics.median(times), 3))
finally:
    session.close()
    server.shutdown()
    server.server_close()
    thread.join()
PY
```
</details>

## Учёт и следующий шаг

На W92 при границе 8632 общая учтённая верхняя граница составила 2 480 331 µUSD. Исторический прирост с W82 по W92 составил 23 759 µUSD. Остаток до лимита 10 USD составляет 7 519 669 µUSD. Индивидуальные счета провайдеров неизвестны. При подготовке отчёта внешние запросы не выполнялись.

Рекомендуемый следующий шаг — отдельно разобрать по сохранённой трассе причину таймаута Fish в личной гостинице и провести одну изолированную локальную репетицию обоих уроков с исправлением и перебиванием по [сценариям](mvp-scenarios.md). Сейчас ничего не запускать. Внешние проверки требуют будущего решения. Исторические слоты не повторять, план не расширять.
