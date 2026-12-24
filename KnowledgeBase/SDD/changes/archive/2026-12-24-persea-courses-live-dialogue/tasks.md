# Persea Courses Live Dialogue — план для двух разработчиков

Status: complete
Spec: spec.md
Design: design.md
Execution profile: guided
Execution scope: change
Evidence profile: strict
Knowledge update: `KnowledgeBase/architecture/persea-courses.md` — состояния занятия, разбор и перенос, `KnowledgeBase/architecture/voice-runtime.md` — course.v2, отмена и воспроизведение, `KnowledgeBase/architecture/companion-services.md` — проверка оснований при выдаче, `KnowledgeBase/architecture/service-contracts.md` — версии и безопасный откат. Обновить в T-016 вместе с индексом.

[Спецификация](spec.md) · [Архитектура](design.md) · [Обязательная приёмка](inputs/acceptance.md)

Реализация начата. Снимок исходной сборки сохранён до изменения кода. Единственный план ведётся в интеграционном дереве. Перед каждой задачей читать spec.md, соответствующий раздел design.md, протокол и статьи Knowledge этой задачи.

## Evidence strategy

- Primary verifier: единый отчёт inputs/conformance.md на общей сборке в T-015. Обязательны AT-01–14, технические пороги C1–C6 в каждой применимой группе и четыре сценарные пары C7. Прослушивание пятью участниками факультативно. Отсутствие этого эксперимента обозначить в отчёте, не приписывать аудитории оценку.
- Early verification: T-001 сохраняет исходную сборку до правки кода. T-003 проверяет границы времени. T-004 проверяет совместимость схем. T-009–011 проверяют остановку и отзыв до выпуска. T-012 раздельно измеряет запуск и оценивание до выбора дальнейшего ускорения.
- Escalation: при нарушении изоляции, преждевременной выдаче, дубле, ложной сдаче или обходе помощи остановить затронутый путь. При недостижении порога, росте потерь и вынужденных подтверждений вернуть задачу владельцу, повторить парную серию после исправления. Для смены провайдера, полномочий и редакции применять правила протокола. До устранения пробела T-FINAL не получает ready.

## Разделение работы

| Участок | Павел | Коллега | Результат передачи |
|---|---|---|---|
| Старт | T-001, T-003 | T-002, T-004 | Снимок, контрольные входы и схемы |
| Смысл и состояние | T-005, T-007 | T-006, T-008 | Рендерер, адресуемая выдача и наблюдение операции |
| Звук и ожидание | T-010 | T-009, T-011, T-012 | Клиентский курсор, голосовой канал и измерения движка |
| Сборка | T-013 | T-014 | Живой сценарий и проверка отказов |
| Приёмка | T-015, T-016 | Сверка серверных свидетельств и запуска | Единый отчёт и знания |

Павел ведёт apps/courses-web, правила курса, политику преподавателя в messages.py и итоговую документацию. Коллега ведёт пакеты контрактов, миграции, HTTP, выдачу, движок и Voice. Согласованные примеры меняются вместе с обеими сторонами обмена. После T-001 и T-002 можно независимо вести T-003, T-004 и T-005. T-010 использует управляемый транспорт, пока коллега готовит v2. T-011 и T-012 не блокируют сборку T-013, но обязательны перед общей проверкой T-014. Плановая параллельность не означает одновременный запуск конкурирующих измерений на одном Mac.

## Где проверяем приёмку

| Сценарии | Где впервые проверяем поведение | Что перепроверяем на общей сборке в T-015 |
|---|---|---|
| AT-01 | T-007, T-009, T-010 | Четыре сочетания режимов и смена во время хода |
| AT-02–05 | T-005–007, T-013 | L01–L09, различия проверки с помощью и без неё, пересмотр |
| AT-06 | T-011, T-013 | L10, P1–P4, восстановление договорённости |
| AT-07–08 | T-009–011, T-014 | L11–L12, прерывание и потеря прав |
| AT-09–11 | T-003, T-008, T-010–012 | Время до содержания по отдельным группам, непрерывность речи |
| AT-12 | T-005, T-013 | Четыре обязательные пары C7 |
| AT-13–14 | T-013, T-014 | A01–A11, смена движка, сбои, конкуренция вкладок и откат |

## Сверка плана

Готов — сверены USR-1–4, девять новых требований, AT-01–14, L01–L12 и исходники SRC-1–7. Выделены проверка базовой версии до правки кода, независимые временные границы, совместимость строгих схем и точной версии миграций, параллельная подготовка клиента и сервера, испытание отказов и обязательное завершение. Доказательства реализации ещё не получены.

## Задачи

### T-001: Зафиксировать исходную сборку и одинаковые входы

