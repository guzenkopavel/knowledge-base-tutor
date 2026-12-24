# Persea Courses Memory & Voice — план для двух разработчиков

Status: complete
Spec: spec.md
Design: design.md
Execution profile: guided
Execution scope: change
Evidence profile: strict
Knowledge update: `KnowledgeBase/architecture/persea-courses.md` — занятия и перенос, `KnowledgeBase/architecture/voice-runtime.md` — учебный звонок и доказательство воспроизведения, `KnowledgeBase/architecture/companion-services.md` — поправки, обязательства и актуализация профиля. `KnowledgeBase/architecture/service-contracts.md` — порядок совместимого обновления. Обновить в T-014.

[Спецификация](spec.md) · [Решение](design.md) · [Прогоны](inputs/scenarios.md) · [Редакция A1](inputs/a1-v1.json)

Исполнение в отдельном дереве codex/persea-courses-memory-voice. В этом дереве приостановлена только копия voice-personal-memory. Оригиналы не затронуты.

## Evidence strategy

- Primary verifier: единый отчёт inputs/conformance.md по AT-01–14 на итоговой ревизии. Павел отвечает за сбор в T-012 и T-014, коллега за доказательства переноса в T-013. Успех требует всех ожидаемых исходов и отсутствия нарушений §7 design.md. Указывать версию кода, миграций, модели и провайдеров, режим, движок, сценарий, процедуру, ожидание, факт, exit code при наличии и границы наблюдения.
- Early verification: до общего прогона проверить гонку приёма и смены режима в T-003, реальную границу речи в T-005, утрату источника при повторе в T-008 и свежесть без индекса в T-009. При нарушении изоляции остановить затронутый путь до исправления.
- Escalation: после изменения полномочий или идентичности повторить все маршруты той же области. При смене STT, TTS, модели, версии схемы, извлечения или адаптера повторить связанные AT на итоговой сборке. Повторно использовать неизменившиеся доказательства с обоснованием. Недоступный поставщик означает непроведённую проверку.

## Ответственность и передача

| Этап | Павел · продукт и обучение | Коллега · платформа | Что передаём |
|---|---|---|---|
| База | Проверяет маршрут Core, ведёт T-002 | Ведёт T-001, проверяет схемы | Одна ревизия и согласованные примеры |
| Параллельный старт | T-004 на примерах, T-006 после хранилища | T-003, T-005 | Квитанция, привязка звонка, снимок режима |
| Интеграция | T-007 и T-010 | T-008, T-009, T-011 | Доставка с редакцией, разрешённый пакет и версия профиля |
| Сдача | T-012, T-014, T-FINAL и T-ARCHIVE | T-013, сбои стенда и проверка отчёта | Единая матрица и рабочие инструкции |

Порядок определяет Depends on. Примеры позволяют вести Web и инфраструктуру отдельно. Владелец T-002 сводит изменения общих контрактов, оба проверяют потребителей. Изменения рабочей копии не переносить поверх несохранённой работы второго исполнителя.

## Сверка плана

Готов — сверены USR-1–4, 14 требований и AT-01–14, исходная редакция, оба режима и защита от позднего ввода. Учтены несовпадающие базы в T-001, зависимости поставщиков, совместимость и перенос. Проверка реализации предстоит.

## Задачи

### T-001: Собрать единую основу Core и Memory

