---
type: reference
title: "DeepTutor · Встроенные инструменты модели"
description: "106 имён, сгруппированных по модулю. Поля верхнего уровня взяты из итоговой схемы get_definition().to_openai_schema(), включая raw_parameters. Звёздочкой отмечены обязательные поля определения, дополнительные условия зависят от действия. Условия подключения см. в разделе [беседа](../dialogue.md). Внешние инструменты MCP, динамические плагины и сами [режимы](runtime.md) считаются отдельно."
sources:
  - https://github.com/HKUDS/DeepTutor/tree/37d9d984/deeptutor/modules/manifests
---

# Встроенные инструменты модели

[Справочник DeepTutor](../index.md) · [Как читать и обновлять](../evidence.md) · 1.7.7 · `37d9d984`

106 имён, сгруппированных по модулю. Поля верхнего уровня взяты из итоговой схемы get_definition().to_openai_schema(), включая raw_parameters. Звёздочкой отмечены обязательные поля определения, дополнительные условия зависят от действия. Условия подключения см. в разделе [беседа](../dialogue.md). Внешние инструменты MCP, динамические плагины и сами [режимы](runtime.md) считаются отдельно.

## Устаревшие и альтернативные имена

В [TOOL_ALIASES](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py) встречаются `pdf` для `read_source` и `rag_hybrid`, `rag_naive`, `rag_search` для `rag`. Они не посчитаны повторно.

## Создание и чтение учебников · books

| Имя | Что даёт | Параметры | Реализация |
| --- | --- | --- | --- |
| `propose_book_edit` | Предложить правку учебника для проверки | `action*`, `title*`, `body*`, `position` | [`ProposeBookEditTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/authoring_tool.py#L19) |

## Календарь и задания по расписанию · calendar

| Имя | Что даёт | Параметры | Реализация |
| --- | --- | --- | --- |
| `cron` | Управлять запланированными задачами и расписанием | `action*`, `message`, `name`, `at`, `every_seconds`, `cron_expr`, `tz`, `delete_after_run`, `job_id` | [`CronTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L2441) |

## Редактор документов и заметок · co-writer