- Status: done
- Owner: Павел
- Depends on: none
- Covers: REQ-COURSE-027, REQ-VOICE-72
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/service-contracts.md`
- Work: До любой правки продуктового кода сохранить локальный снимок исходников предыдущего пилота, включая незакоммиченные и новые файлы, список контрольных сумм, схемы, версии бинарников и конфигурацию без секретов. В inputs/baseline.md описать восстановление, группы по acceptance.md и генерацию WAV с размеченным концом речи. Выделить разные БД, home и порты для двух сборок.
- Boundaries: Git 2646384 один не воспроизводит пилот. Не копировать ключи, записи и базы пользователей. Исходную сборку больше не редактировать.
- Done when: Коллега может восстановить пилот, запустить отдельного ученика и назвать сравниваемые группы.
- Verification: Сверить SHA-256 SRC-2–5, публикацию english-foundations/1 и доступность исходного v1. Сохранить идентификатор снимка и выбросить из него временные данные.

#### Completion

- Changed: [Снимок и методика](inputs/baseline.md), закрытый архив и манифест.
- Contract: SRC-2–5 совпали, 969 файлов сохранены до продуктовых изменений.
- Boundaries: отдельная БД 18749 и новый ученик, без копирования локальных данных.
- Leading risk: путаница сборок при общей машине. Сверять SHA-256 и разносить серии во времени.
- Evidence: подтверждено запуском — shasum, npm ci, vite build, pilot --publish --new-learner, course-contract 2/2 на снимке. Команды в baseline.md, код 0.
- verify_now: yes — исходная версия готова для T-003.

### T-002: Согласовать примеры обмена Courses, Voice и Web

- Status: done
- Owner: Коллега
- Depends on: none
- Covers: REQ-COURSE-022, REQ-COURSE-023, REQ-COURSE-024, REQ-COURSE-026, REQ-VOICE-72, REQ-VOICE-73, REQ-VOICE-74
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/service-contracts.md`, `KnowledgeBase/architecture/voice-runtime.md`
- Work: По design §2–3 подготовить inputs/contracts.md и синтетические примеры успешного, устаревшего, отменённого и повторного запроса, разметки RU/EN и разрешений v1/v2. Передать Павлу примеры для клиентских тестов. До T-001 менять только материалы изменения.
- Boundaries: Учесть строгие DTO и билет одной версии. Не передавать произвольный текст клиента на синтез.
- Done when: У каждого поля указан владелец, ключ, единица, правило повтора и отказа. Различимы operationId, requestId и playbackId.
- Verification: Вместе разобрать L04, L09 и L11 по шагам, включая отмену до первого PCM, два окна и закрытую карточку.

#### Completion

- Changed: [Синтетические обмены](inputs/contracts.md).
- Contract: Courses владеет итогом и разрешением выдачи, Voice — playbackId и курсором, Web — намерением запроса.
- Boundaries: закрытые DTO, отдельный билет протокола, клиент передаёт адрес выдачи без текста.
- Leading risk: поздний старт после отмены. L11 проверяет отмену до PCM, L04 вторую вкладку, L09 устаревший итог.
- Evidence: сверено по примерам и подтверждено запуском Python, 27 JSONL и границы RU/EN, код 0. Проверки обработчиков в T-004–014.
- verify_now: yes — согласовано для обеих сторон.

### T-003: Получить исходные распределения и проверяемую шкалу времени

- Status: done
- Owner: Павел
- Depends on: T-001, T-002
- Covers: REQ-COURSE-023, REQ-COURSE-027, REQ-VOICE-72
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/voice-runtime.md`
- Work: Расширить стенд apps/courses-web/tests/practice-live.ts и scripts/course-pilot измерениями во внешнем тестовом драйвере без изменения поведения исходной версии. Установить общие метки браузера и модель результата по §8. Снять контроль на сохранённой сборке и подготовить повтор чередующихся пар.
- Boundaries: Отдельно показать холодный вход и нагрузку. Не заменять конец речи кнопкой, первое содержание статусом или недоступную метрику нулём.
- Done when: Из одного хода восстанавливаются стадии и исход. На обоих движках получены предварительные исходные C3 по режимам, неопределённые случаи перечислены.
- Verification: Проверить расчёт p50/p95 на известной последовательности, искусственных разрывах и отмене. Первые пять прогонов на путь служат диагностикой. Финальный контроль повторяет T-015.

#### Completion

- Changed: live-measure.ts, live-observe.js, live-timing.ts, scripts/course-pilot/live-stack.sh, diagnose-grading.py, live_metrics.py и тесты.
- Contract: Исходные C3 по режимам и движкам собраны, метки клиента отделены от серверных времён.
- Boundaries: Пять ходов на путь только диагностика. Пропуски и отмена не подменяются нулём.
- Leading risk: Большой разброс провайдера. В T-015 чередовать серии и раскрыть все исходы.
- Evidence: Подтверждено запуском — 20/20 A02 и две голосовые попытки Chrome в baseline.md, node --import tsx --test apps/courses-web/tests/live-timing.test.ts 2/2, pytest scripts/course-pilot/test_live_metrics.py 4/4, код 0.
- verify_now: yes — проверено перед зависимой работой.

### T-004: Опубликовать совместимые схемы и миграцию

- Status: done
- Owner: Коллега
- Depends on: T-001, T-002
- Covers: REQ-COURSE-022, REQ-COURSE-024, REQ-COURSE-026, REQ-VOICE-72, REQ-VOICE-73, REQ-VOICE-74
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/service-contracts.md`, `KnowledgeBase/architecture/voice-runtime.md`, `KnowledgeBase/architecture/companion-services.md`
- Work: Обновить packages/courses-contracts, экспорт course.v2 в packages/voice-protocol и серверную проверку HTTP/событий. Добавить следующую свободную миграцию после 0006 в services/courses/migrations по §2, с FK к verdicts, версией допуска и уникальностью запроса. Передать обеим сторонам сгенерированные типы.
- Boundaries: Не менять строгие v1, identities, историю или старые миграции. Обновлять Courses как единый комплект со схемой.
- Done when: Новая и обновлённая БД дают одинаковую схему. Старый билет не работает на v2. Дубли не порождают вторую выдачу.
- Verification: В packages/courses-contracts выполнить npm run generate, npm run check и npm test. Проверить оба набора событий у поставщика и потребителя, пустую БД, обновление 0006, повтор миграции и отказ чужой области.