- Status: done
- Owner: Коллега
- Depends on: none
- Covers: REQ-COURSE-021, REQ-COURSE-020, REQ-MEM-20, REQ-MEM-21
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/service-contracts.md`
- Work: Создать отдельное интеграционное дерево. Сверить локальные изменения persea-core и f8c0, перенести согласованные версии Core и Memory 0111 с одной копией change. Вести сопоставление ревизий и путей. Совместно с владельцем Memory развести два REQ-MEM-12 по §1.
- Boundaries: Исходные деревья без правок. Изолированный пилот PostgreSQL на 18649.
- Done when: Есть единая база с каноническим Courses, окном 0111 и отзывом по client ID, без конфликтов требований и второго активного плана в дереве исполнения.
- Verification: Сопоставить миграции на чистой базе и существующем пилоте, проверить прежний отзыв и прежний текстовый маршрут до изменения поведения.

#### Completion

- Changed: От 2646384 перенесены локальные Core из persea-core и Memory 0111 из f8c0, единственная рабочая копия изменения в codex/persea-courses-memory-voice. Открытый отзыв MEM-12 → MEM-22, ссылки обновлены.
- Contract: Канонический MEM-12 сохранён, отзыв клиента и действия окна доступны.
- Boundaries: Исходные деревья без правок. Изолированный пилот PostgreSQL на 18649.
- Leading risk: Пересечение нетрекинговых изменений и отличие баз до миграции.
- Evidence: подтверждено запуском — на объединённой основе sh services/courses/bootstrap.sh, pilot --publish, pytest -q services/courses/tests (18 passed, 27 skipped), COURSES_CASES=1 COURSES_TEST_ENGINE=reference pytest -q services/courses/tests/test_cases.py (1 passed), python -m services.courses.engine.deeptutor.probe (2 replay OK, memory clean, deepseek/deepseek-v4.1-flash-1214), run_memory_session_integration.sh с test_memory_revocations_integration и test_window_learning (10 OK), npm run build и npm test -w @voice/api (605 passed, 15 skipped), Web preview:test в Chrome. Все exit 0. До сборки один сбой Voice 404, после сборки устранён.
- verify_now: no — базовые сигналы получены, повтор на итоговой версии.

### T-002: Опубликовать контракты занятия и общие примеры

- Status: done
- Owner: Павел
- Depends on: T-001
- Covers: REQ-COURSE-015, REQ-COURSE-016, REQ-COURSE-017, REQ-COURSE-018, REQ-COURSE-019, REQ-COURSE-020, REQ-COURSE-021, REQ-VOICE-69, REQ-VOICE-70, REQ-VOICE-71, REQ-MEM-18, REQ-MEM-19, REQ-MEM-20, REQ-MEM-21
- Knowledge: `KnowledgeBase/architecture/service-contracts.md`, `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/voice-runtime.md`, `KnowledgeBase/architecture/companion-services.md`
- Work: По §2–3 обновить OpenAPI Courses, схемы course.v1 и расширение Memory вместе с коллегой. Подготовить парные примеры start/final, смены режима, отмены, показа, проигрывания, смены прав, квитанции и устаревшей версии.
- Boundaries: Прежние DTO сохранены. Memory расширяется через отдельный course-context.
- Done when: Обе стороны могут независимо воспроизвести S1, S3, S6 и одну запись P3 по одинаковым сообщениям и кодам отказа.
- Verification: Проверить реальные сериализаторы Python и TypeScript на общих положительных и отрицательных примерах, включая старого потребителя.

#### Completion

- Changed: OpenAPI Courses 1.1, типы и примеры lesson, схема course.v1, клиентские проверки Web и согласованный Companion.
- Contract: Все новые операции из §3. scopeRev на запросах смены контакта, звонка и сообщения исключает использование старой вкладкой новой области.
- Boundaries: Прежние DTO сохранены. Memory расширяется через отдельный course-context.
- Leading risk: Строгие схемы отклоняют подмену области и авторства.
- Evidence: подтверждено запуском — npm run generate, check, test в @persea/courses-contracts (2), pytest test_http_contract.py и test_interaction_contract.py (3), Web npm run check и npm test (5), node --import tsx --test services/voice-api/tests/course-contract.test.ts, exit 0. Реальная проверка Memory в T-008–011.
- verify_now: no — следующий сигнал на границе реальных поставщиков.

### T-003: Сохранить занятие, версию режима и одну квитанцию

- Status: done
- Owner: Коллега
- Depends on: T-002
- Covers: REQ-COURSE-015, REQ-COURSE-016, REQ-COURSE-019, REQ-COURSE-021, REQ-VOICE-71
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/service-contracts.md`
- Work: Расширить services/courses/migrations и storage/commands.py по §2, §4. Реализовать транзакцию привязки turn к op, проверку generation и mode_rev, восстановление by-key и очистку временного состояния.
- Boundaries: Проверены новая выдача и устаревший ввод. Долговременное хранение черновиков исключено.
- Done when: Смена режима и приём сериализуются в обоих порядках. После рестарта есть одна операция и прежний исход.
- Verification: В PostgreSQL конкурентно подать две версии и оборвать соединение до и после commit. Проверить S6–S7, AT-02, AT-12.

#### Completion