| Имя | Что даёт | Параметры | Реализация |
| --- | --- | --- | --- |
| `note_read` | Прочитать документ редактора | `block_id` | [`NoteReadTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/notes/tools.py#L9) |
| `note_suggest` | Предложить изменение документа в Co-Writer | `operation*`, `block_id`, `markdown`, `blocks`, `explanation` | [`NoteSuggestTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/notes/tools.py#L67) |
| `search_notes` | Найти записи по содержанию | `query`, `page_id` | [`SearchNotesTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/notes/tools.py#L172) |
| `write_note` | Записать заметку | `title*`, `content*` | [`WriteNoteTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/notes/tools.py#L141) |

## Беседа, базовые инструменты и уточнения · core

| Имя | Что даёт | Параметры | Реализация |
| --- | --- | --- | --- |
| `apply_setting` | Применить поддерживаемую настройку | `key*`, `value*` | [`ApplySettingTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/setup/tools.py#L161) |
| `ask_user` | Запросить уточнение у пользователя | `questions*`, `intro` | [`AskUserTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L2061) |
| `brainstorm` | Развить идеи и рассмотреть разные направления | `topic*`, `context` | [`BrainstormTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L47) |
| `call_tool` | Вызвать доступный отложенный инструмент | `name*`, `arguments*` | [`CallToolTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L2361) |
| `consult_subagent` | Обратиться к подключённому агенту | `question*` | [`ConsultSubagentTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/subagent/tools.py#L43) |
| `exec` | Выполнить команду в разрешённой среде | `code*`, `language`, `stdin`, `timeout` | [`ExecTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/exec_tool.py#L37) |
| `geogebra_analysis` | Разобрать конструкцию GeoGebra | `question*`, `image_base64` | [`GeoGebraAnalysisTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L1156) |
| `github` | Получить сведения из GitHub | `query_type*`, `target*` | [`GithubTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L1996) |
| `imagegen` | Сгенерировать изображение | `prompt*`, `size`, `n` | [`ImagegenTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/media_gen_tool.py#L135) |
| `inspect_setup` | Проверить состояние конфигурации | `area` | [`InspectSetupTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/setup/tools.py#L66) |
| `learning_status` | Прочитать состояние учебного журнала | — | [`LearningStatusTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/learning_journal_tools.py#L16) |
| `learning_update` | Обновить журнал учёбы | `op*`, `topic`, `why`, `level`, `summary`, `next_focus`, `title`, `insight` | [`LearningUpdateTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/learning_journal_tools.py#L47) |
| `load_tools` | Подгрузить определения отложенных инструментов | `names*` | [`LoadToolsTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L2281) |
| `propose_creation` | Предложить создание навыка или персоны | `name*`, `description*`, `content*`, `tags`, `references` | [`ProposeCreationTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/creator/tools.py#L14) |
| `read_skill` | Получить инструкции выбранного навыка | `name*`, `file` | [`ReadSkillTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L2187) |
| `read_source` | Прочитать выбранное основание ответа или фрагмент источника | `source_id*`, `offset` | [`ReadSourceTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L1290) |
| `reason` | Провести дополнительное рассуждение по подзадаче | `query*`, `context` | [`ReasonTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L897) |
| `request_credential` | Запросить реквизиты через специальный ввод | `service*`, `reason` | [`RequestCredentialTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/setup/tools.py#L213) |
| `run_setup_job` | Запустить доступную операцию настройки | `action*`, `engine*` | [`RunSetupJobTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/setup/tools.py#L273) |
| `videogen` | Сгенерировать видеоклип через провайдера | `prompt*`, `aspect_ratio`, `duration` | [`VideogenTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/media_gen_tool.py#L220) |
| `web_fetch` | Получить содержимое конкретной веб-страницы | `url*`, `max_chars` | [`WebFetchTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L1530) |
| `web_search` | Найти страницы в интернете | `query*` | [`WebSearchTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L858) |
| `workspace_export` | Экспортировать результат в рабочую область | `source_path*`, `destination_path*`, `reason*`, `overwrite` | [`WorkspaceExportTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/workspace.py#L219) |
| `workspace_list` | Перечислить ресурсы рабочей области | `path`, `depth`, `limit` | [`WorkspaceListTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/workspace.py#L25) |
| `workspace_present` | Показать ресурс ученику | `items*` | [`WorkspacePresentTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/workspace.py#L156) |
| `workspace_read` | Прочитать файл из рабочей области | `path*`, `offset`, `limit` | [`WorkspaceReadTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/workspace.py#L73) |
| `workspace_search` | Искать внутри рабочей области | `query*`, `path`, `limit` | [`WorkspaceSearchTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/workspace.py#L116) |
| `zotero_search` | Найти публикацию в библиотеке Zotero | `query*`, `user_id*`, `api_key`, `max_results` | [`ZoteroSearchToolWrapper`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L1025) |

## Базы знаний, поиск и внешние источники · knowledge

| Имя | Что даёт | Параметры | Реализация |
| --- | --- | --- | --- |
| `ima_add_url` | Добавить источник по ссылке в IMA | `urls*`, `kb_name`, `folder_id` | [`ImaAddUrlTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/ima/tools.py#L298) |
| `ima_list` | Перечислить ресурсы IMA | `kb_name`, `folder_id`, `limit`, `cursor` | [`ImaListTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/ima/tools.py#L119) |
| `ima_note_search` | Найти заметку IMA | `query`, `in_content`, `sort`, `limit`, `kb_name` | [`ImaNoteSearchTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/ima/tools.py#L232) |
| `ima_read` | Прочитать ресурс IMA | `media_id*`, `kb_name` | [`ImaReadTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/ima/tools.py#L184) |
| `ima_write_note` | Написать заметку в IMA | `content*`, `note_id`, `notebook_id`, `kb_name` | [`ImaWriteNoteTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/ima/tools.py#L354) |
| `kb_files` | Найти файлы базы и их идентификаторы | `kb_name*`, `pattern`, `limit` | [`KbFilesTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L679) |
| `marginnote_cards` | Получить карточки MarginNote | `limit` | [`MarginNoteCardsTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/marginnote4/tools.py#L291) |
| `marginnote_documents` | Перечислить документы MarginNote | — | [`MarginNoteDocumentsTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/marginnote4/tools.py#L217) |
| `marginnote_links` | Прочитать связи MarginNote | `object_id*` | [`MarginNoteLinksTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/marginnote4/tools.py#L236) |
| `marginnote_list` | Перечислить доступные ресурсы MarginNote | `object_type`, `document_id`, `limit` | [`MarginNoteListTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/marginnote4/tools.py#L175) |
| `marginnote_read` | Получить содержимое записи MarginNote | `object_id*` | [`MarginNoteReadTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/marginnote4/tools.py#L144) |
| `marginnote_search` | Искать в MarginNote | `query*`, `object_type`, `limit` | [`MarginNoteSearchTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/marginnote4/tools.py#L98) |
| `marginnote_tags` | Перечислить метки MarginNote | `limit` | [`MarginNoteTagsTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/marginnote4/tools.py#L265) |
| `obsidian_append` | Дописать в существующую заметку | `note*`, `content*` | [`ObsidianAppendTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/obsidian/tools.py#L323) |
| `obsidian_backlinks` | Найти входящие ссылки на заметку | `note*` | [`ObsidianBacklinksTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/obsidian/tools.py#L200) |
| `obsidian_create_note` | Создать заметку в Obsidian | `path*`, `content*`, `properties` | [`ObsidianCreateNoteTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/obsidian/tools.py#L274) |
| `obsidian_links` | Получить исходящие связи | `note*` | [`ObsidianLinksTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/obsidian/tools.py#L224) |
| `obsidian_list` | Перечислить заметки и папки | `folder`, `limit` | [`ObsidianListTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/obsidian/tools.py#L167) |
| `obsidian_read` | Прочитать заметку Obsidian | `note*` | [`ObsidianReadTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/obsidian/tools.py#L140) |
| `obsidian_search` | Искать по хранилищу Obsidian | `query*`, `limit` | [`ObsidianSearchTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/obsidian/tools.py#L108) |
| `obsidian_set_property` | Изменить свойство заметки | `note*`, `key*`, `value*` | [`ObsidianSetPropertyTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/obsidian/tools.py#L347) |
| `obsidian_tags` | Найти теги хранилища | `limit` | [`ObsidianTagsTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/obsidian/tools.py#L247) |
| `rag` | Найти релевантные фрагменты в базе знаний | `query*`, `kb_name*`, `source_path`, `asset_id`, `figure`, `page`, `region`, `source_hash`, `presentation` | [`RAGTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L274) |

## Индивидуальный учебный путь · mastery

| Имя | Что даёт | Параметры | Реализация |
| --- | --- | --- | --- |
| `mastery_assess` | Качественно оценить объяснение или решение по цели | `knowledge_point_id*`, `passed`, `feedback` | [`MasteryAssessTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py#L2308) |
| `mastery_build` | Построить структуру пути | `modules*`, `path_name`, `mode` | [`MasteryBuildTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py#L2807) |
| `mastery_defer_objective` | Отложить учебную цель | `knowledge_point_id`, `reason` | [`MasteryDeferObjectiveTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py#L2739) |
| `mastery_grade` | Проверить ответ на зарегистрированный вопрос | `answer`, `supplements_previous_answer`, `answers`, `question_id` | [`MasteryGradeTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py#L1904) |
| `mastery_leave` | Выйти из режима маршрута | — | [`MasteryLeaveTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py#L3729) |
| `mastery_mode` | Сменить режим занятия | `mode*`, `reason` | [`MasteryModeTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py#L2965) |
| `mastery_new_session` | Создать беседу на том же пути | `path_id*`, `opening_message`, `module`, `reason` | [`MasteryNewSessionTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/mastery_nav.py#L405) |
| `mastery_note_explained` | Зафиксировать состоявшееся объяснение | `knowledge_point_id*`, `summary*`, `explanation_quote*` | [`MasteryNoteExplainedTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py#L1055) |
| `mastery_open_session` | Открыть существующую беседу | `path_id*`, `session_id*`, `opening_message`, `module`, `reason` | [`MasteryOpenSessionTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/mastery_nav.py#L306) |
| `mastery_paths` | Перечислить доступные маршруты | — | [`MasteryPathsTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py#L3625) |
| `mastery_prepare_lesson` | Подобрать основания и материалы для урока | `knowledge_point_id*`, `focus`, `refresh` | [`MasteryPrepareLessonTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py#L4318) |
| `mastery_profile` | Работать с предпочтениями и наблюдениями о ходе обучения | `prior_knowledge`, `target_level`, `time_budget`, `preferences`, `teaching_strategy`, `notes`, `teaching_updates`, `expected_revision`, `clear_fields`, `clear_request` | [`MasteryProfileTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py#L3059) |
| `mastery_quiz` | Зарегистрировать карточку вопроса или вернуться к открытой | `visual`, `knowledge_point_id`, `question`, `expected_answer`, `question_type`, `options`, `explanation`, `difficulty`, `completes_question_id`, `questions`, `pending_action`, `resume_question_id`, `replace_question_id`, `replacement_request` | [`MasteryQuizTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py#L1273) |
| `mastery_record` | Прочитать завершённые проверки пути с пагинацией | `expected_revision`, `knowledge_point_id`, `limit`, `offset`, `record_id`, `field`, `text_offset` | [`MasteryRecordTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/record_tool.py#L40) |
| `mastery_repair_question` | Исправить или аннулировать дефектный вопрос | `action*`, `reason*`, `question_id`, `expected_answer` | [`MasteryRepairQuestionTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py#L2620) |
| `mastery_revise` | Изменить состав и порядок целей | `action`, `preview_id`, `module_order`, `module_id`, `rewrite`, `add`, `remove`, `modules` | [`MasteryReviseTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py#L3285) |
| `mastery_sessions` | Перечислить беседы по теме | `path_id*` | [`MasterySessionsTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/mastery_nav.py#L255) |
| `mastery_skip_question` | Пропустить вопрос | — | [`MasterySkipQuestionTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py#L2572) |
| `mastery_status` | Получить прогресс, открытый вопрос и рекомендуемую цель | `include_teaching_history` | [`MasteryStatusTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py#L872) |
| `mastery_switch` | Перейти на другой путь | `path_id*` | [`MasterySwitchTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/mastery/tools.py#L3666) |
| `mastery_topics` | Найти учебные темы | `query` | [`MasteryTopicsTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/mastery_nav.py#L206) |

## Долговременная память · memory

| Имя | Что даёт | Параметры | Реализация |
| --- | --- | --- | --- |
| `read_memory` | Прочитать доступную память | — | [`ReadMemoryTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L1394) |
| `write_memory` | Записать сведения в память | `op*`, `text*`, `target_id`, `reason` | [`WriteMemoryTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L1424) |

## Блокноты и избранное · notebook

| Имя | Что даёт | Параметры | Реализация |
| --- | --- | --- | --- |
| `list_favorites` | Найти избранное | `notebook_id`, `record_id`, `offset` | [`ListFavoritesTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L1644) |
| `list_notebook` | Перечислить содержание блокнота | `notebook_id` | [`ListNotebookTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L1594) |
| `save_favorite` | Сохранить в избранное | `mode*`, `notebook_id*`, `record_id`, `title`, `content`, `turns_to_include`, `note` | [`SaveFavoriteTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L1864) |

## Партнёры и групповые беседы · partners

| Имя | Что даёт | Параметры | Реализация |
| --- | --- | --- | --- |
| `invoke_other` | Передать слово другому участнику | `target_partner_id*`, `question*` | [`InvokeOtherTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/partner_group/tools.py#L14) |
| `partner_memorize` | Сохранить сведения в памяти партнёра | `op*`, `text*`, `target_id`, `reason` | [`PartnerMemorizeTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/partner_memory.py#L127) |
| `partner_read` | Прочитать контекст партнёра | — | [`PartnerReadTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/partner_memory.py#L87) |
| `partner_search` | Искать по истории бесед партнёра | `query*`, `limit` | [`PartnerSearchTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/partner_memory.py#L222) |
| `propose_partner` | Предложить описание нового партнёра | `name*`, `description*`, `soul*`, `language*`, `emoji*`, `color*` | [`ProposePartnerTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/partner_authoring/tools.py#L14) |

## Банк вопросов и упражнения · questions

| Имя | Что даёт | Параметры | Реализация |
| --- | --- | --- | --- |
| `question_bank` | Найти ранее сохранённые вопросы | `action*`, `question`, `user_answer`, `correct_answer`, `explanation`, `is_correct`, `filter`, `category`, `search`, `entry_ids`, `bookmarked`, `limit` | [`QuestionBankTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L1697) |

## Погружённое чтение, видео и речь · reading

| Имя | Что даёт | Параметры | Реализация |
| --- | --- | --- | --- |
| `material_outline` | Прочитать оглавление открытого материала | — | [`MaterialOutlineTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/reading/tools.py#L171) |
| `read_material` | Прочитать фрагмент материала | `locators*` | [`ReadMaterialTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/reading/tools.py#L311) |
| `reader_annotate` | Добавить аннотацию | `locator*`, `quote*`, `note`, `color` | [`ReaderAnnotateTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/reading/tools.py#L491) |
| `reader_goto` | Переместить читателя к фрагменту | `locator*`, `quote` | [`ReaderGotoTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/reading/tools.py#L405) |
| `reading_list_tabs` | Перечислить вкладки чтения | — | [`ReadingListTabsTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/reading/tools.py#L67) |
| `reading_switch_tab` | Переключить материал | `material_id*` | [`ReadingSwitchTabTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/reading/tools.py#L120) |
| `search_material` | Найти фрагмент в материале | `query*`, `limit` | [`SearchMaterialTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/reading/tools.py#L199) |
| `view_figure` | Изучить иллюстрацию | `name*`, `question` | [`ViewFigureTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/reading/tools.py) |

## Исследования и научный поиск · research

| Имя | Что даёт | Параметры | Реализация |
| --- | --- | --- | --- |
| `knowledge_frontier` | Найти свежие работы arXiv по темам уже собранной базы | `kb_name*`, `focus`, `max_papers`, `years_limit` | [`KnowledgeFrontierTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L776) |
| `paper_search` | Найти научную публикацию | `query*`, `max_results`, `years_limit`, `sort_by` | [`PaperSearchToolWrapper`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/builtin/__init__.py#L934) |
| `preprint` | Получить сведения о препринте | `paper`, `action`, `pages`, `mcp_tool`, `arguments` | [`PreprintTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/research_tools.py#L122) |
| `research_audit` | Проверить исследовательские основания | `paper*`, `repository*`, `ref`, `files`, `pages`, `checks` | [`ResearchAuditTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/research_tools.py#L224) |
| `research_lit` | Провести поиск по научной литературе | `topic*`, `followups` | [`ResearchLiteratureTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/research_tools.py#L302) |

## Пошаговое решение · solve

| Имя | Что даёт | Параметры | Реализация |
| --- | --- | --- | --- |
| `solve_finish_step` | Завершить шаг решения | `step_id*`, `summary*` | [`SolveFinishStepTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/solve/tools.py#L157) |
| `solve_plan` | Составить план решения задачи | `analysis*`, `steps*` | [`SolvePlanTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/solve/tools.py#L78) |
| `solve_replan` | Перестроить план решения | `reason*`, `steps*` | [`SolveReplanTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/solve/tools.py#L228) |

## Визуализации · visualize

| Имя | Что даёт | Параметры | Реализация |
| --- | --- | --- | --- |
| `submit_visualization` | Передать созданную визуализацию | `visualizer*`, `payload*`, `title*`, `description*`, `alt_text*` | [`SubmitVisualizationTool`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/visualizers/tool.py#L22) |
