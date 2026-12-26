---
type: reference
title: "DeepTutor · Проекты и опыт внедрения"
description: "Путеводитель по 34 примерам, внешним разработкам, официальным рецептам и исследованиям. Срез открытых источников на 25 декабря 2026 года."
sources:
  - https://github.com/zhuangzztong-bit/deeptutor-yzu-math-kb
  - https://github.com/TyriontheimpLannister/pdf-to-deeptutor
  - https://github.com/jlmanohar/deeptutor-docling
  - https://github.com/lyyyym/deeptutor-xueban
  - https://github.com/kaiykk/deeptutor-code-harness
  - https://github.com/carlyuan-dev/DeepTutor-HKDSE
  - https://github.com/Yang-chen-hong/deeptutor-assignment
  - https://github.com/johnbamboowu/DeepTutor
  - https://github.com/zkw90274-dot/deeptutor-review-mcp
  - https://github.com/newisland0002-collab/kids-study-desk
  - https://github.com/3yangyang9/DeepTutor-AILearning
  - https://github.com/112-Li-del/CaiWen
  - https://cmce.scau.edu.cn/_t819/2026/0902/c4639a442877/page.htm
  - https://github.com/TinyPandaGame/deeptutor-mobile
  - https://github.com/Kyliu2023/kaixin-k12-tutor
  - https://github.com/FSOTM/deeptutor-private
  - https://github.com/aifalabsglobal/aimtutor_rag
  - https://github.com/Suyutao/DeepTutor-MCP
  - https://github.com/TecFancy/dsh-deeptutor
  - https://github.com/hyyzero/dsh-deeptutor-study
  - https://github.com/SaMappp/DeepTutor-Personalization
  - https://github.com/evan188199-tech/deeptutor-reading-plugins
  - https://github.com/j75689/deeptutor_acp_bridge
  - https://github.com/henrywu829/TutorFlow
  - https://github.com/xiao9-web/deeptutor-engine
  - https://github.com/ericzhoun/deeptutor-backend
  - https://github.com/ndpvt-web/deeptutor-claude-skill
  - https://github.com/render-examples/DeepTutor-on-Render
  - https://github.com/two-workspaces/deeptutor
  - https://hyper.ai/en/news/50558
  - https://blog.sudormrf.tech/posts/deeptutor-deploy-zh/
  - https://post.smzdm.com/p/a2qdo4nn/
  - https://github.com/HKUDS/DeepTutor/issues/1973
  - https://github.com/HKUDS/DeepTutor/issues/2848
  - https://github.com/HKUDS/DeepTutor
  - https://deeptutor.info/
  - https://deeptutor.info/manual/
  - https://deeptutor.info/eduhub/
  - https://deeptutor.studio/home/studio
  - https://arxiv.org/abs/2604.26962
  - https://github.com/search?q=%22HKUDS%2FDeepTutor%22+in%3Areadme&type=repositories
  - https://github.com/HKUDS/DeepTutor/forks
  - https://github.com/HKUDS/DeepTutor/issues?q=is%3Aissue+%22Mastery+Path%22
  - https://github.com/HKUDS/DeepTutor/pull/1785
  - https://github.com/HKUDS/DeepTutor/issues/1916
---

# DeepTutor — проекты и опыт внедрения

[Справочник DeepTutor](../index.md) · [Версия и проверки](../evidence.md)