- Changed: Миграция 0003, interaction, readLessonTurn, версия режима, одноразовый билет и привязка попытки к операции в транзакции Core.
- Contract: Смена режима не меняет версию зачисления. Восстановление по turn и by-key с проверкой владельца.
- Boundaries: Проверены новая выдача и устаревший ввод. Долговременное хранение черновиков исключено.
- Leading risk: Поздний STT, две одновременные отправки и смена области.
- Evidence: подтверждено запуском — pilot --publish на существующей базе и COURSES_MV_TEST=1 pytest services/courses/tests/test_interaction.py (2 passed, 28.68s, exit 0), PostgreSQL, Reference worker, HTTP и ingress. Реальная речь и аварийный перезапуск дополнительно в T-012.
- verify_now: no — повторить при изменении транзакции.

### T-004: Сделать карточку и переключение режимов в Web

- Status: done
- Owner: Павел
- Depends on: T-002
- Covers: REQ-COURSE-015, REQ-COURSE-016, REQ-COURSE-017, REQ-COURSE-019, REQ-VOICE-69, REQ-VOICE-70
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/voice-runtime.md`
- Work: В apps/courses-web/src/flow.ts и main.tsx подключить экран занятия к примерам T-002. Отобразить выбор режима, цель, роль, память, микрофон, редактирование и четыре состояния квитанции. Добавить ack полной карточки и отдельный показ сообщения.
- Boundaries: Текстовый клиент остаётся доступен. Локальный микрофон проверен без записи.
- Done when: Пользователь отменяет или правит ввод, переключается в середине фразы, видит принятый текст и может оспорить его.
- Verification: В браузере пройти S1–S8 на событиях примеров с проверкой числа запросов. Реальный звук подтверждается отдельно в T-012.

#### Completion

- Changed: Клиент Lesson API, экран занятия, переключатели, подтверждение показа, AudioWorklet и восстановление по turnId в apps/courses-web.
- Contract: S1–8 на Web-событиях проверены в Chrome, в том числе поздняя гипотеза и обрыв.
- Boundaries: Текстовый клиент остаётся доступен. Локальный микрофон проверен без записи.
- Leading risk: Потеря accepted на разрыве WS, повтор экрана.
- Evidence: подтверждено запуском — в apps/courses-web npm run check, npm test, CHROME_CHANNEL=chrome npm run preview:test и practice:test exit 0, desktop 1200 и mobile 360. Физическая дорожка 48 кГц live, unmuted. На реальном STT обнаружена пунктуация перед please, повторная проверка в T-006.
- verify_now: no — сквозная проверка в T-012.

### T-005: Подключить защищённый учебный звонок

- Status: done
- Owner: Коллега
- Depends on: T-002, T-003
- Covers: REQ-COURSE-015, REQ-COURSE-016, REQ-COURSE-017, REQ-VOICE-69, REQ-VOICE-70, REQ-VOICE-71, REQ-MEM-21
- Knowledge: `KnowledgeBase/architecture/voice-runtime.md`, `KnowledgeBase/architecture/service-contracts.md`
- Work: В product-access.ts и маршруте звонка проверить аренду и привязку к Courses. Вынести course.v1 до bindProductTurn и обычной записи call-memory. Реализовать события ввода, остановку TTS, передачу позиции и закрытие аренды.
- Boundaries: Анонимное сравнение смены говорящего в пределах звонка. Первый говорящий определяется допуском к микрофону, абсолютного подтверждения личности нет.
- Done when: Уверенная речь RU/EN и смешанный ввод проходят. Сегмент, пауза, эхо, чужая речь и просроченный звонок не создают сдачу.
- Verification: Рано проверить живой микрофон и воспроизведение с перебиванием, S2–S5 и закрытием сессии. Сравнить с обычным звонком по AT-13.

#### Completion

- Changed: packages/voice-protocol/course-v1, services/voice-api/src/course-* и scripts/course-voice, контролируемый допуск и voice ingress в Courses.
- Contract: Распознавание, синтез, отдельное открытие сессии, остановка и события подтверждения. Проверено разделение course и обычного звонка.
- Boundaries: Анонимное сравнение смены говорящего в пределах звонка. Первый говорящий определяется допуском к микрофону, абсолютного подтверждения личности нет.
- Leading risk: Метки окончания мысли и ложное принятие фона.
- Evidence: подтверждено запуском — COURSE_TTS_TEST=1 PYTHONPATH=. .venv/bin/python scripts/course-voice/live.py с Whisper MLX Base, Pipecat и macOS say (1 start, 1 interrupt). npm run check -w @voice/api и node --import tsx --test services/voice-api/tests/{course*,voice-session,diarized-session}.test.ts 9/9, speaker-probe.py для смены/смеси, exit 0. RU и mixed проверены, возможны неточные окончания.
- verify_now: no — итоговая проверка браузера и шумов в T-012.

### T-006: Провести все способы ответа через правила Core

- Status: done
- Owner: Павел
- Depends on: T-003, T-004
- Covers: REQ-COURSE-015, REQ-COURSE-016, REQ-COURSE-017, REQ-COURSE-018, REQ-COURSE-019, REQ-COURSE-021, REQ-VOICE-69
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/voice-runtime.md`
- Work: В http/app.py и lesson расширить маршрутизацию намерений, submit, ack, review и hint по §4–5. Добавить отдельные личную беседу и возврат в роль. Привязать ручной и автоматический путь к одной операции.
- Boundaries: Нет подстановки эталона. Пропуск только подтверждённым действием.
- Done when: Tea оценивается, число при сомнении уточняется, пропуск только явный. При оспаривании доступна сверка без переписывания истории.
- Verification: Прогнать A01–A11 через оба режима на Reference, сравнить criteria и credit, проверить S8 и отсутствие перехода до ack.

