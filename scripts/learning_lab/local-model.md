# A1 с локальными DeepTutor и Ollama

Этот режим рассчитан на синтетические данные и доверенную машину. Он использует штатный HTTP и WebSocket DeepTutor, собственное хранилище поколения и локальную модель. Оценка DeepTutor остаётся закрытым основанием. Самостоятельный зачёт определяют правила редакции Courses с учётом показанной помощи.

## Подготовка

Нужны окружение [Courses](../../services/courses/README.md), Ollama и [DeepTutor](../../services/courses/engine/deeptutor/README.md) в `~/.local/share/persea-deeptutor`. Проверены Ollama 0.20.4 и DeepTutor `37d9d984683e014a17c01751baf391dbe2933eec`. Порт 19554 должен быть свободен, если этот экземпляр Ollama ещё не запущен.

В выделенном терминале запустите сервер. Оставьте его до завершения проверок. Переменная HOME меняется только внутри дочерней оболочки.

```sh
(
  umask 077
  export HOME="$HOME/.local/share/persea-learning-lab/ollama"
  mkdir -p "$HOME"
  cd "$HOME" || exit 1
  export OLLAMA_HOST=127.0.0.1:19554 OLLAMA_MODELS="$HOME/models"
  export OLLAMA_NO_CLOUD=1 OLLAMA_CONTEXT_LENGTH=16384
  exec ollama serve
)
```

Один раз загрузите открытые веса в этот экземпляр. Для загрузки нужен доступ к реестру. Повторный запуск использует локальные данные. Для проверенного набора весов размер составляет 2 497 293 803 байта.

```sh
OLLAMA_HOST=127.0.0.1:19554 ollama pull qwen3:4b-instruct-2507-q4_K_M
curl --noproxy '*' -fsS http://127.0.0.1:19554/api/tags | .venv/bin/python -c '
import json, sys
assert any(m["name"] == "qwen3:4b-instruct-2507-q4_K_M" and
           m["digest"] == "0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0"
           for m in json.load(sys.stdin)["models"])
'
```

## Запуск и проверка

В каждом процессе Courses задайте `COURSES_LLM_PROVIDER=ollama` до старта, включая API, worker и перенос. Для новых зачислений на DeepTutor выберите `COURSES_ENGINE=deeptutor` согласно [инструкции Courses](../../services/courses/README.md). Переменная поставщика не меняет привязку существующего зачисления. Без неё действует прежняя конфигурация OpenRouter, которая может расходовать деньги.

```sh
export COURSES_LLM_PROVIDER=ollama
export COURSES_ROUTES=reference,deeptutor COURSES_ENGINE=deeptutor
git -C "$HOME/.local/share/persea-deeptutor/src" rev-parse HEAD
.venv/bin/python -B -m services.courses.engine.deeptutor.probe
COURSES_LIVE=1 .venv/bin/python -B -m pytest -q \
  services/courses/tests/test_deeptutor.py services/courses/tests/test_tutor_lease.py
```

Для обеих сцен ожидается `attempts 1, replay OK, memory clean`. Остановка через Ctrl+C в терминале выделенного сервера сохраняет веса. После повторного запуска проверьте digest и повторите проверку. При недоступном Ollama отсутствует автоматический переход к платной генерации. Состояние незавершённых операций следует сверять по [инструкции адаптера](../../services/courses/engine/deeptutor/README.md).

## Особенности адаптации

Оба пути генерации A1, учебный движок и диалог, обращаются к фиксированному `http://127.0.0.1:19554/v1/chat/completions` без системных прокси, перенаправлений и ключей внешнего поставщика. Установка касается только Courses. Остальные сервисы требуют собственной конфигурации.

Для выдачи модель получает разрешённый вызов `mastery_quiz` и исходные параметры открытого задания, сама формирует закрытый образец. Шлюз по-прежнему проверяет все вызовы. Для одной открытой задачи адаптер ограничивает JSON оценки точным идентификатором вопроса. Доступны все четыре исхода. В диалоге A1 допустимы эквивалентные вежливые формулировки, сохраняющие предмет и требуемое количество. Завершающая реплика после оценки сокращена. Выдача и оценка остаются вероятностными. При смене ревизии DeepTutor, модели или формата инструкций повторите обе проверки.

## Контрольный прогон на синтетических данных

На ревизии и весах выше `probe` завершился с кодом 0. Обе сцены `cafe.order` и `hotel.towels` получили revision 5, по одной попытке, успешное восстановление потока и пустую память. Набор `test_deeptutor.py` и `test_tutor_lease.py` с `COURSES_LIVE=1` прошёл целиком за 298 секунд, 19 тестов, код 0. Проверены выдача, помощь, пропуск, сверка результата, импорт открытой попытки в новом поколении, частичный зачёт, очистка и разрыв с процессом. Прямой вызов `interaction.messages.generate` с синтетической просьбой поздороваться по-английски вернул «Hello!». Этот прогон относится к адаптеру и генерации диалога, проверка клиентского пути ведётся отдельно.

Проверки недоступного поставщика и регрессии A1 выполнили 33 теста с кодом 0.

## Повторная проверка 25 декабря 2026

```sh
export COURSES_LLM_PROVIDER=ollama COURSES_ENGINE=deeptutor
export COURSES_ROUTES=reference,deeptutor COURSES_LIVE=1
.venv/bin/python -B -m services.courses.engine.deeptutor.probe
.venv/bin/python -B -m pytest -q services/courses/tests/test_deeptutor.py services/courses/tests/test_tutor_lease.py
```

Живые тесты прошли, 19 за 100,75 с. Отдельная проба подтвердила кафе, но гостиница не вернула разрешённый вызов `mastery_quiz` и завершилась с `ValueError` при разборе события. Генерация остаётся вероятностной. Этот риск требует повторной проверки гостиницы после освобождения локальной модели. Эталонный движок и проверки контракта прошли отдельным запуском, 52 теста прошли и 13 пропущены без флагов живой среды.

Повтор гостиницы `run(1)` завершился успешно. Последующая полная проба дала для `cafe.order` и `hotel.towels` revision 5, по одной попытке, успешное восстановление потока и чистую память. Предыдущий отказ остаётся свидетельством нестабильности генерации.

```sh
COURSES_LLM_PROVIDER=ollama .venv/bin/python -B -c 'from services.courses.engine.deeptutor.probe import run; run(1)'
```

```sh
.venv/bin/python -B -m pytest -q services/courses/tests/{test_local_model,test_live_message_policy,test_engine_port,test_manifest,test_interaction_contract,test_rules}.py
```