#### Completion

- Changed: HTTP DTO и примеры, сгенерированные типы, course-v2.ts, JSON Schema, проверка протокола, миграция 0007_live_dialogue.
- Contract: Версия допуска и ключ выдачи связаны с конкретным решением через составной FK. Отдельная последовательность на запрос.
- Boundaries: Прежний v1 и предыдущие миграции сохранены.
- Leading risk: Смешанный запуск с новой миграцией. Развёртывать единый комплект Courses.
- Evidence: Подтверждено запуском — npm run generate/check/test в courses-contracts (2), check Voice, node --import tsx --test services/voice-api/tests/course{,-live}-contract.test.ts (4), pytest test_{live_migration,live_contract,http_contract,interaction_contract}.py на PG16.4 (6), повтор миграции после правки (1), код 0.
- verify_now: yes — проверено перед зависимой работой.

### T-005: Сформировать предметный разбор одной попытки

- Status: done
- Owner: Павел
- Depends on: T-001, T-002
- Covers: REQ-COURSE-024, REQ-COURSE-025
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/companion-services.md`
- Work: В services/courses/rules выделить формирование смысловых частей для редакции A1 и нейтральный безопасный вариант. На входе подтверждённое решение, помощь, история цели, роли, язык и следующий шаг. Передать коллеге интерфейс функции и эталоны по §5.
- Boundaries: Не менять оценивание, manifest, credit, сроки, модель движка или исходный reason. Исключить личные данные и решения активных задач.
- Done when: A04 отличается от A11, A06 от A10, A08 не содержит оценки. В повторной ошибке меняется совет. Отсутствие разрешённого действия не вызывает next.
- Verification: Табличные проверки A01–A11 и смысловых пар C7. Проверить смешанный язык, отрицания, количество, повторы и отказ при неподтверждённом результате.

#### Completion

- Changed: services/courses/rules/feedback.py и test_feedback_rules.py.
- Contract: render_feedback возвращает типизированные части и язык по результату, истории и доступному шагу.
- Boundaries: Оценка и редакция сохранены. Неподтверждённый итог отклоняется.
- Leading risk: Расхождение между советом и ролью. Повторно проверить реальную выдачу в C7.
- Evidence: Подтверждено запуском — .venv/bin/python -m pytest -q services/courses/tests/test_feedback_rules.py, 12 passed, код 0. A01–A11, смешанная речь, повтор и отказ.
- verify_now: yes — проверено перед зависимой работой.

### T-006: Дать разбору адрес и проверять его актуальность

- Status: done
- Owner: Коллега
- Depends on: T-004, T-005
- Covers: REQ-COURSE-024, REQ-COURSE-025, REQ-COURSE-026, REQ-VOICE-74
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/service-contracts.md`, `KnowledgeBase/architecture/companion-services.md`
- Work: В services/courses/interaction и HTTP подключить feedback-deliveries к функции T-005. Сверять операцию, попытку, действующую ревизию и область. Расширить delivery.py для новой выдачи при пустом current. Поддержать повтор и явное чтение разрешённого результата.
- Boundaries: Ленивая запись не меняет версию зачисления. Выдача и её повтор не публикуются в память как новое обещание.
- Done when: Две вкладки получают одинаковый идентификатор результата. Утратившая актуальность выдача не звучит после пересмотра или переноса.
- Verification: HTTP с PostgreSQL, одновременные запросы, ключ с другим телом, отказ доступа, A04/A11, L09 и повтор после рестарта. Сверить число verdicts и источников до и после.

#### Completion

- Changed: Обработчики feedback-deliveries, история и валидация разрешения речи в Courses.
- Contract: Проверены версия зачисления, подтверждённая ревизия, операция и доступ. Прошлая попытка без устаревшего next.
- Boundaries: operationId в истории по X-Course-Protocol course.v2. Новая выдача не изменяет зачёт.
- Leading risk: Отзыв между разрешением и выходом PCM. Сквозная проверка продолжается в T-009–011.
- Evidence: Подтверждено запуском — COURSES_FEEDBACK_TEST=1 .venv/bin/python -m pytest -q -x --tb=short services/courses/tests/test_feedback*.py services/courses/tests/{test_rules,test_live_contract,test_interaction_contract,test_http_contract}.py, изолированная БД, 25 passed, код 0, предупреждение Starlette TestClient.
- verify_now: yes — проверено перед зависимой работой.