#### Completion

- Changed: Обработка намерений request.v1 и общих команд в interaction.voice, явный resolve, привязка к lesson.submit, ack и review. Пунктуация STT перед please нормализуется только при разборе.
- Contract: Оба режима проходят прежние критерии A01–11. Сомнения, вопрос, остановка и оспаривание не дают автосдачи.
- Boundaries: Нет подстановки эталона. Пропуск только подтверждённым действием.
- Leading risk: Несогласованная версия правил у worker и HTTP. После изменения правил перезапустить оба процесса.
- Evidence: подтверждено запуском — COURSES_MATRIX=1 COURSES_ENGINE=reference pytest services/courses/tests/test_course_matrix.py, 10 маршрутов, 80.51 с, exit 0. COURSES_MV_TEST=1 pytest test_interaction.py, 3 passed. Два живых Chrome-маршрута A02 → A07, auto и review, exit 0 после перезапуска worker.
- verify_now: no — проверка второго адаптера идёт отдельно.

### T-007: Доказать доставку и учесть помощь до выдачи

- Status: done
- Owner: Павел
- Depends on: T-005, T-006
- Covers: REQ-COURSE-018, REQ-COURSE-019, REQ-COURSE-020, REQ-VOICE-70, REQ-MEM-19
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/voice-runtime.md`, `KnowledgeBase/architecture/companion-services.md`
- Work: Связать Web, playback-window.ts и delivery_parts. Перед каждым каналом применить фильтр материала и предварительную фиксацию помощи. Реализовать доказательство непрерывного префикса и сообщений вне попытки по §5.
- Boundaries: Подтверждение воспроизведения исходит из браузерного аудиовыхода. Неполное предложение не считается целым.
- Done when: После частичного звука сохраняется только подтверждённый фрагмент. Возможное раскрытие уже исключает самостоятельность.
- Verification: AT-04 и AT-06 с потерей ack, дырой в середине, поздним сегментом, повтором и полным показом. Сопоставить A04 и A11.

#### Completion

- Changed: Миграции 0004–0005, delivery.py, полный показ, ограничение воспроизведения в Voice и Web, защита assistance перед TTS.
- Contract: Прерванный пример не снимает помощь. Повтор и разрыв не расширяют подтверждённый префикс.
- Boundaries: Подтверждение воспроизведения исходит из браузерного аудиовыхода. Неполное предложение не считается целым.
- Leading risk: Нельзя склеивать разные проигрывания в одно действие.
- Evidence: подтверждено запуском — PRACTICE_MODE=interrupt npm run practice:live, Chrome, остановлено на 6375/42346 сэмплах, пауза, обновление и сдача, assistance=example, met без credit, exit 0. COURSE_HINT_TEST=1 COURSE_SPEAKER_TEST=1 COURSE_TTS_TEST=1 scripts/course-voice/live.py exit 0. Сравнение A04/A11 в reference matrix прошло.
- verify_now: no — повторить при смене алгоритма доставки.

### T-008: Разделить контакты и надёжно передавать события

- Status: done
- Owner: Коллега
- Depends on: T-003, T-005
- Covers: REQ-COURSE-020, REQ-COURSE-021, REQ-VOICE-71, REQ-MEM-19, REQ-MEM-20, REQ-MEM-21
- Knowledge: `KnowledgeBase/architecture/companion-services.md`, `KnowledgeBase/architecture/service-contracts.md`, `KnowledgeBase/architecture/voice-runtime.md`
- Work: Реализовать серверную связь K, пары, ветки и экземпляра сцены. Добавить memory_dispatch, клиент Memory v1 и отзыв по клиентским ID по §6. Проверять допуск на каждом повторе и при смене контакта.
- Boundaries: Не передаются аудио и оценки в профиль. У Voice нет дублирующего отправителя.
- Done when: Потеря ответа не удваивает источник. Отозванный запрос не возвращается. Недоступная Memory не отменяет учебный результат.
- Verification: AT-10–12 с повтором после рестарта, недоступной сценой, другим субъектом и отключённым интервалом. Проверить один источник в журнале.

#### Completion

- Changed: Добавлены шифрованный временный журнал, отправитель, client ID, раздельные контакты, версии разрешений и отзыв при неизвестном исходе. Сохранённые сцены выбираются по ID в пределах пары.
- Contract: Состояние отправки отделено от оценки. Устойчивый ID на редакцию источника. Отключённая запись не формирует отложенную очередь.
- Boundaries: Не передаются аудио и оценки в профиль. У Voice нет дублирующего отправителя.
- Leading risk: Потеря ответа после записи. Делать сверку исхода в той же области.
- Evidence: подтверждено запуском — COURSES_DISPATCH_TEST=1 COURSES_MESSAGES_LIVE=1 pytest services/courses/tests/test_dispatch.py на выделенной базе 18669, повтор точного тела, отзыв реально принятого события без полученной квитанции, 2 passed за 49.71 с, exit 0. test_course_messages.py с живыми сервисами exit 0, 111.32 с при COURSES_CONTEXT_TIMEOUT=15.
- verify_now: no — повтор при изменении обработки событий.

### T-009: Восстановить поправки и обещания без ожидания окна

- Status: done
- Owner: Коллега
- Depends on: T-008
- Covers: REQ-MEM-18, REQ-MEM-19, REQ-MEM-20, REQ-MEM-21
- Knowledge: `KnowledgeBase/architecture/companion-services.md`, `KnowledgeBase/architecture/service-contracts.md`
- Work: В services/memory расширить приём событий, fresh_corrections и context. Добавить проекцию пары, связь просьбы, версии обещания и отдельных исполнений. Подключить поиск с первого хода, ограничение бюджета и барьер несверенной записи.
- Boundaries: В пакет входят разрешённые живые источники. Роли и другие пары изолированы.
- Done when: Новая сессия с пустой историей видит альт и обещание v2 при остановленном воркере. Повтор первого примера сохраняет 1/2.
- Verification: P1–P4 и AT-07–08 при 1024 и 4096 токенах до индекса, с таймаутом поиска и после перезапуска. Сверить ссылки источников и вызов поиска на первом ходе.

#### Completion

- Changed: Memory course_context.py, проверка полномочий и проекция событий с действиями пары, /course-context и клиент.
- Contract: Проверены оба бюджета, первое чтение с пустой историей, запрос поиска и история обещаний 1/2 и 2/2.
- Boundaries: В пакет входят разрешённые живые источники. Роли и другие пары изолированы.
- Leading risk: Таймаут живого профиля на перегруженном хосте.
- Evidence: подтверждено запуском — scripts/course-memory/scenarios.py, verify.py и 13/13 тестов Memory с test_course_context, exit 0. Живой mve532b34b3f34469 до и после 5 окон, альт и русский, восстановление после рестарта. Зафиксированы увеличенные таймауты стенда и неполное покрытие при таймауте индекса.
- verify_now: no — сбои и предъявление результатов повторяются в T-012.

### T-010: Собрать разрешённый контекст преподавателя

- Status: done
- Owner: Павел
- Depends on: T-007, T-008
- Covers: REQ-COURSE-017, REQ-COURSE-018, REQ-COURSE-020, REQ-VOICE-70, REQ-VOICE-71, REQ-MEM-18, REQ-MEM-19, REQ-MEM-20, REQ-MEM-21
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/companion-services.md`, `KnowledgeBase/architecture/voice-runtime.md`
- Work: Реализовать в модуле занятия чтение стиля Agent Profile и context по примерам T-002. Разделить личный ответ, роль и учебный пакет. Перед выдачей проверять актуальность пакета и политику помощи.
- Boundaries: Учебные адаптеры получают только учебный ввод. При отсутствии контакта персональные основания не выдаются.
- Done when: Язык и число примеров меняются без изменения рубрики. Смена голоса сохраняет пару, смена преподавателя скрывает прежние обещания.
- Verification: По AT-06, AT-08 и AT-10 сверить разрешённые поля на каждой границе и отказ устаревшего пакета. С реальной проекцией повторить в T-012.

