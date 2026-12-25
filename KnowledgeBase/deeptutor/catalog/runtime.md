---
type: reference
title: "DeepTutor · Модули, режимы и циклы"
description: "25 модулей, 11 режимов хода, 15 расширений цикла и 4 службы из манифестов. Для команд и вызовов см. [интерфейсы](interfaces.md) и [инструменты](tools.md)."
sources:
  - https://github.com/HKUDS/DeepTutor/tree/37d9d984/deeptutor/modules/manifests
---

# Модули, режимы и циклы

[Справочник DeepTutor](../index.md) · [Как читать и обновлять](../evidence.md) · 1.7.7 · `37d9d984`

25 модулей, 11 режимов хода, 15 расширений цикла и 4 службы из манифестов. Для команд и вызовов см. [интерфейсы](interfaces.md) и [инструменты](tools.md).

## Модули установки

Первая ссылка в каждой строке открывает манифест с составом пакета. Зависимости взяты из `requires` и `optional`. Исполняемые программы перечислены, если их объявляет сам модуль. Состояние своей установки проверяют через `deeptutor module list`.

| Модуль | Задача | Необходимы | Дополняют | Программы |
| --- | --- | --- | --- | --- |
| [`audio-overview`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/audio-overview.json) | Аудиообзор источников | `knowledge` | `co-writer` | — |
| [`books`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/books.json) | Создание и чтение учебников | `knowledge`, `parsing`, `questions`, `visualize`, `mastery` | `notebook`, `renderer-manim` | — |
| [`calendar`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/calendar.json) | Календарь и задания по расписанию | — | `mastery`, `partners` | — |
| [`co-writer`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/co-writer.json) | Редактор документов и заметок | `knowledge` | — | — |
| [`core`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/core.json) | Беседа, базовые инструменты и уточнения | — | — | — |
| [`knowledge`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/knowledge.json) | Базы знаний, поиск и внешние источники | `parsing` | `memory` | — |
| [`mastery`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/mastery.json) | Индивидуальный учебный путь | `knowledge` | `books`, `notebook`, `co-writer`, `reading` | — |
| [`memory`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/memory.json) | Долговременная память | — | — | — |
| [`notebook`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/notebook.json) | Блокноты и избранное | — | — | — |
| [`parser-docling`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/parser-docling.json) | Разбор документов Docling | `parsing` | — | — |
| [`parser-liteparse`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/parser-liteparse.json) | Разбор документов LiteParse | `parsing` | — | — |
| [`parser-markitdown`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/parser-markitdown.json) | Преобразование в Markdown | `parsing` | — | — |
| [`parser-pymupdf4llm`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/parser-pymupdf4llm.json) | Разбор PDF в PyMuPDF4LLM | `parsing` | — | — |
| [`parsing`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/parsing.json) | Общая служба парсинга | — | — | — |
| [`partners`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/partners.json) | Партнёры и групповые беседы | `memory` | `calendar`, `knowledge` | — |
| [`providers`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/providers.json) | Поставщики моделей | — | — | — |
| [`questions`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/questions.json) | Банк вопросов и упражнения | `parsing` | `knowledge` | — |
| [`reading`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/reading.json) | Погружённое чтение, видео и речь | `knowledge`, `parsing`, `mastery`, `notebook` | — | — |
| [`renderer-manim`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/renderer-manim.json) | Математические анимации | — | — | `ffmpeg`, `latex`, `dvisvgm` |
| [`research`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/research.json) | Исследования и научный поиск | — | `knowledge` | — |
| [`server`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/server.json) | Сервер, API, пользовательские настройки | — | — | — |
| [`solve`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/solve.json) | Пошаговое решение | — | — | — |
| [`video-lesson`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/video-lesson.json) | Создание видеоуроков | — | — | `node`, `npm` |
| [`visualize`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/visualize.json) | Визуализации | — | `renderer-manim` | — |
| [`web`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/web.json) | Браузерный интерфейс | `server` | — | — |

## Режимы хода и псевдонимы CLI

Этапы и возможные инструменты перечислены в манифестах. В конкретном сеансе доступ и фактическая последовательность вызовов зависят от контекста.

### ask_questions