### T-007: Разделить состояние голоса, попытки и ожидания в Web

- Status: done
- Owner: Павел
- Depends on: T-004, T-005
- Covers: REQ-COURSE-022, REQ-COURSE-023, REQ-COURSE-024, REQ-COURSE-026, REQ-VOICE-72
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/voice-runtime.md`
- Work: В main.tsx, Practice.tsx и lesson-api.ts реализовать координатор из §4, независимый переключатель autoSpeak и отдельную кнопку повтора после закрытия current. Привязать кандидата на автостарт к исходному ходу. Сразу показывать подтверждённый итог и статус после 4 с по монотонным часам.
- Boundaries: Смена звука не включает микрофон. Переподключение и повторный рендер не запускают историю. Старый сервер доступен по v1.
- Done when: Четыре комбинации переключателей, пауза и повторный вход работают. Сохранён незавершённый черновик при отключении функции в той же вкладке.
- Verification: По примерам T-002 проверить границы 3999/4000 мс, быстрый результат, неизвестный исход, потерю квитанции и конфликт вкладок. AT-01, AT-09, AT-14.

#### Completion

- Changed: Web LiveSession, переключатели, режим сверки, клиент wait, типы истории, preview.
- Contract: Согласие на озвучку в пределах вкладки, ожидание с границей 4000 мс и явное повторное чтение.
- Boundaries: Откат на v1 сохраняет черновик. Режим озвучки не включает захват.
- Leading risk: Запоздалый старт после переподключения. Проверка реального проигрывания в T-010 и T-013.
- Evidence: Подтверждено запуском — в apps/courses-web npm run check, npm run build, npm test (11), CHROME_CHANNEL=chrome npm run preview:test и practice:test, courses-contracts генерация и 2 теста, код 0.
- verify_now: yes — проверено перед зависимой работой.

### T-008: Ускорить обнаружение подтверждённого решения

- Status: done
- Owner: Коллега
- Depends on: T-003, T-004
- Covers: REQ-COURSE-023, REQ-COURSE-026, REQ-COURSE-027, REQ-VOICE-72
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/service-contracts.md`
- Work: В HTTP Courses и worker добавить wait и уведомление об изменении operations по §4. Обработать отмену ожидания, потерю сигнала и пропущенное изменение между подпиской и чтением. Измерять аренду, очередь, dispatch, finish и задержку до клиента.
- Boundaries: Не менять момент выдачи квитанции, права и повтор через reconcile. Не держать соединение БД на ожидающую вкладку.
- Done when: Клиент получает подтверждение без лишнего интервала опроса. При потере уведомления доступен прежний путь чтения.
- Verification: Проверить итог до первого чтения, изменение между чтением и подпиской, повтор после 204 и курсор чужой операции. Сравнить уведомления вкл/выкл на Reference. Проверить завершение до подписки, обрыв слушателя, отзыв, таймаут, requires_review и перезапуск без второй команды.

#### Completion

- Changed: http/operation_wait.py, интеграция HTTP, транзакционный pg_notify и метки стадий worker, test_operation_wait.py.
- Contract: Подписка перед чтением, один LISTEN, до 256 параллельных ожиданий, новый снимок прав после сигнала и таймаута.
- Boundaries: В ожидании нет занятого соединения вкладки. Недоступность слушателя возвращает 501 для прежнего чтения.
- Leading risk: Гонка пропущенного сигнала. Принудительное отключение соединения и повторная проверка исхода после таймаута покрыты.
- Evidence: Подтверждено запуском — COURSES_WAIT_TEST=1 .venv/bin/python -m pytest -q -s services/courses/tests/test_operation_wait.py, 6 passed, код 0. Диагностика Reference от начала worker до возврата тесту 50 мс с уведомлением, 1933 мс при потере. Не сквозная C3.
- verify_now: yes — проверено перед зависимой работой.

### T-009: Связать ввод, выдачу и остановку в course.v2

- Status: done
- Owner: Коллега
- Depends on: T-004, T-006
- Covers: REQ-COURSE-022, REQ-COURSE-026, REQ-VOICE-72, REQ-VOICE-73, REQ-VOICE-74
- Knowledge: `KnowledgeBase/architecture/voice-runtime.md`, `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/service-contracts.md`
- Work: В services/voice-api/src, scripts/course-voice/server.ts и interaction/voice.py реализовать live-capabilities и live-calls, поддержать параллельные версии, адресную отмену, барьер устаревших событий и раздельную последовательность ввода и вывода. Добавить локальные длительности стадий и шаги отмены из §6.
- Boundaries: Сохранить авторство, modeRev, scopeRev и generation. Не отключать проверку говорящего. Не менять обычные звонки.
- Done when: Stop действует до первого сегмента, во время синтеза и после отмены. Старый stop не останавливает новый запрос.
- Verification: Расширить course-call.test.ts и course-contract.test.ts. Проверить гонку VAD со стартом, старые билеты, повтор seq, эхо, второго говорящего, смешанную речь, потерю и перестановку подтверждений.

#### Completion

