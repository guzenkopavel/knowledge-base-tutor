---
type: reference
title: "DeepTutor · DeepTutor — справочник возможностей"
description: "Открывайте по задаче пользователя, названию функции или адресу API. Срез DeepTutor 1.7.7, ревизия 37d9d984. Обновлено 25 декабря 2026 года."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/__version__.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/ARCHITECTURE.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/TOOLS_AND_CAPABILITIES.md
---

# DeepTutor — справочник возможностей

Открывайте по задаче пользователя, названию функции или адресу API. Срез DeepTutor 1.7.7, ревизия 37d9d984. Обновлено 25 декабря 2026 года.

**Быстрый вход** · [Все 106 инструментов с параметрами](catalog/tools.md) · [Режимы и модули](catalog/runtime.md) · [HTTP](catalog/http.md) · [WebSocket, SDK и CLI](catalog/interfaces.md) · [Проверки и ограничения](evidence.md)

**[Проекты и опыт внедрения](cases/index.md)** · 34 разбора с первоисточниками. [Как формируют материалы](cases/materials.md) · [Кто ведёт диалог](cases/clients.md) · [Что измерено](cases/research.md) · [Применение в Persea](cases/persea.md)

Основной справочник описывает версию 1.7.7. Внешние разработки и облачные продукты разобраны отдельно в разделе внедрений. Выбранное направление интеграции находится в [исследовании Persea](../discovery/persea-deeptutor-first.md). Справочник не меняет согласованные контракты.

## Найти по задаче

| Что хочу сделать | Где читать | Слова и ID для поиска |
| --- | --- | --- |
| Создать курс из запроса, истории, книги или ошибок | [Автоматическое составление программы](authoring.md) | TopicSourceKind, topics/draft, generate-from-reading, import-from-book |
| Провести урок, выбрать следующий шаг, вернуть вопрос | [Учебный путь](mastery.md) | Mastery Path, outline, study, review, next_objective, resume |
| Оценить навык, подсказку, самостоятельность, повторение | [Скоринг и интервалы](assessment.md) | mastery_grade, independent, repair, scheduler, retention |
| Сформировать тест, импортировать вопросы из Excel, повторить ошибки | [Тренировка и банк](practice.md) | Quiz, mimic, Question Notebook, Practice, XLSX |
| Назначить материал школьнику, дать родителю отчёт | [Школьный аккаунт](school.md) | learner, guardian, grade_level, curriculum, restrictions |
| Загрузить PDF, обработать скан, синхронизировать GitHub и сайты | [Парсинг и базы](knowledge.md) | OCR, MinerU, Docling, web-source, indexing |
| Подобрать поисковый движок, проверить страницу и рисунок | [Девять вариантов поиска](retrieval.md) | RAG, BM25, PageIndex, LightRAG, GraphRAG, Kiwix |
| Сгенерировать учебник, оценить стоимость, пересобрать страницу | [Book Engine](books.md) | Spine, compile, block, quiz, estimate-basis |
| Читать EPUB или статью, смотреть YouTube, переводить и обсуждать по времени | [Совместное чтение и видео](reading.md) | Immersive Reading, Watching, Bilibili, transcript, timestamp |
| Собрать конспект, избранное, редактировать документ | [Библиотека и тетрадь](workspace.md) | Co-Writer, Dito, Favorites, Notebook, Workspace |
| Исследовать тему, найти публикации, разобрать задачу по фото | [Научный поиск и решение](research.md) | Deep Research, arXiv, Zotero, Vision Solver, GeoGebra |
| Сделать аудио, озвучить ответ, распознать речь, создать анимацию и видеоурок | [Медиа и голос](media.md) | TTS, STT, Audio Overview, Manim, Remotion, visualizer, аватар |
| Понять, как AI-преподаватель ведёт беседу и выбирает действия | [Цикл реплики](dialogue.md) | agent loop, Little Tutor, ask_questions, tools |
| Настроить личность, память и язык | [Контекст ученика и учителя](memory.md) | Memory, L1, L2, L3, Learning Journal, persona, teacher |
| Дать задание на дом, выделить время, запланировать фоновую работу | [Календарь, доска и автоматизация](planning.md) | calendar, reminder, cron, Kanban, task-board |
| Подключить эксперта, группу, мессенджер или внешний агент | [Партнёры и каналы](partners.md) | Partner, handoff, subagent, debate, Telegram, ACP |
| Добавить методику, приложение, новый инструмент или режим | [Расширения](extensions.md) | Skill, EduHub, MCP, CLI Apps, Plugin |
| Подключить свой чат и голос, восстановить соединение | [Интеграция](interfaces.md) | REST, WS, start_turn, subscribe_turn, Python SDK |
| Развернуть сервис, подключить модели, найти хранилище | [Установка, данные и администрирование](operations.md) | SQLite, Docker, Desktop, multi-user, grants, provider, storage |
| Сверить версию, охват и результаты проб | [Методика исследования](evidence.md) | версии, зависимости, готовность, проверка |

## Если известно точное имя

| Указатель | Что внутри |
| --- | --- |
| [Состав движка](catalog/runtime.md) | 25 модулей, 11 режимов выполнения хода, 15 расширений цикла, псевдонимы, этапы и зависимости |
| [Словарь инструментов](catalog/tools.md) | 106 имён, русское назначение, параметры и переход к реализации |
| [HTTP по разделам](catalog/http.md) | 752 операции в OpenAPI и 3 вне схемы. Метод, путь, обработчик и тип тела |
| [Интерфейсы выполнения](catalog/interfaces.md) | 9 WebSocket, команды, события и ошибки, 22 элемента фасада Python, 75 команд CLI с псевдонимами |
| [Провайдеры и форматы](catalog/providers.md) | 53 конфигурации LLM, 21 провайдер поиска, парсеры, расширения файлов, медиа, 16 каналов и готовность модулей |
| [Каталоги расширений](catalog/extensions.md) | Встроенные навыки, 90 карточек EduHub, 46 MCP, 101 CLI App |
| [Страницы и руководства](catalog/ui.md) | 63 файла страниц Next.js и указатель англоязычных руководств по этой ревизии |

## Поиск в репозитории

[Локальный поиск](find.py) работает на Python 3 без сети и сторонних зависимостей. Запускайте из корня репозитория. Поиск учитывает заголовки разделов и фрагменты слов. Чтобы охватить разные окончания, укажите общую часть слова. Результат содержит путь относительно этой папки, номер строки и выдержку.

```sh
python3 KnowledgeBase/deeptutor/find.py "повторен"
python3 KnowledgeBase/deeptutor/find.py "профил" "ученик"
python3 KnowledgeBase/deeptutor/find.py mastery_quiz
python3 KnowledgeBase/deeptutor/find.py --scope catalog/http /api/voice
python3 KnowledgeBase/deeptutor/find.py --scope cases HKDSE
```

Для поиска в редакторе достаточно ограничить область каталогом `KnowledgeBase/deeptutor`. По англоязычным ID найдутся и описание задачи, и исходная точка подключения. Название в каталоге указывает на наличие в срезе. Работу с конкретным аккаунтом и установленными зависимостями проверяйте отдельно.

## Исходники и руководство

[deeptutor/__version__.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/__version__.py) · [docs-for-dev/ARCHITECTURE.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/ARCHITECTURE.md) · [docs-for-dev/TOOLS_AND_CAPABILITIES.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/TOOLS_AND_CAPABILITIES.md)