Запрос уточнений у пользователя. Модуль [`core`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/core.json) · [`AskQuestionsCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/ask_questions/capability.py#L17) · [`AskQuestionsRequestConfig`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/runtime/request_contracts.py#L19).

- CLI — `ask`
- Этапы — `responding`
- Объявлены инструменты — `ask_user`

### audio_overview

Аудиообзор источников. Модуль [`audio-overview`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/audio-overview.json) · [`AudioOverviewCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/audio_overview/capability.py#L21) · [`AudioOverviewRequestConfig`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/audio_overview/request_config.py#L8).

- CLI — `audio-overview`, `overview`
- Этапы — `retrieving`, `script_writing`, `voice_generation`, `publishing`
- Объявлены инструменты — `rag`

### chat

Общий диалог. Модуль [`core`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/core.json) · [`ChatCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/chat/capability.py#L12) · [`ChatRequestConfig`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/runtime/request_contracts.py#L15).

- CLI — `chat`
- Этапы — `exploring`, `responding`
- Объявлены инструменты — `brainstorm`, `web_search`, `paper_search`, `zotero_search`, `reason`, `geogebra_analysis`, `imagegen`, `videogen`

### deep_question

Банк вопросов и упражнения. Модуль [`questions`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/questions.json) · [`DeepQuestionCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/question/capability.py#L29) · [`DeepQuestionRequestConfig`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/runtime/request_contracts.py#L39).

- CLI — `quiz`
- Этапы — `ideation`, `generation`
- Объявлены инструменты — `rag`, `web_search`, `exec`

### deep_research

Исследования и научный поиск. Модуль [`research`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/research.json) · [`DeepResearchCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/research/capability.py#L37) · [`DeepResearchRequestConfig`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/research/request_config.py#L25).

- CLI — `research`
- Этапы — `rephrasing`, `decomposing`, `researching`, `reporting`
- Объявлены инструменты — `rag`, `web_search`, `paper_search`, `preprint`, `research_audit`, `research_lit`, `exec`

### deep_solve

Пошаговое решение. Модуль [`solve`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/solve.json) · [`DeepSolveCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/solve/capability.py#L62) · [`DeepSolveRequestConfig`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/runtime/request_contracts.py#L23).

- CLI — `solve`
- Этапы — `responding`
- Объявлены инструменты — `solve_plan`, `solve_finish_step`, `solve_replan`, `rag`, `exec`, `geogebra_analysis`, `reason`

### immersive_reading

Погружённое чтение, видео и речь. Модуль [`reading`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/reading.json) · [`ImmersiveReadingCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/reading/mode.py#L41) · [`ImmersiveReadingRequestConfig`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/runtime/request_contracts.py#L31).

- CLI — `reading`, `read`
- Этапы — `responding`
- Объявлены инструменты — `reading_list_tabs`, `reading_switch_tab`, `material_outline`, `search_material`, `read_material`, `view_figure`, `reader_goto`, `reader_annotate`, `web_search`, `exec`, `reason`

### mastery_path

Индивидуальный учебный путь. Модуль [`mastery`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/mastery.json) · [`MasteryPathCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/capability.py#L56) · [`MasteryPathRequestConfig`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/runtime/request_contracts.py#L27).

- CLI — `mastery`
- Этапы — `responding`
- Объявлены инструменты — `mastery_record`, `mastery_prepare_lesson`, `mastery_status`, `mastery_quiz`, `mastery_note_explained`, `mastery_grade`, `mastery_skip_question`, `mastery_repair_question`, `mastery_defer_objective`, `mastery_assess`, `mastery_build`, `mastery_mode`, `mastery_profile`, `mastery_revise`, `mastery_paths`, `mastery_switch`, `mastery_leave`, `rag`, `read_source`, `ask_user`

### math_animator

Математические анимации. Модуль [`renderer-manim`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/renderer-manim.json) · [`MathAnimatorCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/math_animator/capability.py#L20) · [`MathAnimatorRequestConfig`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/math_animator/request_config.py#L10).

- CLI — `animate`
- Этапы — `concept_analysis`, `concept_design`, `code_generation`, `code_retry`, `summary`, `render_output`
- Объявлены инструменты — —

### video_lesson

Создание видеоуроков. Модуль [`video-lesson`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/video-lesson.json) · [`VideoLessonCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/video_lesson/capability.py#L25) · [`VideoLessonRequestConfig`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/runtime/request_contracts.py#L35).

- CLI — `lesson`
- Этапы — `code_generation`, `render_check`, `render_output`
- Объявлены инструменты — —

### visualize

Визуализации. Модуль [`visualize`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/manifests/visualize.json) · [`VisualizeCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/visualize/capability.py#L90) · [`VisualizeRequestConfig`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/runtime/request_contracts.py#L57).

- CLI — `visualize`, `viz`
- Этапы — `analyzing`, `generating`, `reviewing`, `concept_analysis`, `concept_design`, `code_generation`, `code_retry`, `summary`, `render_output`
- Объявлены инструменты — `submit_visualization`

## Расширения цикла

Подключаются по условиям внутри хода. Название в этом списке само по себе не даёт отдельную команду запуска.

| Расширение | Модуль | Класс |
| --- | --- | --- |
| `ask_questions` | core | [`AskQuestionsLoopCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/ask_questions/loop.py#L12) |
| `creator` | core | [`CreatorCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/creator/capability.py#L26) |
| `explore_context` | core | [`ExploreContextCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/explore_context/capability.py#L82) |
| `ima` | knowledge | [`ImaCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/ima/capability.py#L39) |
| `immersive_reading` | reading | [`ReadingCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/reading/capability.py#L112) |
| `marginnote4` | knowledge | [`MarginNoteCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/marginnote4/capability.py#L28) |
| `mastery` | mastery | [`MasteryLoopCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/loop.py#L49) |
| `notes` | co-writer | [`NotesCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/notes/capability.py#L71) |
| `obsidian` | knowledge | [`ObsidianCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/obsidian/capability.py#L25) |
| `partner_authoring` | partners | [`PartnerAuthoringCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/partner_authoring/capability.py#L18) |
| `partner_group` | partners | [`PartnerGroupCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/partner_group/capability.py#L18) |
| `setup` | core | [`SetupCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/setup/capability.py#L68) |
| `solve` | solve | [`SolveLoopCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/solve/loop.py#L22) |
| `subagent` | core | [`SubagentCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/subagent/capability.py#L32) |
| `visualization_generation` | visualize | [`VisualizationLoopCapability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/visualizers/loop_capability.py#L18) |

## Фоновые службы модулей

| Служба | Модуль | Вход |
| --- | --- | --- |
| `cron` | calendar | [`start_cron`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/cron/module_service.py#L4) |
| `github_sync` | knowledge | [`start_github_sync`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/knowledge/module_service.py#L4) |
| `web_source_sync` | knowledge | [`start_web_source_sync`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/knowledge/module_service.py#L16) |
| `partners` | partners | [`start_partners`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/partners/module_service.py#L4) |