- Changed: Маршруты v2 в WebSocket и Courses, course-call, обработчик playback, версии допусков, запуск на отдельном порту.
- Contract: Отдельные последовательности ввода и вывода, терминальный requestId и границы воспроизведения.
- Boundaries: Сохранён v1, отзыв, смена говорящего и защита от эха.
- Leading risk: Поздняя квитанция проигрывания. Покрыты запоздалый stop, новый запрос и задержка ACK.
- Evidence: Подтверждено запуском — COURSES_FEEDBACK_TEST=1 pytest services/courses/tests/test_feedback*.py 17 passed, node --import tsx --test services/voice-api/tests/course-{contract,call}.test.ts 20 passed, npm run check -w @voice/api, код 0.
- verify_now: yes — проверено перед зависимой работой.

### T-010: Останавливать звук локально и измерять реальное проигрывание

- Status: done
- Owner: Павел
- Depends on: T-003, T-007
- Covers: REQ-COURSE-022, REQ-COURSE-023, REQ-COURSE-026, REQ-VOICE-72, REQ-VOICE-73, REQ-VOICE-74
- Knowledge: `KnowledgeBase/architecture/voice-runtime.md`, `KnowledgeBase/architecture/persea-courses.md`
- Work: В lesson-call.ts и координаторе Web вести смещения отсчётов и идентификаторы запросов, отключать запланированные источники при отмене. При разрешённом вводе удерживать звук при возможном вступлении. Связать события разметки WAV и полезное начало с курсором.
- Boundaries: Не включать захват при выключенном микрофоне. Нельзя засчитать отправленный PCM за услышанный.
- Done when: При шуме не повторяется начало. Подтверждённое вмешательство снимает остаток. Старое audioEnd не закрывает новую реплику.
- Verification: В Chrome предварительно проверить L05, L08, L11 и C5. Прервать до PCM, в начале, середине и перед концом, сменить голос, воспроизвести дважды. Сопоставить фактический курсор и серверное свидетельство. На этом шаге использовать управляемый v2 по T-002, живую связку подтвердить в T-013 и T-015.

#### Completion

- Changed: Координатор Web и lesson-call, контролируемый сценарий tests/live-preview.ts.
- Contract: Локальный stop и курсор проигрывания, игнор позднего завершения, повтор с новым запросом.
- Boundaries: Разрешение выхода отделено от микрофона. Ввод приостановленной фразы сохраняет самопоправку.
- Leading risk: Задержка фактического аудиовыхода. C5 требует отдельной серии.
- Evidence: Подтверждено запуском — CHROME_CHANNEL=chrome ../../node_modules/.bin/tsx tests/live-preview.ts в apps/courses-web, код 0. До PCM 0 отсчётов, на 80/315/540 мс префиксы 998/6630/12135 из 14400. Два явных повтора.
- verify_now: yes — проверено перед зависимой работой.

### T-011: Убрать разрывы защищённой речи без потери допуска

- Status: done
- Owner: Коллега
- Depends on: T-009
- Covers: REQ-COURSE-025, REQ-COURSE-026, REQ-VOICE-73, REQ-VOICE-74
- Knowledge: `KnowledgeBase/architecture/voice-runtime.md`, `KnowledgeBase/architecture/companion-services.md`, `KnowledgeBase/architecture/service-contracts.md`
- Work: Разделить в course-call.ts ожидание курсоров, авторизацию и подготовку фразы. В interaction/delivery.py и companion_client.py не держать блокировку зачисления на время внешней проверки. После неё повторно сверять доступ, версию и отмену. Сохранять действующий механизм проверки собственного показа.
- Boundaries: Не пропускать проверку каждого защищённого фрагмента до 100 мс, не расширять его ради C6. Не пересылать персональные данные в общий кэш.
- Done when: Отзыв между частями закрывает выдачу. Старая поправка не звучит после новой. Счётчик примеров остаётся 1, 1, 2.
- Verification: Проверить test_playback_after_own_receipt, потерю ACK, обрыв без показа, обрыв после показа, таймаут прав, задержку курсора и C6 на личном и игровом ответах.

#### Completion

- Changed: Раздельные очереди авторизации, курсоров и подготовки фраз. Проверка снимка через Memory вне блокировки зачисления с повторной сверкой актуальной области. AVSpeechSynthesizer для v2, тесты отмены и отказа.
- Contract: Для каждого фрагмента не более 100 мс свежая проверка. Неподтверждённый звук ограничен 200 мс. Собственный показ сверяется по источнику, сессии и составу доказательств.
- Boundaries: Проверяется исходная пара и роль. Нет кэша приватных реплик, продолжения отменённой выдачи или отключения проверки при недоступности прав.
- Leading risk: При конкурирующей нагрузке есть паузы более 250 мс, см. inputs/conformance.md. В четырёх пробах роли после обновления максимумы 43, 140, 172 и 87 мс. В личных пробах были превышения. Итоговый C6 требует парного измерения в T-015 с возвратом при превышении.
- Evidence: test_course_messages.py и test_interaction.py 16/16, test_feedback_delivery.py и test_operation_wait.py 16/16, course-warm.test.ts 2/2, npm test 678 успешных, коды 0. Проверки остановки и повторного показа в inputs/compat.md, inputs/memory.md и inputs/c7.md. После pilot03 дополнительно проверены test_only_confirmed_screen_can_flush_before_audio, 20 диагностических ответов, P1–P4, L12-revoke и rollback, код 0.
- verify_now: yes — проверено перед зависимой работой.