#### Completion

- Changed: Разделены ответ преподавателя, игровая область и учебная команда. Подключены стиль, история пары, факт доставки и контроль фрагментов решения.
- Contract: REQ-COURSE-017–020, REQ-MEM-18–21 и REQ-VOICE-70–71. Источник и редакция перепроверяются для повтора и озвучивания.
- Boundaries: Учебные адаптеры получают только учебный ввод. При отсутствии контакта персональные основания не выдаются.
- Leading risk: Устаревшая выдача и раскрытие ответа через подсказку. Сняты проверкой версии и правилом текущего занятия.
- Evidence: подтверждено запуском — COURSES_MV_TEST=1 pytest services/courses/tests/test_interaction.py, 9 passed, exit 0. Живые test_natural_correction и test_teaching_agreement пройдены по отдельности, включая 1, 1, 2 и две версии обещания. Повтор вместе в T-012.
- verify_now: no — общая матрица в T-012.

### T-011: Завершать окна и пересматривать профиль безопасно

- Status: done
- Owner: Коллега
- Depends on: T-009
- Covers: REQ-MEM-18, REQ-MEM-19, REQ-MEM-20, REQ-MEM-21
- Knowledge: `KnowledgeBase/architecture/companion-services.md`, `KnowledgeBase/architecture/service-contracts.md`
- Work: В engine_window_worker.py и window_supersession.py расширить обработку 0111 по §6. Проверить основания действий, разрешения, версию User Profile, owner_key и обработку конфликтов. Пересобирать производные данные после отзыва.
- Boundaries: Модель не может изменить закрытое окно при повторе. Отсутствие версии блокирует запись. Актуальность журнала проверяется отдельно от извлечения.
- Done when: Проекции сходятся при обратном порядке и повторе окон. Отзыв до публикации закрывает чтение, повтор не восстанавливает старый факт.
- Verification: AT-09 и AT-11 с живыми Hindsight и User Profile на пяти окнах P1–P4 без ожидания. Потерять ответ владельца, перезапустить обработчик, проверить итог и количество мутаций.

