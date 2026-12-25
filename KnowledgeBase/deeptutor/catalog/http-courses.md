---
type: reference
title: "DeepTutor · HTTP · Обучение и практика"
description: "В разделе 105 операций. [Все разделы](http.md). Последний столбец показывает схему тела или формат загрузки. Параметры пути, запроса и права проверяйте в обработчике и OpenAPI."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/web/contracts/schema/openapi.json
---

# HTTP · Обучение и практика

[Справочник DeepTutor](../index.md) · [Как читать и обновлять](../evidence.md) · 1.7.7 · `37d9d984`

В разделе 105 операций. [Все разделы](http.md). Последний столбец показывает схему тела или формат загрузки. Параметры пути, запроса и права проверяйте в обработчике и OpenAPI.

## mastery-paths

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/mastery-paths/progress` | [`list_all_progress_api_mastery_paths_progress_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1227) | — |
| `DELETE /api/mastery-paths/progress/{book_id}` | [`delete_progress_api_mastery_paths_progress__book_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1455) | — |
| `GET /api/mastery-paths/progress/{book_id}` | [`get_progress_api_mastery_paths_progress__book_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1233) | — |
| `PATCH /api/mastery-paths/progress/{book_id}` | [`rename_progress_api_mastery_paths_progress__book_id__patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1434) | `RenamePathRequest` |
| `GET /api/mastery-paths/progress/{book_id}/board` | [`get_progress_board_api_mastery_paths_progress__book_id__board_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1267) | — |
| `GET /api/mastery-paths/progress/{book_id}/events` | [`get_progress_events_api_mastery_paths_progress__book_id__events_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1355) | — |
| `POST /api/mastery-paths/progress/{book_id}/generate-from-notebook` | [`generate_from_notebook_api_mastery_paths_progress__book_id__generate_from_notebook_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1512) | `GenerateFromNotebookRequest` |
| `POST /api/mastery-paths/progress/{book_id}/generate-from-reading` | [`generate_from_reading_api_mastery_paths_progress__book_id__generate_from_reading_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1589) | `GenerateFromReadingRequest` |
| `POST /api/mastery-paths/progress/{book_id}/import-from-book` | [`import_from_book_api_mastery_paths_progress__book_id__import_from_book_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1400) | `ImportFromBookRequest` |
| `POST /api/mastery-paths/progress/{book_id}/init-modules` | [`init_modules_api_mastery_paths_progress__book_id__init_modules_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1385) | `InitModulesRequest` |
| `GET /api/mastery-paths/progress/{book_id}/map` | [`get_progress_map_api_mastery_paths_progress__book_id__map_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1248) | — |
| `GET /api/mastery-paths/progress/{book_id}/objectives/{kp_id}` | [`get_objective_report_api_mastery_paths_progress__book_id__objectives__kp_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1320) | — |
| `POST /api/mastery-paths/progress/{book_id}/redo` | [`redo_progress_api_mastery_paths_progress__book_id__redo_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1484) | — |
| `GET /api/mastery-paths/progress/{book_id}/sessions` | [`get_progress_sessions_api_mastery_paths_progress__book_id__sessions_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1374) | — |
| `POST /api/mastery-paths/progress/{book_id}/skip-question` | [`skip_pending_question_api_mastery_paths_progress__book_id__skip_question_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1466) | — |
| `GET /api/mastery-paths/reading/records` | [`list_reading_learning_records_api_mastery_paths_reading_records_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L564) | — |
| `GET /api/mastery-paths/review-strategies` | [`list_review_strategies_api_mastery_paths_review_strategies_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L801) | — |
| `POST /api/mastery-paths/review-strategies` | [`create_review_strategy_api_mastery_paths_review_strategies_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L814) | `ReviewStrategyRequest` |
| `DELETE /api/mastery-paths/review-strategies/{template_id}` | [`delete_review_strategy_api_mastery_paths_review_strategies__template_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L875) | — |
| `GET /api/mastery-paths/review-strategies/{template_id}` | [`get_review_strategy_api_mastery_paths_review_strategies__template_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L825) | — |
| `PUT /api/mastery-paths/review-strategies/{template_id}` | [`update_review_strategy_api_mastery_paths_review_strategies__template_id__put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L833) | `ReviewStrategyRequest` |
| `POST /api/mastery-paths/review-strategies/{template_id}/duplicate` | [`duplicate_review_strategy_api_mastery_paths_review_strategies__template_id__duplicate_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L859) | `DuplicateReviewStrategyRequest` |
| `GET /api/mastery-paths/topics` | [`list_topics_api_mastery_paths_topics_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L522) | — |
| `POST /api/mastery-paths/topics` | [`create_topic_api_mastery_paths_topics_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L609) | `ConfirmTopicRequest` |
| `POST /api/mastery-paths/topics/draft` | [`generate_topic_route_api_mastery_paths_topics_draft_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L572) | `GenerateTopicDraftRequest` |
| `GET /api/mastery-paths/topics/index` | [`list_topic_index_api_mastery_paths_topics_index_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L534) | — |
| `GET /api/mastery-paths/topics/{path_id}` | [`get_topic_api_mastery_paths_topics__path_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L672) | — |
| `GET /api/mastery-paths/topics/{path_id}/ask-hint` | [`get_topic_ask_hint_api_mastery_paths_topics__path_id__ask_hint_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1099) | — |
| `PUT /api/mastery-paths/topics/{path_id}/map` | [`edit_topic_map_api_mastery_paths_topics__path_id__map_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L956) | `EditTopicMapRequest` |
| `POST /api/mastery-paths/topics/{path_id}/objectives/{kp_id}/override` | [`set_learner_override_api_mastery_paths_topics__path_id__objectives__kp_id__override_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1012) | `LearnerOverrideRequest` |
| `GET /api/mastery-paths/topics/{path_id}/review-settings` | [`get_review_settings_api_mastery_paths_topics__path_id__review_settings_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L722) | — |
| `PUT /api/mastery-paths/topics/{path_id}/review-settings` | [`update_review_settings_api_mastery_paths_topics__path_id__review_settings_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L731) | `ReviewSettingsRequest` |
| `PUT /api/mastery-paths/topics/{path_id}/review-strategy` | [`update_path_review_strategy_api_mastery_paths_topics__path_id__review_strategy_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L893) | `PathReviewStrategyRequest` |
| `GET /api/mastery-paths/topics/{path_id}/sessions` | [`list_topic_sessions_api_mastery_paths_topics__path_id__sessions_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1041) | — |
| `PUT /api/mastery-paths/topics/{path_id}/sessions/{session_id}/mode` | [`set_session_mode_api_mastery_paths_topics__path_id__sessions__session_id__mode_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1062) | `SetSessionModeRequest` |
| `PUT /api/mastery-paths/topics/{path_id}/sources` | [`edit_topic_sources_api_mastery_paths_topics__path_id__sources_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L678) | `EditTopicSourcesRequest` |

## question-notebook

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/question-notebook/categories` | [`list_categories_api_question_notebook_categories_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question_notebook.py#L560) | — |
| `POST /api/question-notebook/categories` | [`create_category_api_question_notebook_categories_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question_notebook.py#L567) | `CategoryCreateRequest` |
| `DELETE /api/question-notebook/categories/{category_id}` | [`delete_category_api_question_notebook_categories__category_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question_notebook.py#L588) | — |
| `PATCH /api/question-notebook/categories/{category_id}` | [`rename_category_api_question_notebook_categories__category_id__patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question_notebook.py#L576) | `CategoryRenameRequest` |
| `GET /api/question-notebook/entries` | [`list_entries_api_question_notebook_entries_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question_notebook.py#L361) | — |
| `POST /api/question-notebook/entries/categories/bulk` | [`bulk_link_entries_api_question_notebook_entries_categories_bulk_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question_notebook.py#L505) | `BulkCategoryRequest` |
| `GET /api/question-notebook/entries/lookup/by-question` | [`lookup_entry_api_question_notebook_entries_lookup_by_question_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question_notebook.py#L413) | — |
| `POST /api/question-notebook/entries/upsert` | [`upsert_single_entry_api_question_notebook_entries_upsert_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question_notebook.py#L312) | `UpsertEntryRequest` |
| `DELETE /api/question-notebook/entries/{entry_id}` | [`delete_entry_api_question_notebook_entries__entry_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question_notebook.py#L480) | — |
| `GET /api/question-notebook/entries/{entry_id}` | [`get_entry_api_question_notebook_entries__entry_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question_notebook.py#L449) | — |
| `PATCH /api/question-notebook/entries/{entry_id}` | [`update_entry_api_question_notebook_entries__entry_id__patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question_notebook.py#L458) | `EntryUpdateRequest` |
| `POST /api/question-notebook/entries/{entry_id}/categories` | [`add_entry_to_category_api_question_notebook_entries__entry_id__categories_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question_notebook.py#L519) | `CategoryAddRequest` |
| `DELETE /api/question-notebook/entries/{entry_id}/categories/{category_id}` | [`remove_entry_from_category_api_question_notebook_entries__entry_id__categories__category_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question_notebook.py#L531) | — |
| `GET /api/question-notebook/materials` | [`list_question_bank_materials_api_question_notebook_materials_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question_notebook.py#L550) | — |
| `GET /api/question-notebook/practice/analytics` | [`practice_analytics_api_question_notebook_practice_analytics_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/practice.py#L139) | — |
| `POST /api/question-notebook/practice/import/commit` | [`import_commit_api_question_notebook_practice_import_commit_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/practice.py#L279) | `CommitRequest` |
| `POST /api/question-notebook/practice/import/preview` | [`import_preview_api_question_notebook_practice_import_preview_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/practice.py#L250) | `multipart/form-data` |
| `GET /api/question-notebook/practice/import/template` | [`import_template_api_question_notebook_practice_import_template_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/practice.py#L186) | — |
| `GET /api/question-notebook/practice/questions/{entry_id}` | [`practice_question_api_question_notebook_practice_questions__entry_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/practice.py#L151) | — |
| `POST /api/question-notebook/practice/questions/{entry_id}/check` | [`check_api_question_notebook_practice_questions__entry_id__check_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/practice.py#L160) | `AnswerRequest` |
| `POST /api/question-notebook/practice/questions/{entry_id}/review` | [`review_api_question_notebook_practice_questions__entry_id__review_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/practice.py#L166) | `ReviewRequest` |
| `GET /api/question-notebook/practice/queue` | [`queue_api_question_notebook_practice_queue_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/practice.py#L111) | — |
| `GET /api/question-notebook/practice/summary` | [`summary_api_question_notebook_practice_summary_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/practice.py#L102) | — |
| `GET /api/question-notebook/stats` | [`question_bank_stats_api_question_notebook_stats_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question_notebook.py#L543) | — |

## learning-journal

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/learning-journal` | [`overview_api_learning_journal_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/learning_journal.py#L10) | — |

## notebooks

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/notebooks` | [`list_notebooks_api_notebooks_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/notebook.py#L192) | — |
| `POST /api/notebooks` | [`create_notebook_api_notebooks_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/notebook.py#L226) | `CreateNotebookRequest` |
| `POST /api/notebooks/actions/add-record` | [`add_record_api_notebooks_actions_add_record_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/notebook.py#L330) | `AddRecordRequest` |
| `POST /api/notebooks/actions/add-record-with-summary` | [`add_record_with_summary_api_notebooks_actions_add_record_with_summary_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/notebook.py#L365) | `AddRecordRequest` |
| `GET /api/notebooks/health` | [`health_check_api_notebooks_health_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/notebook.py#L186) | — |
| `GET /api/notebooks/records/{record_id}/location` | [`locate_record_api_notebooks_records__record_id__location_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/notebook.py#L400) | — |
| `GET /api/notebooks/statistics` | [`get_statistics_api_notebooks_statistics_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/notebook.py#L209) | — |
| `DELETE /api/notebooks/{notebook_id}` | [`delete_notebook_api_notebooks__notebook_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/notebook.py#L306) | — |
| `GET /api/notebooks/{notebook_id}` | [`get_notebook_api_notebooks__notebook_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/notebook.py#L251) | — |
| `PUT /api/notebooks/{notebook_id}` | [`update_notebook_api_notebooks__notebook_id__put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/notebook.py#L275) | `UpdateNotebookRequest` |
| `GET /api/notebooks/{notebook_id}/export` | [`export_notebook_api_notebooks__notebook_id__export_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/notebook.py#L476) | — |
| `DELETE /api/notebooks/{notebook_id}/records/{record_id}` | [`remove_record_api_notebooks__notebook_id__records__record_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/notebook.py#L375) | — |
| `PUT /api/notebooks/{notebook_id}/records/{record_id}` | [`update_record_api_notebooks__notebook_id__records__record_id__put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/notebook.py#L409) | `UpdateRecordRequest` |
| `POST /api/notebooks/{notebook_id}/records/{record_id}/actions/copy` | [`copy_record_api_notebooks__notebook_id__records__record_id__actions_copy_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/notebook.py#L442) | `MoveRecordRequest` |
| `POST /api/notebooks/{notebook_id}/records/{record_id}/actions/move` | [`move_record_api_notebooks__notebook_id__records__record_id__actions_move_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/notebook.py#L458) | `MoveRecordRequest` |

## calendar

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `DELETE /api/calendar/automations/{job_id}` | [`cancel_automation_api_calendar_automations__job_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py#L170) | — |
| `GET /api/calendar/calendars` | [`calendars_api_calendar_calendars_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py#L99) | — |
| `POST /api/calendar/calendars` | [`create_calendar_api_calendar_calendars_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py#L104) | `CreateCalendar` |
| `DELETE /api/calendar/calendars/{id}` | [`delete_calendar_api_calendar_calendars__id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py#L115) | — |
| `PATCH /api/calendar/calendars/{id}` | [`update_calendar_api_calendar_calendars__id__patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py#L109) | `UpdateCalendar` |
| `GET /api/calendar/events` | [`events_api_calendar_events_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py#L121) | — |
| `POST /api/calendar/events` | [`create_event_api_calendar_events_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py#L128) | `EventInput` |
| `DELETE /api/calendar/events/{id}` | [`delete_event_api_calendar_events__id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py#L142) | — |
| `PATCH /api/calendar/events/{id}` | [`update_event_api_calendar_events__id__patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py#L135) | `EventPatchRequest` |
| `GET /api/calendar/export.ics` | [`export_ics_api_calendar_export_ics_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py#L68) | — |
| `GET /api/calendar/layers` | [`layers_api_calendar_layers_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py#L162) | — |
| `GET /api/calendar/search` | [`search_api_calendar_search_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py#L154) | — |
| `GET /api/calendar/stream` | [`stream_api_calendar_stream_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py#L186) | — |
| `GET /api/calendar/task-blocks` | [`task_blocks_api_calendar_task_blocks_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py#L214) | — |
| `POST /api/calendar/undo/{token}` | [`undo_api_calendar_undo__token__post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/calendar.py#L148) | — |

## task-board

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/task-board` | [`get_board_api_task_board_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/task_board.py#L40) | — |
| `POST /api/task-board/cards` | [`create_card_api_task_board_cards_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/task_board.py#L77) | `CreateCard` |
| `PATCH /api/task-board/cards/{card_id}` | [`update_card_api_task_board_cards__card_id__patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/task_board.py#L83) | `UpdateCard` |
| `PUT /api/task-board/colors` | [`update_colors_api_task_board_colors_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/task_board.py#L101) | `StatusColors` |
| `GET /api/task-board/events` | [`board_events_api_task_board_events_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/task_board.py#L45) | — |
| `PUT /api/task-board/sessions/{session_id}` | [`link_tasks_api_task_board_sessions__session_id__put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/task_board.py#L123) | `LinkTasks` |
| `PATCH /api/task-board/sessions/{session_id}/status` | [`link_status_api_task_board_sessions__session_id__status_patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/task_board.py#L134) | `LinkStatus` |

## dashboard

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/dashboard/learning-index` | [`get_learning_index_api_dashboard_learning_index_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/dashboard.py#L106) | — |
| `GET /api/dashboard/learning-library/{kind}` | [`get_learning_library_api_dashboard_learning_library__kind__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/dashboard.py#L221) | — |
| `GET /api/dashboard/recent` | [`get_recent_activities_api_dashboard_recent_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/dashboard.py#L47) | — |
| `GET /api/dashboard/source-library/{kind}` | [`get_source_library_api_dashboard_source_library__kind__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/dashboard.py#L169) | — |
| `GET /api/dashboard/suggestions` | [`get_starter_suggestions_api_dashboard_suggestions_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/dashboard.py#L76) | — |
| `POST /api/dashboard/suggestions/refresh` | [`refresh_starter_suggestions_api_dashboard_suggestions_refresh_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/dashboard.py#L93) | — |
| `GET /api/dashboard/{entry_id}` | [`get_activity_entry_api_dashboard__entry_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/dashboard.py#L293) | — |