### T-012: Сократить задержку DeepTutor с сохранением доказательств

- Status: done
- Owner: Коллега
- Depends on: T-003, T-008
- Covers: REQ-COURSE-026, REQ-COURSE-027, REQ-VOICE-72
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/service-contracts.md`
- Work: По §7 измерить отдельные стадии в engine/deeptutor и реализовать ограниченное повторное использование runtime после prepareTask под тем же lock. Разделить разрешения шагов, закрывать процесс и шлюз по истечении срока и при смене поколения. Отдельно измерить эффект wait.
- Boundaries: Без форка, обхода WS, параллельной оценки, общего home или переноса контакта. Если прогрев недостаточен, профилировать оставшиеся стадии и продолжать до C3.
- Done when: Нативная квитанция и ревизия проверены. После аварии не повторяется уже принятый ответ. Нет бесхозных процессов и доступа к прежней истории.
- Verification: Запустить probe, test_course_matrix.py, перенос, сбой между WS и finish, второй worker, erase и осмотр изоляции журналов. Сравнить холодный, прогретый и выключенный пути. Предварительно вычислить C3 отдельно по режимам.

#### Completion

- Changed: engine/deeptutor, routes, запуск пилота, диагностика и проверки восстановления. Прогрев под арендой, отдельный допуск на шаг, наблюдение за владельцем, сверка нативного результата до окончания комментария.
- Contract: Состояние и однократная публикация в Courses. Для раннего завершения нужны WS, подтверждённая запись той же попытки и ревизия пути.
- Boundaries: Изолированный home, закрытие шлюза по завершении аренды, без изменений upstream. Отдельные выключатели прогрева и ранней проверки.
- Leading risk: Длинный хвост внешней модели. Предварительные p50/p95 по режимам в inputs/conformance.md. Окончательное C3 проверяет T-015 с возвратом сюда при отклонении.
- Evidence: probe, pytest test_course_matrix.py 10+10, test_tutor_lease.py 12, test_native_restart.py 1, test_deeptutor.py 4 и ранний путь 1, перенос 14, test_operation_wait.py 6. Коды 0. Диагностика исходной версии в inputs/baseline.md. Дополнение pilot02 — устранено ложное отклонение на переходе между уроками, test_tutor_lease.py 15 из 15 и live-measure.ts A02 → A07 в Chrome 2 из 2, код 0.
- verify_now: yes — проверено перед зависимой работой.

### T-013: Связать карточку, роли, ожидание и реальный голос

- Status: done
- Owner: Павел
- Depends on: T-006, T-008, T-009, T-010
- Covers: REQ-COURSE-022, REQ-COURSE-023, REQ-COURSE-024, REQ-COURSE-025, REQ-COURSE-026, REQ-VOICE-72, REQ-VOICE-73
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/companion-services.md`, `KnowledgeBase/architecture/voice-runtime.md`
- Work: Подключить реальные wait, feedback-deliveries и v2. В messages.py и Web реализовать краткую реплику по §5, выбор области и языка, параллельное получение стиля с записью, актуальный контекст после квитанции и остановку при смене сцены. Расширить practice-live.ts.
- Boundaries: Не ждать фоновой консолидации, не запускать генерацию на каждый оценённый результат и не проигрывать неподтверждённые части.
- Done when: Два урока доступны без ручного запроса каждой реплики при включённом голосе. По выключению доступны текст и кнопка повтора. Ученик сам выполняет next.
- Verification: На реальном браузерном входе пройти L01–L12, S1–S8, четыре комбинации настроек, отказ autoplay и смысловые пары C7. Проверить два и четыре результата, отсутствие речи поверх самопоправки.

#### Completion

- Changed: Practice.tsx, lesson-call.ts, обработка заданий, личных сообщений, ролей и настроек. Маршрут задания, текущая версия операции, автоматическая озвучка, текстовый резерв, остановка и повтор.
- Contract: Четыре независимые комбинации сдачи и озвучки. Подтверждение результата приходит от Courses, ручной next. Короткая инструкция роли, безопасный отказ при риске раскрытия, отдельная проверка текущего пакета.
- Boundaries: Два урока с двумя и четырьмя результатами. Подбор ответа по редакции, роль не получает личную договорённость. Нет обязательного ожидания Hindsight.
- Leading risk: Короткая команда после другой реплики может не пройти сравнение говорящего. Сохранены порог и кнопки. Ограничения ASR описаны в inputs/c7.md.
- Evidence: Chrome live-c7.ts, practice-live.ts live и dispute, live-pauses.ts, live-recovery.ts, live-compat.ts, итоговые проверки завершились с кодом 0. L01–L12, S1–S8 и четыре пары по inputs/c7.md, inputs/compat.md, inputs/memory.md. test_live_message_policy.py 5/5, npm run check код 0.
- verify_now: yes — проверено перед зависимой работой.