#### Completion

- Changed: Окна 0111, проверка актуальности оснований и версии владельца, 0112 для решений о споре и замене. Добавлены проверки потери ответа и отзыва.
- Contract: REQ-MEM-18–21. Публикация разрешена только владельцем с проверяемыми основаниями и причинной версией.
- Boundaries: Модель не может изменить закрытое окно при повторе. Отсутствие версии блокирует запись. Актуальность журнала проверяется отдельно от извлечения.
- Leading risk: При утрате ACK повтор менял исход спора. Квитанция 0112 сохраняет рассмотрение, повторная доставка использует owner_key.
- Evidence: подтверждено запуском — scripts/course-memory/{scenarios,verify,restart,profile_controls,faults}.py, 5 окон и 54 записи. replay.py после 0112 на споре и замене, owner_ack.py с потерей HTTP-ответа и новым процессом, 5 ревизий без изменений, exit 0. Новый обратный прогон в T-012.
- verify_now: no — проверка общего контура в T-012.

### T-012: Пройти оба урока с реальной речью и памятью

- Status: done
- Owner: Павел
- Depends on: T-009, T-010, T-011
- Covers: REQ-COURSE-015, REQ-COURSE-016, REQ-COURSE-017, REQ-COURSE-018, REQ-COURSE-019, REQ-COURSE-020, REQ-COURSE-021, REQ-VOICE-69, REQ-VOICE-70, REQ-VOICE-71, REQ-MEM-18, REQ-MEM-19, REQ-MEM-20, REQ-MEM-21
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/voice-runtime.md`, `KnowledgeBase/architecture/companion-services.md`
- Work: Собрать общую ревизию, подключить живые зависимости. Провести матрицу AT-01–13 по inputs/scenarios.md, добавить наблюдения в inputs/conformance.md. Коллега управляет задержками окон и сбоями, Павел сверяет наблюдаемый результат.
- Boundaries: Авторизованный синтетический пилот. Для сравнения критериев идентичные входы после STT, для проверки аудиотракта Chrome с синтетическим аудио и отдельная дорожка устройства.
- Done when: Чистый A02 → новый день → A07 даёт две оценки. A04 → пауза → A05 → A06 → A09 даёт четыре. По всем проверкам есть исходы и доказательства.
- Verification: Сопоставить экран, фактическое воспроизведение, квитанции, доказательства, журнал и профиль. Отдельно проверить старый текстовый клиент и личный звонок.

#### Completion

- Changed: Пройдены оба урока в браузере, живые личные и ролевые реплики, матрица правил, смена календарной даты и независимая проверка до и после пяти окон.
- Contract: AT-01–13 и весь набор требований к занятиям, речи и памяти. Отчёт inputs/conformance.md.
- Boundaries: Авторизованный синтетический пилот. Для сравнения критериев идентичные входы после STT, для проверки аудиотракта Chrome с синтетическим аудио и отдельная дорожка устройства.
- Leading risk: Нагрузка и неоднозначные короткие реплики. Сбой закрывает выдачу при недействительной версии, неподтверждённый звук не даёт оценки.
- Evidence: подтверждено запуском — test_course_matrix.py по 10/10 на движок, 4/4 overnight, Chrome auto, review, personal, interrupt, conversation и dispute, test_interaction.py 9/9, test_course_messages.py 3/3, grounded.py 9 ответов, reverse.py на 0112 с новым пользователем, 38 тестов Memory. Итоговые проверки exit 0, неудачные диагностические пробы перечислены в отчёте.
- verify_now: no — повторять при изменениях соответствующих контрактов, провайдера или схемы.

### T-013: Подтвердить перенос, совместимый выпуск и откат

- Status: done
- Owner: Коллега
- Depends on: T-010, T-011
- Covers: REQ-COURSE-016, REQ-COURSE-018, REQ-COURSE-019, REQ-COURSE-021, REQ-VOICE-70, REQ-VOICE-71, REQ-MEM-19, REQ-MEM-21
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/service-contracts.md`, `KnowledgeBase/architecture/voice-runtime.md`, `KnowledgeBase/architecture/companion-services.md`
- Work: Расширить services/courses/transfer и эксплуатационные переключатели по §7. После помощи выполнить DeepTutor → Reference → новый ответ → DeepTutor. Остановить прежний движок и доставить поздний финал. Проверить возврат к тексту.
- Boundaries: Материализация целевого адаптера ограничена учебным снимком. Диспетчер не переиздаёт события при импорте.
- Done when: Сохранены режим, помощь, прогресс, сроки, идентичность событий. Старое поколение не меняет ответ.
- Verification: AT-14, а также AT-12–13 на границе переноса и с прежними потребителями. Передать Павлу доказательство для единого отчёта. При изменении сборки обновить затронутые проверки T-012.

