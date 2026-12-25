# Локальный учебный стенд

Все роли синтетические. Запускайте из корня этого checkout на доверенном Mac. Для входа в демо достаточно доступа к этому компьютеру. Не публикуйте порты через туннель и не копируйте каталог стенда. PostgreSQL доступен только на случайном порту 127.0.0.1. У владельцев разные роли и базы. Управление использует Docker, Python 3.13, lsof, Node.js 24.22.3, uv и зависимости [Courses](../../services/courses/README.md). Для [голосового процесса](voice.md) нужны локальные модели в `.venv/cv-base`, `.venv/cv-speaker` и зависимости voice-input. Для DeepTutor и Ollama установите [заданный checkout и проверенные веса](local-model.md).

## Первый запуск

```sh
umask 077
export LAB_COMMON_PYTHON="$HOME/.local/share/persea-learning-lab/demo/companions/venv/bin/python"
mkdir -p "$(dirname "$(dirname "$LAB_COMMON_PYTHON")")"
uv venv --python 3.13 "$(dirname "$(dirname "$LAB_COMMON_PYTHON")")"
uv pip install --python "$LAB_COMMON_PYTHON" -r services/common/requirements.txt httpx==0.28.1
npm ci --prefix services/agent-profile --ignore-scripts --no-fund --no-audit
npm ci
npm run build --workspace @persea/courses-web
.venv/bin/python -m scripts.learning_lab.stand start library
.venv/bin/python -m scripts.learning_lab.library
.venv/bin/python -m scripts.learning_lab.publish
.venv/bin/python -m scripts.learning_lab.stand start
```

Если уже есть окружение с теми же версиями, укажите его через LAB_COMMON_PYTHON. Для отдельного бинарника Node.js у Agent Profile есть LAB_NODE. Сервисы используют только loopback. Старт не требует оплачиваемой модели. Веб-приложение доступно по [адресу Courses](http://127.0.0.1:19550). Первый запуск Library создаёт учётные записи. Отдельные команды импорта и публикации выполняются до обучения. Не повторяйте их для обычного перезапуска.

## Повторный запуск и диагностика

```sh
.venv/bin/python -m scripts.learning_lab.stand start
.venv/bin/python -m scripts.learning_lab.stand check
.venv/bin/python -m scripts.learning_lab.stand restart learning
LAB_COMPANIONS_TEST=1 LEARNING_LAB_TEST=1 .venv/bin/python -m pytest -q scripts/learning_lab/test_companions.py services/courses/tests/test_learning_profiles.py
```

Доступны start, check, stop и restart. Без списка они охватывают все компоненты. Статус managed означает процесс диспетчера, external означает процесс из отдельного терминала. При остановке диспетчер сверяет PID, время запуска и группу процесса. Он оставляет внешние процессы и PostgreSQL работающими. Для полного выключения сначала остановите процессы диспетчера и внешние терминалы стенда, затем отдельно выполните `.venv/bin/python -m scripts.learning_lab.database stop --instance demo`. Данные сохранятся. При новом запуске порт PostgreSQL может измениться. Каждый сервер должен запуститься заново.

| Компонент | Что проверяет check |
| --- | --- |
| companions | Memory 19542, User Profile 19543, Agent Profile 19544 и проверка пары 19545 отвечают на /health/ready |
| library | заголовок OpenAPI на 19551 |
| ollama | имя и контрольная сумма модели на 19554 |
| web | готовность Courses на 19550 |
| voice | порты распознавания 19564 и голосового WebSocket 19562 |
| enrichment, learning, a1, transfer | наличие живого процесса. Отдельные сквозные проверки подтверждают выполнение операций |

Логи процессов и конфигурация находятся внутри `~/.local/share/persea-learning-lab/demo/{run,companions}`. Клиент Courses читает только `companions/client.json`. Учётные данные для записи в User Profile и публикации персонажей в него не входят. При повторном запуске выданные однажды разрешения не восстанавливаются, забытые данные не создаются заново.

В проверке персонализации у Миры явно задана подробность ответа. Настройка видео доступна только по запросу и не применяется автоматически. Просьба об одном коротком примере хранится только в контакте с Верой. У Ильи собственная манера подачи, нет доступа к памяти Веры и разрешения проявлять инициативу. Оба преподавателя используют первую опубликованную редакцию. Тест проверяет также отказ для другого приложения, арендатора и ученика. Данные контакта не попадают в общую библиотеку.