### T-014: Подтвердить изоляцию, перенос, совместимый выпуск и откат

- Status: done
- Owner: Коллега
- Depends on: T-011, T-012, T-013
- Covers: REQ-COURSE-022, REQ-COURSE-026, REQ-COURSE-027, REQ-VOICE-72, REQ-VOICE-73, REQ-VOICE-74
- Knowledge: `KnowledgeBase/architecture/service-contracts.md`, `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/voice-runtime.md`, `KnowledgeBase/architecture/companion-services.md`
- Work: На общей сборке воспроизвести P1–P4, смену области и поколения, старый клиент с новым сервером и новый клиент со старым. В scripts/course-pilot описать флаги, отключение v2, остановку runtime и восстановление обработчиков. Передать Павлу сводку по областям и отказам.
- Boundaries: Выделенные БД и синтетические пользователи. Без отката схемы поверх записанных данных. Нельзя снимать старый адаптер до завершения переноса.
- Done when: При смене DeepTutor → Reference → DeepTutor старое поколение не выдаёт звук. Потеря ACK и отключение функции сохраняют попытку и источники.
- Verification: AT-06–08, AT-13–14, test_interaction_transfer.py и test_faults.py. Повторить обратный выпуск пяти окон, отзыв до и во время речи, два бюджета, перезапуск, обычный звонок и прежнюю текстовую сдачу.

#### Completion

- Changed: Кросс-версионный тест Chrome, проверка отката в открытой вкладке, повторный запуск календарного сценария. В scripts/course-pilot/README.md описан порядок выключения, сохранения состояния и запуска обработчиков.
- Contract: В новом и прежнем Web сохраняется текстовая сдача. Откат на текущей схеме, поколение ограничивает старую выдачу. Один ACK не размножает пример.
- Boundaries: Отдельные базы для версий. Только синтетические ученики. Отказы отдельных браузерных API моделировались явно, отзыв во второй вкладке выполнялся на рабочем сервере.
- Leading risk: 13 повторов чтения неподдерживаемых возможностей на старом сервере. Закрытие выдачи не возвращает уже услышанное. Реальный переход даты проверен на HTTP после STT.
- Evidence: live-compat.ts и live-recovery.ts, обратные пять окон, два бюджета, перезапуск, test_interaction_transfer.py и test_transfer.py 14/14, test_editions.py и test_faults.py 7/7, npm test, overnight.py 4/4 с кодами 0. Подробности inputs/compat.md, memory.md, conformance.md. После изменения инструкции роли повторно выполнены live-c7.ts P hotel, код 0.
- verify_now: yes — проверено перед зависимой работой.

### T-015: Доказать скорость и уместность на обеих реализациях

- Status: done
- Owner: Павел
- Depends on: T-014
- Covers: REQ-COURSE-022, REQ-COURSE-023, REQ-COURSE-024, REQ-COURSE-025, REQ-COURSE-026, REQ-COURSE-027, REQ-VOICE-72, REQ-VOICE-73, REQ-VOICE-74
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/voice-runtime.md`, `KnowledgeBase/architecture/companion-services.md`, `KnowledgeBase/architecture/service-contracts.md`
- Work: В inputs/conformance.md свести AT-01–14 на общей версии. Воспроизвести SRC-3–4 в обоих режимах, парные серии C1–C6 и четыре пары C7. Указать версии, число исходов, потери, стоимость и контрольные суммы. Коллега сверяет измерения сервера и отзыв.
- Boundaries: Не смешивать нагрузку и режимы. Не считать исторические времена базой C3. Пять слушателей не блокируют завершение.
- Done when: Все AT, пороги C1–C6 по каждой группе и сценарная часть C7 пройдены, отсутствуют условия остановки. Неуспех возвращается владельцу соответствующей задачи.
- Verification: Пересчитать квантили и долю разрывов независимо из обезличенных рядов. У каждой группы минимум 30 измеримых ходов на применимую версию. Проверить полное время до содержания, переход даты и все исключённые исходы.

#### Completion

- Changed: Сведены матрица AT-01–14, pilot10 и дополнительная личная группа pilot10p, четыре пары C7.
- Contract: Два движка, оба способа сдачи и пороги измеряются отдельно, C3 DeepTutor по 36 парам каждого режима.
- Boundaries: 936 ходов, 20 разогревов, синтетическая речь, дополняющий блок зарегистрирован отдельно. Субъективная оценка вне приёмки.
- Leading risk: Первичная личная группа контроля дала 22 результата. Ещё 32 в повторе, все исходы включены. Неизвестное звучание контроля показано границами.
- Evidence: inputs/conformance.md и inputs/c7.md, verify-personal.mjs и независимый live_metrics.report, код 0. Повторить при изменении пути ответа.
- verify_now: yes — проверено перед зависимой работой.

### T-016: Передать воспроизводимый пилот и обновить знания

- Status: done
- Owner: Павел
- Depends on: T-015
- Covers: REQ-COURSE-022, REQ-COURSE-023, REQ-COURSE-024, REQ-COURSE-025, REQ-COURSE-026, REQ-COURSE-027, REQ-VOICE-72, REQ-VOICE-73, REQ-VOICE-74
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/voice-runtime.md`, `KnowledgeBase/architecture/companion-services.md`, `KnowledgeBase/architecture/service-contracts.md`
- Work: Обновить статьи из Knowledge update, индекс, scripts/course-pilot/README.md и инструкции веба и речи. Коллега проверяет руководство по миграциям, допускам, замерам и остановке процессов.
- Boundaries: Разделить принятый контракт, реально доступные режимы и ограничения. Не включать секреты, тексты разговоров и аудио.
- Done when: По инструкции можно воспроизвести пилот на выделенной базе, вернуться в текстовый режим и прочитать отчёт.
- Verification: Проверить запуск и возврат с сохранённым зачислением, ссылки, версии и команды на той же ревизии. Повторить измерения при изменении поведения.