**Главный вывод для Persea.** Ближе всего к нашей задаче [мобильный клиент TinyPandaGame](clients.md). Его код показывает, как оставить ведение урока на сервере DeepTutor и продолжить занятие с телефона после разрыва связи. В [школьной адаптации Kaixin](clients.md#15--kaixin-k12--голос-камера-и-учебник-на-рабочем-столе) стоит изучить показ страницы и перебивания. Для общей библиотеки особенно полезны [математика YZU](materials.md), [синхронизация поиска и читалки](integrations.md#21--deeptutor-personalization--одна-книга-в-поиске-и-читалке) и [сопоставление понятий в учебном центре](institutions.md#11--deeptutor-ailearning--организация-кампусы-и-диагностика).

Срез открытых источников на **25 декабря 2026 года**. В указателе 34 примера, включая 28 внешних репозиториев. В это число входят реализации, материалы, заявки, отчёты, шаблоны и три пограничных случая. По этим данным нельзя установить число действующих учебных площадок и учеников.

## Маршруты чтения

| Задача команды | Раздел и главный вопрос |
| --- | --- |
| Понять, как сами авторы собирают опыт ученика | [Восемь официальных рецептов, шесть примеров EduHub и Studio](official.md). Где нужны ручное действие, настройка или внешний сервис |
| Принять документы, видео, код и экзамены | [Источники и сборка курса](materials.md). Как оставить проверяемую ссылку на страницу, секунду или версию |
| Провести экзамен или проверить самостоятельную работу | [Предметные правила и оценивание](assessment.md). Что именно проверяли и как учли помощь |
| Подключить семью, учебный центр или образовательный журнал | [Участники, права, граф и деньги](institutions.md). Где хранить общие понятия и личные результаты |
| Подключить свой мобильный клиент, голос, экран или камеру | [Интерфейсы и доставка](clients.md). Кто отвечает ученику, как остановить ответ и как возобновить занятие |
| Вызвать DeepTutor из другого продукта | [Варианты интеграции](integrations.md). Что работает через CLI и MCP, где нужен патч, а где использована только идея |
| Оценить надёжность | [Размещение, опыт пользователей и 12 условий отказа](field.md). Как обнаружить потерю материала, ответа или оценки |
| Проверить, что доказано о педагогике | [Публикации и измерения](research.md). Чем отличаются оценка объяснения, диагностика и удержание знания |
| Сопоставить с нашим проектом | [Три сценария Persea](persea.md). Общий планшет, линейка и график, передача между голосом и текстом |

## Указатель проектов и свидетельств

Первая ссылка в строке ведёт к разбору. Последняя открывает источник. Внутри разбора есть ссылки на конкретные файлы в проверенной ревизии. «Код» обозначает статическую проверку механизма. «Тесты» и «замер» относятся к материалам авторов. Проверку на нашем стенде отмечаем отдельно.

| Проект или случай | Что искать | Что можно изучить | Основание |
| --- | --- | --- | --- |
| [01 · YZU Math](materials.md#01--yzu-math--от-экзаменационных-работ-к-восьми-неделям-занятий) | Ollama, Markdown, Mastery Path | 8 работ, 56 тем, 8 недель. Готовый черновик | [материалы](https://github.com/zhuangzztong-bit/deeptutor-yzu-math-kb) |
| [02 · PDF-to-DeepTutor](materials.md#02--pdf-to-deeptutor--подготовка-сканов-по-оглавлению) | Сканы, MinerU, оглавление, рисунки | Отдельные PDF на тему и остаток для редактора | [код](https://github.com/TyriontheimpLannister/pdf-to-deeptutor) |
| [03 · DeepTutor Docling](materials.md#03--deeptutor-docling--парсер-внутри-поставки) | Docker, OCR, кеш моделей | Добавление парсера в поставку | [сборка](https://github.com/jlmanohar/deeptutor-docling) |
| [04 · Xueban](materials.md#04--xueban--поиск-внутри-записанной-видеолекции) | Видео, FFmpeg, faster-whisper, pgvector, sqlite-vec | Поиск лекции до секунды, нагрузочный тест SQL | [код и замер](https://github.com/lyyyym/deeptutor-xueban) |
| [05 · CodeTutor Harness](materials.md#05--codetutor-harness--когда-источником-служит-проект) | Tree-sitter, GraphRAG, проверка цитат, цена | 30 вопросов по двум проектам. Проверяемая сводка | [код и замер](https://github.com/kaiykk/deeptutor-code-harness) |
| [06 · DeepTutor-HKDSE](assessment.md#06--deeptutor-hkdse--экзамен-задаёт-правила-по-предметам) | Регион, экзамен, устная часть, оценка сочинения | Три предмета и минимальный набор для проверки | [код и тесты](https://github.com/carlyuan-dev/DeepTutor-HKDSE) |
| [07 · Assignment Checker](assessment.md#07--assignment-checker--проверить-требования-к-самостоятельной-работе) | Два документа, рубрика, проверка домашней работы | Выделение требований и опыт на 12 работах | [код и замер](https://github.com/Yang-chen-hong/deeptutor-assignment) |
| [08 · KET/PET LMS](assessment.md#08--ketpet--слой-lms-рядом-с-deeptutor) | Диагностика, Partner, английский | Маршруты LMS и ограничение импортёра вопросов | [код](https://github.com/johnbamboowu/DeepTutor) |
| [09 · Review MCP](assessment.md#09--review-mcp--что-оставить-ученику) | Интервальные повторения, самооценка, очередь | План по нескольким наборам и учёт подсказок | [код](https://github.com/zkw90274-dot/deeptutor-review-mcp) |
| [10 · Kids Study Desk](institutions.md#10--kids-study-desk--детский-вход-поверх-deeptutor) | Школьники, семья, задачи дня, повторение | Особый доступ ученика и интерфейс ребёнка | [код и разбор](https://github.com/newisland0002-collab/kids-study-desk) |
| [11 · DeepTutor-AILearning](institutions.md#11--deeptutor-ailearning--организация-кампусы-и-диагностика) | Учебный центр, граф знаний, дедупликация, бюджет | От сопоставления понятий до плана контрольной | [код и тесты](https://github.com/3yangyang9/DeepTutor-AILearning) |
| [12 · CaiWen](institutions.md#12--caiwen--результаты-вне-памяти-чата) | Профиль, попытки, импорт оценок | Отдельный журнал оценок с исправлениями | [код](https://github.com/112-Li-del/CaiWen) |
| [13 · SCAU · структурная химия](institutions.md#13--структурная-химия--заявка-университета) | OCR, RAG, преподаватель и ассистент | Запланированы 13 учебных случаев | [заявка](https://cmce.scau.edu.cn/_t819/2026/0902/c4639a442877/page.htm) |
| [14 · TinyPandaGame](clients.md#14--tinypandagame--другой-клиент-того-же-учебного-сервера) | Мобильный клиент, WebSocket, resume, фото | Продолжение хода, проверка нескольких версий | [код и тесты](https://github.com/TinyPandaGame/deeptutor-mobile) |
| [15 · Kaixin K12](clients.md#15--kaixin-k12--голос-камера-и-учебник-на-рабочем-столе) | Голос, MOSS-Live, Doubao, камера, физика | Уточнение субтитров, перебивание, отчёт по странице | [патч и замер](https://github.com/Kyliu2023/kaixin-k12-tutor) |
| [16 · FSOTM](clients.md#16--fsotm--озвучка-по-запросу-и-отмена) | Озвучка, Edge TTS, кеш, отмена | Прослушивание без отправки реплики | [код](https://github.com/FSOTM/deeptutor-private) |
| [17 · AimTutor](clients.md#17--aimtutor--интерфейс-аккаунта-и-наглядность) | Clerk, SerpAPI, изображения | Интерфейс входа и обогащение веб-поиска | [код](https://github.com/aifalabsglobal/aimtutor_rag) |
| [18 · DeepTutor-MCP](integrations.md#18--deeptutor-mcp--полезный-адаптер-с-зависимостью-от-патча) | MCP, HTTP, встроенные инструменты Mastery | Проверка зависимости от PR #1785 | [код и патч](https://github.com/Suyutao/DeepTutor-MCP) |
| [19 · TecFancy](integrations.md#19--tecfancy--четыре-инструмента-вместо-копирования-приложения) | CLI, MCP, DSH, Claude Code, pi | Запустить учебный режим и сохранить конспект | [код](https://github.com/TecFancy/dsh-deeptutor) |
| [20 · DSH Study](integrations.md#20--dsh-study--как-знания-попадают-из-разговора-в-библиотеку) | Заметки, чат, пополнение базы, индексация | Конспект из длинного разговора через kb add | [код](https://github.com/hyyzero/dsh-deeptutor-study) |
| [21 · DeepTutor-Personalization](integrations.md#21--deeptutor-personalization--одна-книга-в-поиске-и-читалке) | Knowledge → Reading, версии, дубли | Повторный импорт без потери позиции | [код и тесты](https://github.com/SaMappp/DeepTutor-Personalization) |
| [22 · Reading Plugins](integrations.md#22--reading-plugins--действие-над-выделением-без-вызова-модели) | Reader, словарь, пропуск слова | Действие над выделением без LLM | [пример кода](https://github.com/evan188199-tech/deeptutor-reading-plugins) |
| [23 · ACP Bridge](integrations.md#23--acp-bridge--направление-связи-меняется) | Hermes, SSE, ACP | DeepTutor вызывает другого агента | [код](https://github.com/j75689/deeptutor_acp_bridge) |
| [24 · TutorFlow](integrations.md#24--tutorflow--новое-составное-действие-в-самом-движке) | Capability, Tool, StreamBus | Новое составное действие внутри движка | [код](https://github.com/henrywu829/TutorFlow) |
| [25 · DeepTutor Engine](integrations.md#2527--три-похожих-проекта-которые-легко-ошибочно-принять-за-внедрения) | Адаптер, engine.v1 | Ответы-заготовки, без исполнения урока | [каркас](https://github.com/xiao9-web/deeptutor-engine) |
| [26 · Backend System Design](integrations.md#2527--три-похожих-проекта-которые-легко-ошибочно-принять-за-внедрения) | Vercel, API, вопросы по курсу | Самостоятельная реализация похожего подхода | [аналог](https://github.com/ericzhoun/deeptutor-backend) |
| [27 · DeepTutor Claude Skill](integrations.md#2527--три-похожих-проекта-которые-легко-ошибочно-принять-за-внедрения) | Claude Code, граф, BM25 | Перенос метода, собственный поиск | [аналог](https://github.com/ndpvt-web/deeptutor-claude-skill) |
| [28 · Render Examples](field.md#2830--опубликованные-варианты-размещения) | Docker, веб, API, WebSocket, диск | Один сервис и постоянные данные | [шаблон](https://github.com/render-examples/DeepTutor-on-Render) |
| [29 · Two Workspaces](field.md#2830--опубликованные-варианты-размещения) | Railway, том, первый запуск | Проверка начальных условий перед стартом | [шаблон](https://github.com/two-workspaces/deeptutor) |
| [30 · HyperAI](field.md#2830--опубликованные-варианты-размещения) | Jupyter, GPU, vLLM | Демонстрация в подготовленном контейнере | [руководство](https://hyper.ai/en/news/50558) |
| [31 · Rs Blog](field.md#31--домашний-стенд-для-подготовки-по-химии) | Cambridge, учебник химии, Ollama, Tavily | Базовый поиск удался, ошибки в заданиях | [личный опыт](https://blog.sudormrf.tech/posts/deeptutor-deploy-zh/) |
| [32 · Домашний NAS](field.md#32--nas-с-подключёнными-моделями) | DeepSeek, BGE, SiliconFlow | Локальный сервер с внешней обработкой | [личный опыт](https://post.smzdm.com/p/a2qdo4nn/) |
| [33 · История #1973](field.md#33--попытка-учиться-по-нескольким-источникам) | Изучение биологии, источники, ожидание | Повторные остановки и пересмотр программы | [личный опыт](https://github.com/HKUDS/DeepTutor/issues/1973) |
| [34 · История #2848](field.md#34--урок-состоялся-но-результат-не-зафиксировался) | Mastery, LlamaIndex, оценка | Преподаватель согласен, прогресс остался 0/13 | [личный опыт](https://github.com/HKUDS/DeepTutor/issues/2848) |

## Как быстро искать

Большая часть предметных примеров опубликована на китайском. По этим словам можно найти соответствующий раздел в чужом проекте и связать его с терминами DeepTutor.

| Что ищем | В англоязычном проекте | В китайском проекте | Где смотреть |
| --- | --- | --- | --- |
| Сборка курса, программа, предпосылки | course, syllabus, learning path, prerequisite | 课程、学习路径、前置知识 | [YZU Math](materials.md), [AILearning](institutions.md) |
| Скан, учебник, оглавление | textbook, chapter, outline, OCR | 教材、课本、目录 | [Подготовка материалов](materials.md) |
| База знаний и фрагменты источника | knowledge base, RAG, retrieval, citation | 知识库、检索、引文 | [Поиск по лекции и коду](materials.md) |
| Карта понятий, дедупликация | knowledge graph, knowledge point, deduplication | 知识图谱、知识点、去重 | [Граф учебного центра](institutions.md) |
| Экзамен, задания прошлых лет | exam preparation, past paper, question bank | 备考、真题、题库 | [HKDSE и KET/PET](assessment.md) |
| Проверка, оценка, работа над ошибками | assessment, grading, rubric, wrong answers | 测评、判卷、批改、错题本 | [Проверка работ](assessment.md) |
| Навык, практика и повторение | mastery, practice, spaced repetition, recall | 掌握、练习、间隔复习 | [Review MCP](assessment.md), [Kids Study Desk](institutions.md) |
| Голосовой диалог, прерывание | voice, speech, real-time, barge-in, transcript | 实时语音、打断、字幕 | [Kaixin и FSOTM](clients.md) |
| Восстановление хода и связь с устройством | reconnect, resume, active turn | 重连、恢复、任务接续 | [Мобильный клиент](clients.md) |
| Профиль, память и прогресс | learner profile, memory, progress | 学情、画像、记忆、进度 | [CaiWen](institutions.md), [исследования](research.md) |
| Филиалы, доступ, расходы | multi-tenant, role, billing, budget | 多租户、校区、权限、计费、预算 | [Организации](institutions.md) |
| Самостоятельное размещение | self-hosted, deployment, persistent volume | 本地部署、持久化 | [Практика запуска](field.md) |

В справочнике работают названия проектов, русские термины, номера обсуждений и точные имена инструментов. В репозитории можно ограничить поиск этим исследованием.

```sh
python3 KnowledgeBase/deeptutor/find.py --scope cases HKDSE
python3 KnowledgeBase/deeptutor/find.py --scope cases голос
python3 KnowledgeBase/deeptutor/find.py --scope cases pgvector
python3 KnowledgeBase/deeptutor/find.py --scope cases "1785"
python3 KnowledgeBase/deeptutor/find.py --scope cases "0/13"
```

Чтобы найти реализацию встроенного действия, перейти к [106 инструментам](../catalog/tools.md), [режимам](../catalog/runtime.md) или [API](../catalog/http.md). Название из внешней разработки может отсутствовать в этих списках.

## Как собирали и проверяли

- Объект исследования — [HKUDS/DeepTutor](https://github.com/HKUDS/DeepTutor) и работы с проверяемой связью с ним. Контрольная локальная версия — [1.7.7, 37d9d984](../evidence.md). Каждая производная разработка имеет собственный срез. Более старый форк может решать проблему, закрытую впоследствии в основном проекте.
- Начали с [сайта проекта](https://deeptutor.info/), [Cookbook](https://deeptutor.info/manual/), [EduHub](https://deeptutor.info/eduhub/), [продуктовой документации](https://deeptutor.studio/home/studio) и [публикации авторов](https://arxiv.org/abs/2604.26962). Дополнительно просмотрены названия 12 цитирующих работ из выдачи OpenAlex на дату сбора. При содержательной связи проверялось, какой движок или набор данных использовали.
- Веб-поиск по названиям, учебным задачам, локальному развёртыванию и образовательным учреждениям дополнили русскими, китайскими, английскими, японскими и корейскими запросами. Искали, в частности, `基于 DeepTutor`, `二次开发`, `教材`, `真题`, `部署`, `fork`, `self-hosted`, `Mastery Path`. Одноимённые системы, пересказы релизов и неизменённые копии не засчитывали как доказательство внедрения.
- Семь выборок GitHub по имени, описанию, упоминанию в README и форкам дали после устранения повторов 474 имени репозиториев. Поиск в трекере по рассказам об использовании, учащимся, материалам, книгам, размещению и голосу дал 254 уникальных номера обсуждений и PR. Эти числа характеризуют объём исходной выдачи для отбора. Вручную разбирали релевантные первичные материалы. Примеры повторного поиска — [README](https://github.com/search?q=%22HKUDS%2FDeepTutor%22+in%3Areadme&type=repositories), [форки](https://github.com/HKUDS/DeepTutor/forks), [обсуждения Mastery](https://github.com/HKUDS/DeepTutor/issues?q=is%3Aissue+%22Mastery+Path%22). Результаты поиска меняются.
- Для проектов сопоставляли описание с деревом файлов. Выборочно проверяли обработчики, схемы, тесты, отчёты, условия сборки и выходные материалы. Когда доступно, в ссылках на файлы закреплён идентификатор ревизии. Для личных отчётов различали наблюдение, возможную причину и будущий регрессионный тест. Несколько сообщений одного автора по одному опыту объединены.
- Самостоятельно сверены состав открытого курса, показатели из опубликованного JSON, определение метрик проверки работ и наличие спорных маршрутов в нашей версии. Проверены пути в деревьях 28 внешних репозиториев. У 37 ссылок вне GitHub получен ответ HTTP 200, что говорит об их доступности на момент сверки. Сторонние сборки не запускались, закрытые репозитории и частные сообщества не исследовались. Заявления о числе пользователей, производственной готовности и результатах длительного обучения без проверяемого первичного материала не принимались.

При обновлении начать с [источников по версии](../evidence.md), статуса [PR #1785](https://github.com/HKUDS/DeepTutor/pull/1785), [запроса данных эксперимента](https://github.com/HKUDS/DeepTutor/issues/1916) и отчётов о проверках. Старые наблюдения полезно сохранять вместе с версией, даже если поведение изменилось.
