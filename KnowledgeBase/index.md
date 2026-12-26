# Индекс проектных знаний

Это единая база для команд голосового сервиса. Здесь хранятся сведения, которые нужны для следующего решения о продукте или конкретном сервисе. Материалы, по которым сам помощник отвечает пользователям, ведёт подключающий их продукт. [Описание проекта](../README.md)

## Контракты сервисов

- [Состав релиза v1 трёх сервисов](SDD/changes/archive/2026-12-07-memory-api-v1/spec.md#состав-релиза-v1), [установка на одной VPS](SDD/changes/archive/2026-12-07-memory-api-v1/design.md#развёртывание-на-одной-vps) и [план реализации](SDD/changes/archive/2026-12-07-memory-api-v1/tasks.md).
- [Три внешних API — выбор компонентов, методы и примеры](discovery/service-api.md) и [коллекция Postman](discovery/service-api.postman_collection.json).
- [Память v1 — руководство клиента](SDD/changes/archive/2026-12-07-memory-api-v1/client.md) и [исходный OpenAPI](SDD/changes/archive/2026-12-07-memory-api-v1/openapi.yaml). Дополнения v1 включают [чтение формы обращения](architecture/companion-services.md#форма-обращения-без-истории) ([OpenAPI](../services/memory/address-preference.openapi.yaml)), [отзыв событий при потере ответа](architecture/companion-services.md#отзыв-событий-при-потере-ответа) и [схема операции](../services/memory/event-revocations.openapi.yaml). Действующие требования: [Memory](SDD/specs/memory-api/spec.md), [User Profile](SDD/specs/user-profile/spec.md), [Agent Profile](SDD/specs/agent-profile/spec.md); [принятая дельта v1](SDD/changes/archive/2026-12-07-memory-api-v1/spec.md) сохранена в архиве.

## Общие знания продуктов

- [Подключение предметных парсеров](discovery/shared-knowledge-ingestion.md). Регистрация потоков, примеры входных материалов, повторная доставка, обновления и отзыв.

- [Постоянный сбор и фоновое развитие библиотеки](discovery/shared-knowledge-operations.md). Роли агентов, проверка оснований, публикация и контроль затрат.

- [Единицы знания, связи и поиск дублей](discovery/shared-knowledge-units.md). Рабочая гипотеза для общей библиотеки, которую продукты пополняют по мере появления запросов.

## Курсы и обучение

- [Ручное прохождение трёх занятий](../scripts/learning_lab/pilot-mvp-guide.md) · [Фактические результаты MVP](../scripts/learning_lab/pilot-mvp-report.md) · [Открытые условия и ограничения](../scripts/learning_lab/pilot-mvp-backlog.md). Полная приёмка T-PILOT остаётся открытой.
- **[Что ведёт DeepTutor и что проверяет Persea](SDD/changes/persea-learning-core/design.md#ревизия-учебного-цикла)**. [Границы первой версии](SDD/changes/persea-learning-core/spec.md#что-входит-в-первую-версию), [повторения и календарь](deeptutor/planning.md#как-получить-повторения-одного-пути), [приёмка на трёх маршрутах](SDD/changes/persea-learning-core/tasks.md#матрица-приёмки-t-023).
- **[Как DeepTutor выявляет слабые места программы и предлагает новую редакцию](product/persea-learning-core.md#как-deeptutor-находит-слабые-места-курса)**. [Примеры А-17, Ф6 и Ф9](SDD/changes/persea-learning-core/spec.md#пересмотр-курса-по-результатам-обучения) · [Результаты перехода между темами](product/persea-material-effectiveness.md#как-проверять-переход-между-темами) · [Предпросмотр карты Mastery](deeptutor/mastery.md#как-проверить-предложение-об-изменении-пути).
- **[Как развивается библиотека учебных инструментов](product/persea-learning-tools.md#как-библиотека-развивается-по-итогам-занятий)**. Где искать недостающие тренажёры, что можно улучшить без разработки и когда вернуться к заявке. [Оценка пользы](product/persea-material-effectiveness.md#как-оценивать-изменение-тренажёра) · [Что видно в Mastery](deeptutor/mastery.md#что-можно-узнать-о-недостающем-тренажёре) · [Три примера и расчёты](SDD/changes/persea-learning-core/spec.md#развитие-библиотеки-инструментов).
- **[Генерация интерактивных инструментов через DeepTutor](product/persea-learning-tools.md#генерация-интерактивного-инструмента)**. Что запускать на стенде, как проверить поведение и выпустить общую версию без кода модели. [Book Engine](deeptutor/books.md#как-книга-готовит-интерактивный-блок) · [Сравнение с visualize](deeptutor/media.md#интерактивная-страница-и-граница-проверки) · [А-17, Ф6 и Ф9](SDD/changes/persea-learning-core/spec.md#генерация-интерактивных-инструментов).
- **[Библиотека учебных инструментов Persea](product/persea-learning-tools.md)**. Когда достаточно готового инструмента, что DeepTutor может собрать или сгенерировать и как принять новый вариант. [Три сборки](SDD/changes/persea-learning-core/spec.md#три-воспроизводимые-сборки) · [Примеры данных](SDD/changes/persea-learning-core/inputs/lesson-tools.v1.json) · [Проверка генераторов DeepTutor](deeptutor/books.md#какие-данные-можно-перенести-в-занятие).

- **[Образовательное пространство занятия](SDD/changes/persea-learning-core/spec.md#образовательное-пространство-занятия)** · [Как DeepTutor управляет инструментами через Persea](SDD/changes/persea-learning-core/design.md#68-как-deeptutor-выбирает-инструмент-и-управляет-показом) · [Проверка MCP](deeptutor/dialogue.md#как-преподаватель-вызывает-внешний-инструмент) · [График и визуальный вопрос](deeptutor/media.md#что-именно-вернулось-в-клиент). Доска, материалы, рабочий лист, управление и подсказки в трёх сценариях.

- **[Создание и изменение курса в DeepTutor](SDD/changes/persea-learning-core/spec.md#как-создаются-три-программы)** · [Подбор материалов](product/persea-knowledge-composition.md#что-получает-ученик-при-создании) · [Голос, экран и управляемая демонстрация в Persea](SDD/changes/persea-learning-core/design.md#67-persea-как-внешний-интерфейс). Три примера и [проверка создания пути](discovery/experiments/persea-deeptutor-authoring.py).

- **[DeepTutor — справочник всех возможностей](deeptutor/index.md)**. Поиск по задаче, [инструменту](deeptutor/catalog/tools.md), [HTTP API](deeptutor/catalog/http.md), [WebSocket, SDK и CLI](deeptutor/catalog/interfaces.md). Срез 1.7.7, границы возможностей и результаты локальных проверок.
- **[DeepTutor — 34 примера и опыт внедрения](deeptutor/cases/index.md)**. [Как наполняют базу](deeptutor/cases/materials.md), [клиенты и голос](deeptutor/cases/clients.md), [данные исследований](deeptutor/cases/research.md) и [применение в трёх сценариях Persea](deeptutor/cases/persea.md).
- **[DeepTutor ведёт занятие, Persea отвечает за общение и доступ](discovery/persea-deeptutor-first.md)**. Пересмотр направления. Тренировка видна сразу, подтверждение навыков следует после разбора. [Локальная проверка диалога и карточек](discovery/experiments/persea-deeptutor-dialogue.py).
- **[Как теперь устроено образовательное ядро](product/persea-learning-core.md)** · [Архитектура с DeepTutor](SDD/changes/persea-learning-core/design.md) · [Возобновлённый план первой версии](SDD/changes/persea-learning-core/tasks.md). Два режима изменения обязательных результатов для любой программы. [Проверка смены цели с открытым вопросом](discovery/experiments/persea-deeptutor-path.py).
- [Библиотека педагогических методик](product/persea-teaching-methods.md). Сценарии, сочетание методов и адаптация к паре ученика и преподавателя.
- [Педагогическая эффективность и подбор материалов](product/persea-material-effectiveness.md). Профили ученика и преподавателя, самостоятельность, перенос и повторение.
- [Карточка знания и фоновое обогащение](product/persea-knowledge-card.md). Минимум для применения, потребности курса, проверка и повторное использование.
- [Границы знаний, ID и автоматическая разметка](product/persea-knowledge-graph.md). Примеры Mobile AppSec и физики для 6-го и 9-го классов.
- **[Общие знания и учебные ресурсы → сборка курса](product/persea-knowledge-composition.md)**. Два слоя, связи с фрагментами, выбор ресурсов и интеграция с DeepTutor.

- **[Общая концепция образовательного ядра Persea](product/persea-learning-core.md)** · [Доменная модель, программы России и Англии](product/persea-learning-domain.md) · [Принятая дельта и приёмка](SDD/changes/persea-learning-core/spec.md) · [Исследование двух сквозных кейсов](discovery/persea-learning-core.md).

- [Практические занятия и образовательная среда](discovery/persea-practice-workspace.md). Общая модель для школы и профессии. [Школьная тетрадь, домашняя работа и роли взрослых](discovery/persea-school-practice.md) · [Рабочий лист Mobile AppSec](discovery/persea-appsec-practice-2-5.md).

- [Мотивация и рост компетенций](discovery/persea-learning-growth.md). Как показать самостоятельность и перенос навыка, собрать портфолио и помочь вернуться к Mobile AppSec после паузы.

- [Планирование нескольких курсов с персональным наставником](discovery/persea-learning-plan.md). Общая нагрузка, домашние задания, очередь повторений и перестройка недели после пропуска.

- [Личность и методика AI-преподавателя](discovery/persea-teacher-profile.md). Agent Profile, педагогическая адаптация, инициатива и передача работы специалисту на примере Mobile AppSec.

- [Занятие с AI-преподавателем](discovery/persea-tutor-session.md). Как выбрать следующий шаг, обсудить материал, прерваться и подтвердить навык на примере Mobile AppSec.

- [Персональная образовательная библиотека и DeepTutor Book Engine](discovery/persea-learning-library.md). Как готовить общие материалы, личные пояснения и задания на примере Mobile AppSec.

- [Модель курса и персональная программа Mobile AppSec](discovery/persea-course-model.md). Что фиксировать при согласовании, как готовить занятия и менять маршрут без потери прогресса.

- [Диагностика и сквозная оценка навыков](discovery/persea-assessment.md). Проверка DeepTutor, выбор методов, задания и перенос результатов Mobile AppSec.

- [Гипотезы о навыках из повседневного общения](discovery/persea-skill-hypotheses.md). Три режима ученика, основания, диагностика, исправления и отзыв.

- [Модель ученика Persea](discovery/persea-learner-profile.md). Границы User Profile, Memory, Courses и DeepTutor, персонализация и перенос результатов между целями.

- [Профили целей для профессии и школы](discovery/persea-target-profiles.md). Формирование специализаций Mobile AppSec, различия Junior, Middle и Senior, школьная программа и доказательства освоения.

- [Компетенции, навыки и уровни Mobile AppSec](discovery/persea-competencies.md). Три типа целей, проверка Mastery Path, пример диагностики и переноса результатов.

- [Persea — общая библиотека и персональные курсы](discovery/persea-course-authoring.md). Brainstorming по DeepTutor, импорту, языкам и оценке навыков на примере Mobile AppSec.

- [Persea Courses Low Latency Dialogue — требования](SDD/changes/persea-courses-low-latency-dialogue/spec.md) · [Архитектура оптимизаций](SDD/changes/persea-courses-low-latency-dialogue/design.md) · [План Павла и Владимира](SDD/changes/persea-courses-low-latency-dialogue/tasks.md) · [Приёмка на A1](SDD/changes/persea-courses-low-latency-dialogue/inputs/acceptance.md). Скорость ответа внешним голосом, актуальность памяти и сохранение качества урока.

- [Persea Courses Low Latency Dialogue — ответ за 2,5 секунды](discovery/persea-courses-low-latency-dialogue.md). Discovery и Elaborate для внешних голосов, параллельной работы памяти и подготовки звонка без потери качества урока.

- [Persea Courses Multi-provider TTS — требования](SDD/changes/persea-courses-multi-provider-tts/spec.md) · [Архитектура](SDD/changes/persea-courses-multi-provider-tts/design.md) · [План на двух разработчиков](SDD/changes/persea-courses-multi-provider-tts/tasks.md) · [Приёмка на A1](SDD/changes/persea-courses-multi-provider-tts/inputs/acceptance.md). Gemini, Grok, Fish Audio и локальная озвучка, точность речи, прерывание и стоимость занятия.

- [Persea Courses — Gemini TTS, Grok TTS и Fish Audio](discovery/persea-courses-tts.md) · [Протокол сравнения на двух уроках A1](discovery/persea-courses-tts-pilot.md). Discovery и Elaborate для голоса преподавателя, слепого прослушивания, скорости, перебиваний и стоимости занятия.

- [Persea Courses Live Dialogue — требования](SDD/changes/archive/2026-12-24-persea-courses-live-dialogue/spec.md) · [Архитектура](SDD/changes/archive/2026-12-24-persea-courses-live-dialogue/design.md) · [План для двух разработчиков](SDD/changes/archive/2026-12-24-persea-courses-live-dialogue/tasks.md) · [Контрольные эпизоды, замеры скорости и уместность преподавателя](SDD/changes/archive/2026-12-24-persea-courses-live-dialogue/inputs/acceptance.md) · [Журнал приёмки](SDD/changes/archive/2026-12-24-persea-courses-live-dialogue/inputs/conformance.md).

- [Persea Courses — темп живого занятия и поведение преподавателя](discovery/persea-courses-live-dialogue.md). Discovery и Elaborate для кафе и гостиницы A1, сценарии L01–L12, замеры и проверка естественности C1–C7.

- [Голосовой пилот с памятью — запуск, восстановление и откат](../scripts/course-pilot/README.md) · [Отчёт A1 и приёмка](SDD/changes/archive/2026-12-22-persea-courses-memory-voice/inputs/conformance.md).

- [SDD второй фичи — Persea Courses Memory & Voice](SDD/changes/archive/2026-12-22-persea-courses-memory-voice/spec.md). Ручная и автоматическая сдача с переключением, память сцен и пары, поправки до консолидации. [Контрольные сценарии A1](SDD/changes/archive/2026-12-22-persea-courses-memory-voice/inputs/scenarios.md).
- [Persea Courses — голосовой урок с памятью преподавателя](discovery/persea-courses-memory-voice.md). Discovery и Elaborate, два урока A1, свежие поправки до консолидации Hindsight, учёт помощи и проверка переключения сцен.
- [Persea Courses v1 — устройство, запуск и замена движка](architecture/persea-courses.md).
- [Действующий контракт](SDD/specs/persea-courses/spec.md) · [SDD первой фичи Persea Courses](SDD/changes/archive/2026-12-22-persea-courses-core/spec.md). [Архитектура, данные и интерфейсы](SDD/changes/archive/2026-12-22-persea-courses-core/design.md) · [План для двух разработчиков](SDD/changes/archive/2026-12-22-persea-courses-core/tasks.md) · [Контрольные примеры A1](SDD/changes/archive/2026-12-22-persea-courses-core/inputs/a1-v1.json).

- [Persea — общая платформа курсов и сменяемый учебный движок](discovery/persea-courses.md). Discovery и Elaborate, интерфейс для двух разработчиков, смена поставщика, границы MVP и критерии C01–C14. [Проверка переносимости результатов A1](discovery/experiments/persea-a1-portability.py).

- [Persea — автоматическое обновление профиля и действия агента](architecture/companion-services.md#обновление-профиля-и-действия-агента-по-окнам). [Повтор пяти окон](discovery/experiments/persea-memory/README.md#общий-движок-persea).
- [Persea — материалы исследований DeepTutor и два урока A1](discovery/persea-english-mvp.md). Общая логика для языка, ЕГЭ, ОГЭ и спорта, границы памяти и решение по Tutor MCP. [Локальная проверка Mastery Path](discovery/experiments/persea-a1.py). [Проверка API и WebSocket с DeepSeek](discovery/experiments/persea-a1-live.py). [Память, исправления фактов и консолидация Hindsight](discovery/experiments/persea-memory/README.md). [Изоляция памяти DeepTutor и поиск по курсу](discovery/experiments/persea-memory/isolated_tutor.py). [Живой прогон Memory и DeepTutor](discovery/experiments/persea-memory/live_run.py). [Действия преподавателя](discovery/experiments/persea-memory/course_state.py) и [актуализация профиля](discovery/experiments/persea-memory/reconcile_profile.py).

## Исследования памяти и профилей

- [Как продолжать историю в голосовом разговоре](discovery/voice-memory-dialogue.md). Разбор от 16 декабря 2026 года о естественных ответах, привязке событий, перебиваниях и переносе на новые темы. [Предложение](SDD/changes/voice-personal-memory/spec.md#продолжение-истории) · [Решение](SDD/changes/voice-personal-memory/design.md#общее-продолжение-истории)

- [Как Лиоре помнить факты годами и вовремя спрашивать о прошлом](discovery/voice-memory-retrieval.md). Исследование от 15 декабря 2026 года о поиске во время речи, незавершённых планах и проверке задержки.
- [Три независимых сервиса и их открытые движки](discovery/three-service-boundaries.md) — внешний интерфейс каждого сервиса, сравнение по задачам, владелец каждой записи и выбор между адаптером и форком. [Исходная проверка компонентов](discovery/profile-services-oss.md).
- [Пилот трёх сервисов на русском диалоге](discovery/experiments/memory-services/README.md) — четыре варианта поиска, извлечение фактов, отзыв источника и закрепление версии персоны.
- [Hindsight на шести месяцах диалога](discovery/experiments/hindsight-months/README.md) — консолидация, обновление сводок, поправка пользователя и удаление при работающей задаче.
- [Исследование адаптера перед планированием](discovery/experiments/adapter-consistency/README.md) — немедленная поправка, забывание при активном retain, свежесть сводок и повтор извлечения после стирания профиля.
- [Профиль человека, профиль персонажа и правила их взаимодействия](discovery/agent-user-profiles.md) — границы памяти и каталога персонажей, хранение графа в PostgreSQL и сборка инструкций на один ответ. [Матрица атрибутов](discovery/profile-dimensions.md) и [проверочные случаи](discovery/profile-interaction-cases.yaml).
- [Время в памяти собеседника](discovery/memory-time.md) — временные срезы, сроки пользовательских просьб, русские выражения и пограничные случаи часовых зон.
- [Цифровой профиль собеседника по русскоязычному диалогу](discovery/user-profile.md) — основания для описания интересов и предпочтений, границы психометрического вывода и проверка пользы в двух парах.
- [Долговременная память цифрового человека](discovery/user-memory.md) — свободные разговоры с несколькими персонами, видимость профиля, память отношений и сцен. Сравнение открытых систем, запись и отзыв, фоновая консолидация и пилот для двух разработчиков.
- [Память собеседника в тексте и голосе](discovery/companion-memory.md) — практики пяти сервисов с персонажами, события открытых голосовых библиотек и проверка исправлений, инициативы, отключения памяти и отката сцены.
- [Многоступенчатая память в цикле агента](discovery/agent-memory-pipeline.md) — контекст и компактизация в API и SDK, обработка одного хода, PostgreSQL, жизненный цикл эмбеддингов и проверка гибридного поиска.
- [Как подключать память к агенту](discovery/memory-integration.md) — два места для прокси, выборочный захват, прямая запись, поиск и пакет контекста без проксирования, работа при полном обходе.

## Концепты

| Когда читать | Документ |
| --- | --- |
| Как подключить приложение, что помнит голосовой сервис и чем персонаж отличается от голоса | [Голосовой сервис](product/voice-service.md) |
| Несколько пилотов на одной VPS, отдельные профили, каталоги и настройки | [Изоляция приложений](architecture/application-isolation.md) |
| Владельцы данных, подключение и эксплуатация трёх сервисов | [Memory и профили](architecture/companion-services.md) |
| Как «Голос» выбирает событие, формулирует ответ и понимает короткое продолжение | [Как память участвует в разговоре](architecture/companion-services.md#как-память-участвует-в-разговоре) |
| Выделение сервиса, подключение приложения, изменение API или события, смена владельца данных | [Границы сервисов и публичные контракты](architecture/service-contracts.md) |
| Изменение голосовой сессии, звукового потока или провайдера STT, LLM, TTS | [Голосовой контур](architecture/voice-runtime.md) |
| Перебивание, конец мысли, маршрутизация моделей, черновая генерация и акустические пилоты | [Управление естественным диалогом](architecture/conversation-control.md) |
| Выбор TTS: цены, условия для взрослого контента, спокойный женский голос и параллельные разговоры | [Сравнение TTS-провайдеров](architecture/tts-providers.md) |
| Выбор разговорного API с русским аудиовходом и аудиовыходом вместо каскада STT → LLM → TTS | [Speech-to-speech API](architecture/speech-to-speech.md) |

Команда, меняющая поведение или принимающая решение, поддерживает соответствующую статью в этой базе. Когда материалов об одной области станет много, добавьте тематический индекс внутри `KnowledgeBase/` и ссылку на него здесь. Новую статью достаточно добавить в ближайший тематический индекс. [Ведение знаний и формат OKF](../workflow/context.md#обновление-базы-знаний)

Действующие контракты, планы и архив находятся в [разделе SDD](SDD/README.md). Рабочие исследования при необходимости сохраняются в `KnowledgeBase/discovery/`. Проверенные выводы, полезные для следующих задач, получают место в тематической статье.

## Исследования

| Когда читать | Документ |
| --- | --- |
| Уточнить, какие функции есть в DeepTutor, где находится реализация и что проверено на стенде | [Справочник DeepTutor](deeptutor/index.md) · [Методика и версия](deeptutor/evidence.md) |
| Найти проект на DeepTutor, понять границы доработки и проверить первоисточник | [Указатель внедрений](deeptutor/cases/index.md) · [Интеграции](deeptutor/cases/integrations.md) · [Опыт пользователей](deeptutor/cases/field.md) |
| Долгая память, изменения событий, уместность вопросов и смысл коротких ответов. Срез на 16 декабря 2026 года | [Публикации, код и обсуждения](discovery/voice-memory-continuity.md) · [Устройство и примеры разговора](SDD/changes/voice-personal-memory/design.md#память-о-событиях-и-людях) |
| Основания общего характера/роли GLM/Jev, сменных TTS и согласованных реакций; передано в SDD; актуальное исполнение — в плане и voice-runtime | [Jev и координация голосового диалога — рабочий brief](discovery/jev-voice-coordination.md) |
| Двуязычный банк Jev для Татьяны, смешанный разговор и адаптация манеры по памяти | [Исследование и план](discovery/jev-bilingual-phrase-library.md) · [Текстовый каталог](discovery/jev-bilingual-phrase-catalog.md) |
| Открытые компоненты для перебиваний, конца мысли, акустических реакций и истории услышанного; ограничения текущей связки со STT | [Естественный голосовой диалог — рабочий brief](discovery/open-source-voice-interaction.md) |
| Пилот различения ораторов и обращений, запуск и проверенные ограничения Grok | [Собеседники и адресат](discovery/primary-speaker-isolation.md) · [Браузерная проверка](discovery/grok-diarization-pilot.md) |
| Спокойный женский голос для взрослого продукта: замена Sulafat, квоты API, перенос Jev и границы проверки | [Женский TTS для параллельных звонков — рабочий brief](discovery/sulafat-concurrent-sessions.md) |

## Предложения и планы изменений

| Когда читать | Документ |
| --- | --- |
| Личная память в «Голосе», включение по флагу, поиск, вопросы о планах и проверка скорости | [Требования и приёмка](SDD/changes/voice-personal-memory/spec.md) · [Решение](SDD/changes/voice-personal-memory/design.md) · [Общий план с авторизацией](SDD/changes/voice-personal-memory/tasks.md) · [Поиск события после перезвона и замеры](SDD/changes/voice-personal-memory/inputs/event-recall-20261221.md) |
| Самостоятельная регистрация, вход с разных устройств, выход во время звонка и привязка личной памяти | [Аккаунты и личная память — требования и приёмка](SDD/changes/personal-memory-accounts/spec.md) |
| Подключение продуктов, доступ к памяти и профилям, смена голоса одного персонажа, фоновые задания и защита от регрессий | [Требования и приёмка](SDD/changes/voice-product-integration/spec.md) · [Решение](SDD/changes/voice-product-integration/design.md) · [План подключения и проверки](SDD/changes/voice-product-integration/tasks.md) · [Пример и откат](../projects/voice-integration-pilot/README.md) · [Результаты](SDD/changes/voice-product-integration/inputs/integration-check.md) · [Память и реакции Лиоры](SDD/changes/voice-product-integration/inputs/dialogue-followup.md) |
| Каталог проекта, выбор личности и правила быстрой реакции | [Контракт](SDD/changes/responsive-voice/spec.md) · [План](SDD/changes/responsive-voice/tasks.md) |
| Перебивания, история услышанного, общий характер GLM и Jev, сменные TTS и ограничения параллельного синтеза | [Контракт](SDD/changes/natural-conversation/spec.md) · [Решение](SDD/changes/natural-conversation/design.md) · [План](SDD/changes/natural-conversation/tasks.md) · [Повтор нагрузки](SDD/changes/natural-conversation/inputs/concurrent-voice-pilot.md) |
| Лиора и Татьяна, задержки речи, выбор модели, реакции Jev, перебивания и параллельные звонки | [Контракт](SDD/changes/voice-dialogue-latency/spec.md) · [Решение](SDD/changes/voice-dialogue-latency/design.md) · [План сравнения](SDD/changes/voice-dialogue-latency/tasks.md) · [Исходные измерения](SDD/changes/voice-dialogue-latency/inputs/dialogue-review.md) · [Результаты пилота](SDD/changes/voice-dialogue-latency/inputs/experiment.md) · [Переслушивание и проверка повторов](SDD/changes/voice-dialogue-latency/inputs/voice-loop.md) · [Проверки Лиоры](SDD/changes/voice-dialogue-latency/inputs/liora.md) |