#### Completion

- Changed: Обновлены KnowledgeBase/index.md, статьи Courses, Voice, Companion, service-contracts, инструкции пилота и отдельный протокол повторения.
- Contract: Проверены запуск 18650 с голосом и без, выключение Live Dialogue на текущей схеме, обратный переход.
- Boundaries: Проверка через HTTP с собственным синтетическим учеником на том же зачислении DeepTutor. Личный код пилота сохранён.
- Leading risk: Переключение не должно создавать вторую попытку или терять зачисление. Старые схемы БД не восстанавливаются.
- Evidence: inputs/compat.md, три запуска и три проверки с кодом 0, progress 0 → 1 → 1 → 2. Повторить при правках запуска или миграций.
- verify_now: yes — проверено перед зависимой работой.

### T-FINAL: Итоговое техническое ревью

- Status: done
- Owner: Павел, коллега проверяет серверную часть и воспроизводимость измерений
- Depends on: T-001, T-002, T-003, T-004, T-005, T-006, T-007, T-008, T-009, T-010, T-011, T-012, T-013, T-014, T-015, T-016
- Covers: все USR и REQ изменения, AT-01–14, SRC-1–7, общие контракты и весь diff
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/voice-runtime.md`, `KnowledgeBase/architecture/companion-services.md`, `KnowledgeBase/architecture/service-contracts.md`
- Boundaries: сохранить v1, независимость движка, область доступа, право ученика на уточнение и прежние правила зачёта. Проверить отсутствие секретов, аудио и частных данных в отчёте.
- Done when: нет открытых существенных замечаний. Обязательные группы и пары доказаны на итоговой ревизии. Статьи и инструкция соответствуют поставке. Необязательный эксперимент с пятью слушателями не является условием ready.
- Verification: сопоставить отчёт T-015 с кодом, состоянием владельцев и изменениями после прогона. Проверить риск смещения временных границ, отмену и отзыв в каждой фазе. Повторить только потерявшие актуальность проверки.

#### Completion

- Changed: Code Review полного изменения относительно source.tar от 22.12 на базе 2646384, включая локальные правки. Сверены USR-1–4, REQ-COURSE-022–027, REQ-VOICE-72–74 и AT-01–14. Существенных открытых замечаний нет.
- Contract: HTTP-ожидание сверяет субъект и допуск после пробуждения. Событие mastery_grade пробуждает адаптер, запись попытки и соответствие ответу проверяются по нативному состоянию. Повторное использование ограничено поколением, зачислением, областью и попыткой. Контрольный движок и v1 сохранены.
- Boundaries: Пользовательский код и данные вне отчёта. Воспроизведение подтверждается курсором, отмена ограничена requestId, защита проверяется перед пакетом, доступ к профилю проверяется повторно. Сверены миграции 0007 и 0113, роли владельцев и изоляция двух занятий.
- Leading risk: Перегрузка влияет на C6, короткие команды иногда отклоняет проверка голоса, остановка между вкладками зависит от доступности канала. Для другого устройства сохраняется серверный контроль. Неполный учёт расходов старой версии описан в отчёте.
- Evidence: inputs/conformance.md, inputs/c7.md, inputs/memory.md, inputs/compat.md. По окончании проверок совпали build и inputs pilot10. После измерений добавлены только проверка и документация, без правок поведения. Первая серия личного контроля недостаточна, повтор и суммарные показатели показаны раздельно.
- Knowledge result: `KnowledgeBase/architecture/persea-courses.md` — состояния занятия, разбор и перенос, `KnowledgeBase/architecture/voice-runtime.md` — course.v2, отмена и воспроизведение, `KnowledgeBase/architecture/companion-services.md` — проверка оснований при выдаче, `KnowledgeBase/architecture/service-contracts.md` — версии и безопасный откат. Обновлены в T-016 вместе с индексом, запуск и откат проверены.
- Verdict: ready

### T-ARCHIVE: Перенести требования и завершить изменение

- Status: done
- Owner: Павел
- Depends on: T-FINAL
- Archive path: KnowledgeBase/SDD/changes/archive/2026-12-24-persea-courses-live-dialogue

## Проверки

Общие результаты записывать один раз с областью, версией, командой, исходом, кодом завершения и условием повтора. При архивации сверить занятость идентификаторов, перенести шесть требований Courses и три Voice, пересчитать ссылки на будущий путь и завершить план штатным check_sdd.py --finish.
