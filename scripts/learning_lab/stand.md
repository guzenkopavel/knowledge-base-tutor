# Локальный учебный стенд

Для запущенного стенда откройте [инструкцию по трём занятиям](pilot-mvp-guide.md), [результаты](pilot-mvp-report.md) и [список открытых проверок](pilot-mvp-backlog.md).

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
.venv/bin/python -m scripts.learning_lab.publish --mastery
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
| library | авторизованный запрос capabilities на 19551 с проверкой доступа к БД |
| ollama | имя и контрольная сумма модели на 19554 |
| web | готовность Courses на 19550 |
| voice | порты распознавания 19564 и голосового WebSocket 19562 |
| enrichment, learning, a1, transfer | наличие живого процесса. Отдельные сквозные проверки подтверждают выполнение операций |

Логи процессов и конфигурация находятся внутри `~/.local/share/persea-learning-lab/demo/{run,companions}`. Клиент Courses читает только `companions/client.json`. Учётные данные для записи в User Profile и публикации персонажей в него не входят. При повторном запуске выданные однажды разрешения не восстанавливаются, забытые данные не создаются заново.

Library при первом запуске создаёт собственные синтетические учётные данные до проверки готовности. Если PostgreSQL остановился и получил новый порт, перезапустите принадлежащие диспетчеру процессы через `stand restart`. Процессы из отдельных терминалов диспетчер не останавливает.

## Путь Ф6 с DeepTutor

В режиме demo текущая опубликованная редакция `physics-intro` выбирается при старте Courses. После публикации новой редакции перезапустите `web`, `learning`, `a1` и `transfer`, чтобы они использовали одинаковый выбор. Прежние зачисления сохраняют своего исполнителя. Журналы DeepTutor находятся в закрытом каталоге `demo/mastery`. Модель работает через локальную Ollama согласно [инструкции](local-model.md).

Редакции `-dt2` включают учебные тексты для каждой цели и отдельные разрешения на обработку моделью. Для обновления существующего demo сначала запустите `.venv/bin/python -m scripts.learning_lab.library`, затем `.venv/bin/python -m scripts.learning_lab.publish --mastery` и перезапустите указанные процессы. Публикация сохраняет старые редакции и зачисления. Вход в профили пилота находится в разделе «Профили пилота». Алина и Даниил предназначены для Ф6, Никита для Ф9, Ева для AppSec. При переходе из Ф6 используйте предпросмотр Ф9 с выбранной предыдущей программой. Для нового ученика доступен импорт Ф9.