#### Completion

- Changed: Сверены перенос на Reference без доступа к DeepTutor и обратное переключение после новой сдачи. Добавлен запуск только с текстом и восстановление обработчика после сбоя БД.
- Contract: REQ-COURSE-016,018,019,021, REQ-VOICE-70–71 и REQ-MEM-19–21. Режим, сцена, помощь, результаты, сроки и набор источников проверяются до и после.
- Boundaries: Материализация целевого адаптера ограничена учебным снимком. Диспетчер не переиздаёт события при импорте.
- Leading risk: Старое поколение получило 403. Испытание усилено непустым набором источников и сменой режима в обе стороны. Таймаут локальной PostgreSQL потребовал повтора на изолированной БД.
- Evidence: подтверждено запуском — COURSES_DB_TIMEOUT=20 COURSES_MV_TRANSFER=1 pytest services/courses/tests/test_interaction_transfer.py, 1 passed за 209.90 с, exit 0. test_faults.py и test_editions.py 7 passed, прежний браузерный путь и тесты Voice пройдены.
- verify_now: no — сводка в T-014.

### T-014: Свести приёмку и обновить базу знаний

- Status: done
- Owner: Павел
- Depends on: T-012, T-013
- Covers: REQ-COURSE-015, REQ-COURSE-016, REQ-COURSE-017, REQ-COURSE-018, REQ-COURSE-019, REQ-COURSE-020, REQ-COURSE-021, REQ-VOICE-69, REQ-VOICE-70, REQ-VOICE-71, REQ-MEM-18, REQ-MEM-19, REQ-MEM-20, REQ-MEM-21
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/service-contracts.md`, `KnowledgeBase/architecture/voice-runtime.md`, `KnowledgeBase/architecture/companion-services.md`
- Work: Объединить свидетельства двух исполнителей на итоговой версии в inputs/conformance.md. Обновить статьи из Knowledge update и путь из индекса. Зафиксировать запуск, восстановление, отключение возможностей и границы пилота.
- Boundaries: Локальная приёмка на синтетических аккаунтах. Контрольные пакеты, звук и секреты не приложены.
- Done when: Каждому AT соответствует проверяемая запись на итоговой версии. Другой участник может восстановить стенд по статьям.
- Verification: Сопоставить версии матрицы и журналов, закрыть пробелы по Escalation. Проверить ссылки на действующие команды и контракты.

#### Completion

- Changed: Сведены наблюдения в inputs/conformance.md, обновлены четыре статьи, индекс и запуск scripts/course-pilot/start.sh.
- Contract: Все AT-01–14 привязаны к процедуре, проверяемым исходам и ограничениям. В отчёте указаны версии, ошибки и повторные проверки.
- Boundaries: Локальная приёмка на синтетических аккаунтах. Контрольные пакеты, звук и секреты не приложены.
- Leading risk: Нельзя переносить времена перегруженного стенда на эксплуатацию. Показатели выделены по границам, извлечение профиля отделено от оперативного журнала.
- Evidence: подтверждено запуском — повторный запуск пилота, Chrome personal после рестарта exit 0, check_sdd.py, проверка ссылок четырёх статей и индекса, git diff --check, Ruff и tsc без ошибок.
- verify_now: no — передано на T-FINAL.

### T-FINAL: Final review

- Status: done
- Owner: Павел, коллега сверяет платформенную часть
- Depends on: T-001, T-002, T-003, T-004, T-005, T-006, T-007, T-008, T-009, T-010, T-011, T-012, T-013, T-014
- Covers: все USR/REQ, исходные материалы, AT-01–14 и весь diff
- Knowledge: `KnowledgeBase/architecture/persea-courses.md`, `KnowledgeBase/architecture/service-contracts.md`, `KnowledgeBase/architecture/voice-runtime.md`, `KnowledgeBase/architecture/companion-services.md`
- Boundaries: Синтетический веб-пилот. Реальный микрофон проверен по состоянию дорожки, браузерный ввод и проигрывание по синтетическому сигналу и курсору. Без публикации.
- Done when: подтверждены контракт, полнота отчёта, обновление знаний, обратимость выпуска и отсутствие незакрытых рисков
- Verification: сопоставить итоговый diff и условия spec.md с единым отчётом T-014. Повторить только потерявшие актуальность проверки.

#### Completion

- Changed: Проверены контракты и совокупный diff с новыми файлами. Исправлены гонки режима, повтор подсказки, устаревшая выдача, повторная проверка спора и восстановление worker.
- Contract: USR-1–4, REQ-COURSE-015–021, REQ-VOICE-69–71, REQ-MEM-18–21, AT-01–14. Трассировка и итоговые запуски в inputs/conformance.md.
- Boundaries: Синтетический веб-пилот. Реальный микрофон проверен по состоянию дорожки, браузерный ввод и проигрывание по синтетическому сигналу и курсору. Без публикации.
- Leading risk: Неоднозначный STT требует уточнения. Модель может не извлечь формат в профиль. При перегрузке возможны отказы. Критических нарушений при повторе не выявлено.
- Evidence: подтверждено запуском — полная матрица 52 исхода, четыре входа на новую дату, Chrome review/auto/interrupt/personal, сообщения 3/3, интерактивные сценарии 9/9, Memory 38/38, reverse и owner_ack, перенос и восстановление. Подробности и условия повтора в inputs/conformance.md.
- Knowledge result: `KnowledgeBase/architecture/persea-courses.md` — занятия и перенос, `KnowledgeBase/architecture/voice-runtime.md` — учебный звонок и доказательство воспроизведения, `KnowledgeBase/architecture/companion-services.md` — поправки, обязательства и актуализация профиля. `KnowledgeBase/architecture/service-contracts.md` — порядок совместимого обновления. Обновлено в T-014.
- Verdict: ready

### T-ARCHIVE: Перенести требования и закрыть изменение

- Status: done
- Owner: Павел
- Depends on: T-FINAL
- Archive path: KnowledgeBase/SDD/changes/archive/2026-12-22-persea-courses-memory-voice

## Проверки

[Единый отчёт приёмки и условия повтора](inputs/conformance.md).