Откройте [учебную мастерскую](http://127.0.0.1:19550/?learning=1), войдите как Мира и начните вводную физику для 6-го класса. В занятии доступны вопрос, поля ответа и реплики преподавателю. После отправки дождитесь квитанции. Ссылка занятия сохраняет зачисление при перезагрузке. При недоступности проверки используйте «Проверить статус занятия». Не отправляйте ответ заново, пока исход предыдущего запроса не подтверждён.

В проверке персонализации у Миры явно задана подробность ответа. Настройка видео доступна только по запросу и не применяется автоматически. Просьба об одном коротком примере хранится только в контакте с Верой. У Ильи собственная манера подачи, нет доступа к памяти Веры и разрешения проявлять инициативу. Оба преподавателя используют первую опубликованную редакцию. Тест проверяет также отказ для другого приложения, арендатора и ученика. Данные контакта не попадают в общую библиотеку.

## Проверки Web

После сборки Web переключение профиля можно проверить без запуска модели

```sh
npm run build --workspace @persea/courses-web
node apps/courses-web/tests/switch-profile.mjs
```

Для живой проверки диалога согласуйте свободное окно Ollama. Команды запускают подготовку программы при отсутствии зачисления и отправляют один ответ. Они сохраняют историю профиля. Повторный запуск может отправить ещё один ответ, поэтому сначала проверьте занятие вручную.

```sh
LAB_QA_ACTOR=pilot-f6-recheck LAB_COURSE=f6 node apps/courses-web/tests/mastery-live.mjs
LAB_QA_ACTOR=pilot-f9 LAB_COURSE=f9 LAB_PREVIEW=import node apps/courses-web/tests/mastery-live.mjs
LAB_QA_ACTOR=pilot-appsec LAB_COURSE=appsec LAB_PREVIEW=request node apps/courses-web/tests/mastery-live.mjs
```

Добавьте `LAB_PREVIEW_ONLY=1`, чтобы остановиться на готовом предпросмотре и проверить его восстановление без зачисления. Профиль для этого режима должен ещё не иметь зачисления по выбранной программе. Команда ниже проверяет один выбранный блок существующего предпросмотра и запускает его повторную подготовку. Она расходует локальный бюджет модели. Подставьте публичный ID и ID блока из интерфейса и согласуйте окно Ollama.

```sh
LAB_QA_ACTOR=pilot-f9 LAB_COURSE=f9 LAB_PREVIEW=import LAB_PREVIEW_ONLY=1 node apps/courses-web/tests/mastery-live.mjs
LAB_QA_ACTOR=pilot-f9 LAB_PREVIEW_ID=PUBLIC_ID LAB_BLOCK_ID=read node apps/courses-web/tests/preview-retry.mjs
```

При незавершённом предпросмотре команда выводит его публичный ID и статусы обязательных блоков. Откройте профиль и предпросмотр вручную. Повторная подготовка запускается только для выбранного блока по действию пользователя.

## AC-57 с прерыванием подготовки

Согласуйте окно Ollama и запустите всю группу под одним владельцем среды.
Команда поднимает Library и Web на портах 19671 и 19670, публикует
синтетическую редакцию и открывает предпросмотр в Chrome. Введите напечатанный
публичный ID по запросу команды. Повторное открытие выполняется после
проверки прерывания.

```sh
.venv/bin/python -B -m scripts.learning_lab.session -- zsh scripts/learning_lab/ac57-session.zsh
```

Worker останавливается после первого сохранённого draft. Тест сокращает срок
аренды только в выделенной БД, затем штатный worker продолжает работу.
Проверяются сохранённый draft, расход и готовность обязательных частей. Аудио
остаётся необязательным. По завершении нажмите Enter для остановки группы.
Временная БД и её том удаляются после проверки владения. При сбое очистки
сохранится приватный реестр для проверки. Повторный запуск создаёт новую
изолированную среду.

## Проверка пересмотра в отдельной среде

Из корня репозитория выполните команду после сборки Web

```sh
npm run build --workspace @persea/courses-web
node apps/courses-web/tests/reviews-live.mjs
```

Проверка сама запускается под владельцем временной среды, создаёт синтетическую
сдачу и проходит обращение, предложение проверяющего и подтверждение владельца.
После завершения контейнер и том этой среды удаляются. Для обычного стенда
используйте адрес `http://127.0.0.1:19550`.

## Проверки учебного поля и восстановления

Из корня checkout можно проверить публичные представления и восстановление в Chrome без вызова модели

```sh
npx tsx --test apps/courses-web/tests/lesson-motion.test.ts
node apps/courses-web/tests/lesson-space-ui.mjs
node apps/courses-web/tests/assembly-ui.mjs
node apps/courses-web/tests/mastery-recovery-ui.mjs
```

Проверка сборок получает открытые данные из компилятора Courses для А-17, F1, G6 и G9. Проверки интерфейса используют отдельный временный Vite и управляемые ответы. Они подтверждают отображение и восстановление, но не выбор инструмента моделью. Проверка фиксированной политики использует отдельные PostgreSQL и Library

```sh
LEARNING_LAB_TEST=1 .venv/bin/python -m pytest -q services/courses/tests/test_fixed_course_policy.py
```

Тест создаёт синтетические редакции и зачисления в выделенной среде. Доступ к модели ему не нужен.

При `LEARNING_LAB_TEST=1` каждый запуск pytest получает приватный временный
каталог. Имена с `-tests` переиспользуются только внутри этого запуска.
Для тестов нужен локально доступный образ `pgvector/pgvector:pg17`.
Одноразовые контейнеры не скачивают образы. При отсутствии образа проверка
завершается ошибкой до создания контейнера.
`LEARNING_LAB_TEST_NAMESPACE` меняет суффикс имени внутри каталога. Между
запусками состояние не переносится. Обычный CLI без тестового режима сохраняет
прежнее поведение.

Отдельный процесс наблюдения получает EOF при завершении pytest, включая
SIGKILL родителя. Он сверяет метки владельца и экземпляра, ID контейнера,
том и отсутствие других пользователей тома. После удаления контейнера проверяет
также свободные тома с точной меткой экземпляра, которые мог оставить сбой
`docker run`. При несовпадении меток ресурс остаётся на месте, реестр сохраняется
в приватном временном каталоге. При остановке самого процесса наблюдения или
выключении компьютера проверьте этот реестр вручную. Общие образы не удаляются.

Для проверки отзыва AC-127 в одной среде нужны зависимости Courses и
`services/common/requirements.txt`, включая `requests` и `tiktoken`.
Установка и запуск на отдельной тестовой базе

```sh
uv pip install --python .venv/bin/python -r services/common/requirements.txt
LEARNING_LAB_TEST=1 LEARNING_LAB_POOL=1 .venv/bin/python -m pytest -q \
  services/courses/tests/test_mastery_source_revocation.py
```

Тест поднимает настоящие Library и Memory на новой одноразовой базе,
использует синтетический ответ преподавателя и проверяет отзыв перед
отложенной озвучкой. Внешняя модель и действующий стенд не используются.
Для ручной работы используйте отдельный обычный экземпляр. База pytest удаляется
после завершения процесса. Проверка контрольных сумм миграций остаётся включённой.

```sh
.venv/bin/python -m pytest -q scripts/learning_lab/test_database_namespace.py
LEARNING_LAB_TEST=1 LEARNING_LAB_TEST_NAMESPACE=v3 \
  .venv/bin/python -m pytest -q services/courses/tests/test_learning_transfer.py
```

Проверка входа по ссылке использует существующий личный предпросмотр. Задайте публичные ID замысла и предпросмотра, принадлежащие профилю «Проверка голосового замысла».

```sh
LAB_INTENT_ID=81b0abb8-a397-4ee1-b3f7-e33805e296dd \
  LAB_PREVIEW_ID=personal-552bca11-b67b-46a9-b5ff-a792afc88e6f \
  node apps/courses-web/tests/intent-link-ui.mjs
LAB_VOICE_INTENT_ID=81b0abb8-a397-4ee1-b3f7-e33805e296dd \
  node apps/courses-web/tests/voice-playback-live.mjs
```

Первая проверка открывает ссылку из двух чистых браузерных контекстов и проверяет изоляцию профилей. Вторая запускает локальный синтез речи и проверяет завершение, остановку и квитанции в журнале. Уведомление о смене устройства и отказ синтеза имитируются в браузере. Физическое аудиоустройство этим тестом не проверяется.

Для проверки передачи работы между двумя клиентами используйте отдельный профиль
«Проверка смены канала». Команда с `LAB_CHANNEL_LIVE=1` может вызвать локальную
модель при создании занятия. Согласуйте окно с другими проверяющими. Если карточка
уже открыта, укажите публичный ID зачисления, чтобы не создавать новое.

```sh
LAB_CHANNEL_LIVE=1 LAB_ENROLLMENT_ID=546d463e-92a9-4f7a-a05f-4d626aa85376 \
  node apps/courses-web/tests/channel-live.mjs
LAB_CHANNEL_LIVE=1 LAB_CHANNEL_RESUME_DRAFT=1 \
  LAB_ENROLLMENT_ID=546d463e-92a9-4f7a-a05f-4d626aa85376 \
  node apps/courses-web/tests/channel-live.mjs
LAB_ENROLLMENT_ID=546d463e-92a9-4f7a-a05f-4d626aa85376 \
  node apps/courses-web/tests/channel-close.mjs
```

Первый проход использует браузерный микрофон с синтетической русской записью и
локальное распознавание, сохраняет подтверждённый черновик. Второй проход продолжает
с сохранённого черновика, проверяет озвучивание и передачу между двумя контекстами.
Проверка закрытия сохраняет работу и возобновляет встречу. Ни один проход не сдаёт
ответ за ученика. Проверка фоновой вкладки использует событие видимости браузера,
физический микрофон и динамики требуют отдельного ручного осмотра.

## Учебные инструменты в Web

Проверка интерфейса с открытыми проекциями компилятора работает без модели

```sh
node apps/courses-web/tests/presentation-ui.mjs
LEARNING_LAB_TEST=1 .venv/bin/python -m pytest -q scripts/learning_lab/test_dt4_programs.py
```

Проверка видимости включает узкий экран, прозрачного предка, перекрытие,
частичный показ, изменение адреса и конфликт управления. Управляемый браузерный
хост не подтверждает выбор инструмента преподавателем.

Для живого прохода согласуйте свободное окно локальной модели. Команда создаёт
зачисление только у свободного синтетического профиля и отправляет не более
одного содержательного запроса. После получения представления два браузерных
контекста открывают его и проверяют квитанции. Ответ ученика не сдаётся.

```sh
LAB_TOOLS_LIVE=1 node apps/courses-web/tests/tools-live.mjs
```

Если представление уже создано, укажите его публичный `LAB_ENROLLMENT_ID`.
Профиль выбирается через `LAB_TOOLS_PROFILE`, курс через `LAB_TOOLS_COURSE`.
По умолчанию используется «Проверка инструментов Ф6». Отсутствие выбора
инструмента или карточки фиксируется отдельно. Для ручного открытия используйте
тот же профиль на `http://127.0.0.1:19550/?learning=1`.

Исследовательские данные F2/F4/G6/G9 доступны только при явной публикации
`--research` в экземпляре `dt4-tests`. Пилотные редакции сохраняют исходные
независимые пробы. Публикацию проверяют в отдельной БД с работающим Library

```sh
LEARNING_LAB_TEST=1 LEARNING_LAB_TEST_NAMESPACE=dt4p \
  .venv/bin/python -B -m scripts.learning_lab.dt4_programs --instance dt4-tests --publish
```

Для этой команды нужен Library соответствующей тестовой БД. Нельзя направлять
тестовую публикацию в Library demo. `COURSES_LESSON_TOOLS=1` применяется к
новым привязкам. Старые привязки сохраняют прежний допуск.

Выбор входного устройства проверяется в Chrome с синтетическим микрофоном
и настоящим браузерным интерфейсом устройств. Проверка закрывает голосовой
допуск без отправки ответа.

```sh
LAB_VOICE_DEVICE_LIVE=1 node apps/courses-web/tests/voice-device-live.mjs
```

Проверка представлений в Chrome использует проекции компилятора и управляемый
браузерный стенд. Она проверяет видимость частей, перекрытия, отметки, ручное
управление, ограниченные возможности устройства и доступные имена нейтрального
макета. Она не подтверждает выбор инструмента моделью.

```sh
node apps/courses-web/tests/presentation-ui.mjs
```

`tools-live.mjs` выполняет не более одного содержательного запроса при создании
нового зачисления. При существующем `LAB_ENROLLMENT_ID` новый запрос запрещён
без явного `LAB_TOOLS_SEND=1`. Если модель не выбрала представление, проверка
завершается с ошибкой и сохраняет зачисление для осмотра.

Проверка двух редакторов черновика работает без модели. Она проверяет загрузку
чужой сохранённой версии, конфликт локальных изменений и явный выбор версии.

```sh
node apps/courses-web/tests/mastery-draft-ui.mjs
```

При добавлении синтетических профилей к работающему экземпляру выдайте права
только указанным профилям. Команда повторно проверяет доступ через Library.
Существующие профили и их права сохраняются.

```sh
.venv/bin/python -m scripts.learning_lab.library --instance demo \
  --provision-profile pilot-tools-f6-web --provision-profile pilot-tools-f6-assess
```

Для согласованной синтетической диагностики можно временно включить метрики
шлюза только у demo worker. После проверки дождитесь пустой очереди и
перезапустите worker без переменной. По умолчанию метрики выключены.

```sh
COURSES_MASTERY_DIAGNOSTICS=1 .venv/bin/python -m scripts.learning_lab.stand restart learning
.venv/bin/python -m scripts.learning_lab.stand restart learning
```

## Разбор закрытой встречи

Сервис `meeting-review` обрабатывает принятые работы отдельно от живого
занятия. Для проверки остановки обработчика остановите только этот сервис.
Встречу можно закрыть и возобновить через Web, а разбор продолжится после
запуска. Черновики не отправляются при закрытии. Историю разборов можно
открыть из занятия после возобновления.

```sh
.venv/bin/python -m scripts.learning_lab.stand stop meeting-review
.venv/bin/python -m scripts.learning_lab.stand start meeting-review
.venv/bin/python -m scripts.learning_lab.stand check learning meeting-review web
```

При проверке используйте свежую самостоятельную работу. Старые сдачи без
связи с встречей не получают такую связь задним числом. Остановка обработчика
не отменяет уже выполненный разбор.

## Проверка переноса исполнителя Mastery

Для нового профиля «Проверка переноса Ф6» выданы `learn` и `transfer` на
собственное зачисление. Остальные учебные профили сохраняют прежние права.
Перенос требует свободной очереди, сверки снимка и отдельного подтверждения.
При неизвестном результате сначала восстановите состояние операции. Историю
старого поколения сохраняйте. Подробности проверки описаны в
[инструкции по переносу](transfer.md).

Для ручной проверки предназначены отдельные профили «Ручной урок Ф6»,
«Ручной урок Ф9» и «Ручной урок А-17». Их следует оставить без зачислений до
начала ручного прохода. Каждый получает только `learn`.

Для добавления нового синтетического профиля без изменения существующих
учётных записей выполните следующие команды. Они создают только указанный
профиль и его разрешения Library.

```sh
.venv/bin/python -m scripts.learning_lab.bootstrap --profile pilot-transfer-f6
.venv/bin/python -m scripts.learning_lab.library --provision-profile pilot-transfer-f6
.venv/bin/python -m scripts.learning_lab.stand restart web
```

Отдельная редакция самостоятельной пробы F1 доступна профилям
«Проверка самостоятельной F1» и «Повторная проверка самостоятельной F1».
При установке создаются отдельные ресурсы
обучения и проверки и регистрируется исполнитель Mastery. Существующие
редакции и зачисления сохраняются.

```sh
.venv/bin/python -m scripts.learning_lab.bootstrap --profile pilot-f6-f1
.venv/bin/python -m scripts.learning_lab.library --provision-profile pilot-f6-f1
.venv/bin/python -m scripts.learning_lab.bootstrap --profile pilot-f6-f1-recheck
.venv/bin/python -m scripts.learning_lab.library --provision-profile pilot-f6-f1-recheck
.venv/bin/python - <<'PY'
import os
from scripts.learning_lab.database import start
from scripts.learning_lab import pilot_f1

env = start("demo")
os.environ.update(env)
pilot_f1.install(env)
pilot_f1.publish(env)
PY
```

Проверка первого входа в отдельный курс выполняется кнопкой «Начать курс».
Скрипт `pilot-f1-start-live.mjs` сохраняет маркер зачисления и не повторяет
запрос при неизвестном исходе. После первого хода проверьте фактическую
карточку и её критерии перед сдачей. Если вопрос не соответствует критерию,
остановите сдачу и проверьте доступность уточнения и перехода к практике.

Для повторного профиля используйте отдельный маркер зачисления. Перед
диагностикой проверьте версию занятия и отсутствие активной карточки.
Предпочтение темы необязательно и не содержит ответа на задачу.

```sh
LAB_PILOT_F1_START_LIVE=1 LAB_PILOT_F1_RECHECK=1 node apps/courses-web/tests/pilot-f1-start-live.mjs
LAB_PILOT_DIAGNOSTIC_LIVE=1 LAB_ENROLLMENT_ID="$enrollment_id" LAB_PROFILE="Повторная проверка самостоятельной F1" LAB_EXPECT_VERSION="$version" node apps/courses-web/tests/pilot-diagnostic-live.mjs
```

Для проверки управления временем у уже выданного учебного показа укажите
зачисление и профиль. Скрипт проверяет источник F1, показанные панели и
измеряет видимое время воспроизведения. Он не отправляет запрос преподавателю.

```sh
LAB_AC59_LIVE=1 LAB_ENROLLMENT_ID="$enrollment_id" LAB_PROFILE="Проверка переноса Ф6" node apps/courses-web/tests/ac59-live.mjs
```

## Самостоятельная работа F1 и восстановление

Версию берите из проекции `mastery`, а не из версии зачисления.
Перед каждым действием проверьте профиль, источник опоры, вопрос и состояние
предыдущей команды. Команды ниже выполняют реальные локальные действия.
Для ходов преподавателя и сдачи согласуйте свободный слот Ollama.
Маркеры в каталоге `demo/transfer-checks` сохраняются после действия.
При потере ответа сверяйте исходную операцию в Web. Удалять маркер ради
повторной отправки нельзя.

После вводной карточки start-ruler сохраните ответы по показанным критериям.
Для приведённой синтетической опоры примеры значений передаются явно.

```sh
LAB_ASSESSMENT_WORK_LIVE=1 LAB_ENROLLMENT_ID="$enrollment_id" \
LAB_ASSESSMENT_PROFILE="Повторная проверка самостоятельной F1" LAB_WORK_STAGE=draft \
LAB_CRITERION_ANSWERS='{"Показать начало и конец остановки.":"С 1 до 2 с","Назвать путь и единицы измерения.":"3 м"}' \
node apps/courses-web/tests/assessment-work-live.mjs

LAB_ASSESSMENT_WORK_LIVE=1 LAB_ENROLLMENT_ID="$enrollment_id" \
LAB_ASSESSMENT_PROFILE="Повторная проверка самостоятельной F1" LAB_WORK_STAGE=submit \
LAB_DRAFT_REVISION="$draft_revision" LAB_START_RULER_VERIFIED=1 \
node apps/courses-web/tests/assessment-work-live.mjs
```

После подтверждения сдачи закройте встречу через `assessment-meeting-live.mjs`
со стадией `close`, идентификаторами встречи и сдачи и версией работы.
Разбор можно проверить через `meeting-review-live.mjs` без записи.
При `review_required` и разрешённом повторе кнопка разбора ставит ту же
неизменяемую работу на проверку. Для одноразового запуска используется
`intro-review-retry-live.mjs` с `LAB_REVIEW_RETRY_LIVE=1`,
`LAB_MEETING_ID`, `LAB_SUBMISSION_ID`, `LAB_ENROLLMENT_ID` и `LAB_PROFILE`.
Возобновление создаёт новую встречу.

```sh
LAB_ASSESSMENT_MEETING_LIVE=1 LAB_ENROLLMENT_ID="$enrollment_id" \
LAB_ASSESSMENT_PROFILE="Повторная проверка самостоятельной F1" LAB_MEETING_STAGE=resume \
LAB_MEETING_ID="$closed_meeting_id" LAB_CLOSED_WORK_ID="$submission_id" \
LAB_CLOSED_WORK_REVISION="$work_revision" node apps/courses-web/tests/assessment-meeting-live.mjs

LAB_PILOT_DIAGNOSTIC_LIVE=1 LAB_ENROLLMENT_ID="$enrollment_id" \
LAB_PROFILE="Повторная проверка самостоятельной F1" LAB_EXPECT_VERSION="$mastery_version" \
LAB_DIAGNOSTIC_STAGE=journey LAB_DIAGNOSTIC_PREFERENCE="Хочу самостоятельно определить полный пройденный путь по линейке. Покажите опору и предложите карточку для ответа." \
node apps/courses-web/tests/pilot-diagnostic-live.mjs
```

## Ф9 и ручной перенос

Профиль «Ручной перенос Ф6» выделен для самостоятельного ручного прохода.
Он остаётся пустым до входа ученика и имеет отдельный узкий допуск к
пилотным F1, F2 и F4. Автор не зачисляет ученика. Порядок действий,
проверки обеих веток и журнал реального прогона находятся в
[проверке импорта Ф9](f9-import-verification.md).

Для проверки каталога без зачислений используйте

```sh
node apps/courses-web/tests/manual-f6-catalog-ui.mjs
```

После неопределённого результата сдачи не повторяйте отправку. Дождитесь
обновления API, которое различает получение работы и подтверждение оценки.
Кнопка «Сверить результат» читает исходную команду. Новое задание или
зачисление требует отдельного действия ученика.

## Параллельный запуск стенда

При запуске нескольких служб один экземпляр использует локальную блокировку
`bootstrap.lock` и сессионную блокировку PostgreSQL на время создания ролей,
баз и проверки миграций. Проверка не меняет права существующих служб.
Для проверки на новом изолированном контейнере используйте команду

```sh
LEARNING_LAB_BOOTSTRAP_TEST=1 .venv/bin/python -m pytest -q scripts/learning_lab/test_database_bootstrap.py
```

Тест и его дочерние процессы используют один временный экземпляр. Процесс
наблюдения удаляет его контейнер, том и временный каталог после завершения.

Контроль 26 декабря 2026 года выполнил `test_database_bootstrap.py` один раз
с локальным `pgvector/pgvector:pg17` и `--pull=never`. Результат — 1 passed за
22,95 с. По метке экземпляра наблюдались один контейнер и один том. После
завершения временный каталог исчез. Множества ID до и после совпали для
контейнеров (245), образов (44) и томов (213). Собственных остатков не было.
Проверки SIGKILL и группового SIGTERM выполнены с поддельным Docker CLI.
Они не подтверждают поведение при выключении компьютера или гибели самого
процесса наблюдения.

Для контроля инвентаризации до и после эксперимента доступны команды чтения

```sh
docker ps -aq --no-trunc
docker image ls -aq --no-trunc
docker volume ls -q
```

Сравнивайте множества ID, а для томов — имена. Сверяйте собственные ресурсы
по меткам `persea.test.owner` и `persea.test.instance`. После эксперимента
новых собственных контейнеров, томов и образов должно остаться ноль. При
несовпадении сохраняйте реестр и проверяйте конкретные ресурсы. Команды
глобального `prune` не применяются.

Для выданной карточки journey сначала проверьте содержание задания и опору.
В синтетическом примере с t=[0,2,4,6] и x=[0,6,6,2] скрипт отмечает
интервал вручную, переносит его в критерий остановки и включает микрофон.
После захвата он показывает расшифровку и закрывает браузер без добавления
в форму. Если расшифровка соответствует фразе из примера, восстановите её
и явно подтвердите редактирование числовой формы.

```sh
LAB_JOURNEY_WORK_LIVE=1 LAB_ENROLLMENT_ID="$enrollment_id" LAB_PROFILE="Повторная проверка самостоятельной F1" node apps/courses-web/tests/journey-work-live.mjs
LAB_JOURNEY_WORK_LIVE=1 LAB_JOURNEY_RESUME=1 LAB_JOURNEY_VOICE_RESTORE=1 \
LAB_JOURNEY_VOICE_CONFIRM=1 LAB_JOURNEY_VOICE_EDIT=1 LAB_ENROLLMENT_ID="$enrollment_id" \
LAB_PROFILE="Повторная проверка самостоятельной F1" node apps/courses-web/tests/journey-work-live.mjs
```

Проверяйте сохранённую версию и происхождение обеих частей перед единственной
сдачей. После подтверждения закройте встречу и прочитайте разбор.

```sh
LAB_ASSESSMENT_WORK_LIVE=1 LAB_ENROLLMENT_ID="$enrollment_id" \
LAB_ASSESSMENT_PROFILE="Повторная проверка самостоятельной F1" LAB_WORK_STAGE=submit \
LAB_DRAFT_REVISION="$draft_revision" LAB_JOURNEY_VERIFIED=1 \
node apps/courses-web/tests/assessment-work-live.mjs

LAB_REVIEW_LIVE=1 LAB_REVIEW_CURRENT=1 LAB_ENROLLMENT_ID="$enrollment_id" \
LAB_ASSESSMENT_PROFILE="Повторная проверка самостоятельной F1" node apps/courses-web/tests/meeting-review-live.mjs
```

Для перехода от тренировочной линейки к новой самостоятельной задаче
сначала проверьте версию, текст вопроса и подтверждённый предыдущий ход.
Отправьте одно сообщение готовности, затем отдельно запросите диагностику,
если она доступна. Сообщение само по себе не подтверждает выдачу задания.

```sh
LAB_READINESS_MESSAGE_LIVE=1 LAB_ENROLLMENT_ID="$enrollment_id" \
LAB_PROFILE="Проверка переноса Ф6" LAB_EXPECT_VERSION="$mastery_version" \
LAB_EXPECT_PROMPT="Готовы ли вы к этому?" \
LAB_READINESS_MESSAGE="Да, я готов самостоятельно решить новую задачу F2 без подсказок. Прошу открыть её." \
node apps/courses-web/tests/readiness-message-live.mjs

LAB_PILOT_DIAGNOSTIC_LIVE=1 LAB_ENROLLMENT_ID="$enrollment_id" \
LAB_PROFILE="Проверка переноса Ф6" LAB_EXPECT_VERSION="$mastery_version" \
LAB_DIAGNOSTIC_STAGE=journey \
LAB_DIAGNOSTIC_PREFERENCE="Сейчас передо мной ещё прежний пример. Готов решить новую задачу про полный путь и остановку самостоятельно, откройте карточку с другими данными" \
node apps/courses-web/tests/pilot-diagnostic-live.mjs
```
