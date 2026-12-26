---
type: reference
title: "DeepTutor · WebSocket, Python SDK и CLI"
description: "Адреса всех девяти WebSocket, команды хода, открытые операции DeepTutorApp и дерево консольных команд. HTTP вынесен в [указатель API](http.md)."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py
---

# WebSocket, Python SDK и CLI

[Справочник DeepTutor](../index.md) · [Как читать и обновлять](../evidence.md) · 1.7.7 · `37d9d984`

Адреса всех девяти WebSocket, команды хода, открытые операции DeepTutorApp и дерево консольных команд. HTTP вынесен в [указатель API](http.md).

## WebSocket

| Адрес | Функция |
| --- | --- |
| `/ws` | [`unified_websocket`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/unified_ws.py#L44) |
| `/ws/books` | [`book_websocket`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1722) |
| `/ws/knowledge-bases/{kb_name}/progress` | [`websocket_progress`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L4599) |
| `/ws/mastery-paths` | [`mastery_topic_websocket`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mastery_path.py#L1112) |
| `/ws/partner-groups/{group_id}` | [`partner_group_ws`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L338) |
| `/ws/partners/{partner_id}` | [`partner_chat_ws`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1945) |
| `/ws/questions/generate` | [`websocket_question_generate`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question.py#L361) |
| `/ws/questions/judge` | [`websocket_quiz_judge`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/quiz_judge.py#L589) |
| `/ws/questions/mimic` | [`websocket_mimic_generate`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/question.py#L49) |

## Команды и события основного /ws

[Схема обмена](https://github.com/HKUDS/DeepTutor/blob/37d9d984/web/contracts/schema/turn-protocol.json). Не переносите эту схему без проверки на восемь специализированных каналов. В таблице опущены общие поля типа и версии протокола. Звёздочка указывает обязательное поле.

| Команда | Поля |
| --- | --- |
| `cancel_turn` | `command_id*`, `turn_id*` |
| `check_active_turn` | `session_id*` |
| `ping` | — |
| `regenerate` | `overrides`, `session_id*` |
| `resume_from` | `seq`, `turn_id*` |
| `message / start_turn` | `answer_by`, `attachments`, `auto_route`, `book_references`, `capability`, `capability_once`, `client_submission_id`, `config`, `consult_partner_id`, `content*`, `create_target`, `followup_question_context`, `history_references`, `knowledge_bases`, `language`, `llm_selection`, `mastery_answer`, `mastery_path_id`, `mastery_path_lease_managed`, `mastery_session_mode`, `mastery_skip`, `mcp`, `memory_references`, `note_document_id`, `note_generation`, `notebook_references`, `parent_message_id`, `partner_discussion_group_id`, `partner_group_references`, `persist_user_message`, `persona`, `preserve_session_preferences`, `question_notebook_references`, `reading_material_id`, `reading_material_revision`, `reading_references`, `reading_viewport`, `reading_workspace_id`, `regenerate`, `regenerated_from_message_id`, `reply_language_override`, `selection_tutor_context`, `session_id`, `skills`, `subagent_consult_budget`, `superseded_turn_id`, `timed_media_id`, `timed_media_viewport`, `tools`, `workspace_id`, `workspace_mode` |
| `submit_user_reply` | `answers`, `command_id*`, `text`, `turn_id*` |
| `subscribe_session` | `after_seq`, `session_id*` |
| `subscribe_turn` | `after_seq`, `turn_id*` |
| `unsubscribe` | `session_id`, `turn_id` |
| `user_input` | `command_id*`, `content*`, `turn_id*`, `withdraw` |

StreamEventType — `stage_start`, `stage_end`, `thinking`, `observation`, `content`, `tool_call`, `tool_result`, `progress`, `sources`, `result`, `error`, `session`, `session_meta`, `wait_for_input`, `done`.

TurnFailureCode — `worker_lost`, `lease_lost`, `coordination_unavailable`, `provider_error`, `internal_error`, `rejected`, `server_shutdown`.

TurnStatus — `queued`, `running`, `waiting_input`, `completed`, `failed`, `cancelled`.

## Python SDK · DeepTutorApp

Публичные методы и свойства фасада. Указаны имена аргументов, включая необязательные. Сигнатуры и типы доступны по ссылкам.

| Имя | Вид | Аргументы |
| --- | --- | --- |
| [`notebooks`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L75) | свойство | — |
| [`resolve_capability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L84) | метод | `value` |
| [`get_capability_contracts`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L96) | метод | — |
| [`get_capability_contract`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L107) | метод | `value` |
| [`get_capability_availability`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L117) | метод | `capability` |
| [`start_turn`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L129) | async | `request` |
| [`stream_turn`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L156) | async | `turn_id`, `after_seq` |
| [`cancel_turn`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L179) | async | `turn_id` |
| [`submit_user_reply`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L191) | async | `turn_id`, `text`, `answers` |
| [`regenerate_last_turn`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L210) | async | `session_id`, `overrides` |
| [`list_sessions`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L223) | async | `limit`, `offset` |
| [`get_session`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L228) | async | `session_id` |
| [`rename_session`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L233) | async | `session_id`, `title` |
| [`delete_session`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L238) | async | `session_id` |
| [`get_active_turn`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L243) | async | `session_id` |
| [`list_notebooks`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L248) | метод | — |
| [`create_notebook`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L252) | метод | `name`, `description`, `color`, `icon` |
| [`get_notebook`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L268) | метод | `notebook_id` |
| [`add_record`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L272) | метод | `**kwargs` |
| [`update_record`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L276) | метод | `notebook_id`, `record_id`, `**kwargs` |
| [`remove_record`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L282) | метод | `notebook_id`, `record_id` |
| [`get_records_by_references`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/app/facade.py#L286) | метод | `notebook_references` |

## CLI · deeptutor

75 вызываемых команд и вариантов имён из дерева Typer в изолированном окружении. Включены обе группы `skill` и `skills`. Аргументы приведены для поиска. Перед применением см. `--help`, особенно для записи, удаления и настройки. Команды в ходе исследования не выполнялись.

| Команда | Аргументы и параметры |
| --- | --- |
| [`deeptutor book health`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/book.py#L37) | `book_id` |
| [`deeptutor book list`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/book.py#L17) | — |
| [`deeptutor book refresh-fingerprints`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/book.py#L49) | `book_id` |
| [`deeptutor chat`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/chat.py#L44) | `--session`, `--workspace`, `--tool`, `--capability`, `--kb`, `--notebook-ref`, `--history-ref`, `--language`, `--config`, `--config-json` |
| [`deeptutor config apply`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/config_cmd.py#L28) | `file`, `--home`, `--check` |
| [`deeptutor config providers`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/config_cmd.py#L19) | — |
| [`deeptutor config show`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/config_cmd.py#L83) | `--home` |
| [`deeptutor doctor`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/doctor.py#L43) | `target`, `--online`, `--format` |
| [`deeptutor init`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/init_cmd.py#L621) | `--cli`, `--home`, `--non-interactive` |
| [`deeptutor kb add`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/kb.py#L343) | `name`, `--doc`, `--docs-dir` |
| [`deeptutor kb add-github-source`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/kb.py#L593) | `name`, `--repo`, `--branch`, `--path`, `--glob` |
| [`deeptutor kb add-web-source`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/kb.py#L627) | `name`, `--url`, `--max-depth`, `--max-pages` |
| [`deeptutor kb connect-kiwix`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/kb.py#L323) | `name`, `--server-url`, `--zim-name` |
| [`deeptutor kb create`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/kb.py#L277) | `name`, `--doc`, `--docs-dir` |
| [`deeptutor kb delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/kb.py#L386) | `name`, `--force` |
| [`deeptutor kb eval`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/kb.py#L475) | `name`, `--dataset`, `--top-k`, `--mode`, `--limit`, `--min-ratio`, `--save`, `--format`, `--rewrite` |
| [`deeptutor kb eval-diff`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/kb.py#L554) | `baseline`, `candidate`, `--format` |
| [`deeptutor kb info`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/kb.py#L255) | `name` |
| [`deeptutor kb list`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/kb.py#L200) | `--format` |
| [`deeptutor kb list-sources`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/kb.py#L660) | `name` |
| [`deeptutor kb remove-github-source`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/kb.py#L614) | `name`, `--source-id` |
| [`deeptutor kb remove-web-source`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/kb.py#L647) | `name`, `--source-id` |
| [`deeptutor kb search`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/kb.py#L409) | `name`, `query`, `--mode`, `--format` |
| [`deeptutor kb set-default`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/kb.py#L266) | `name` |
| [`deeptutor kb sync`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/kb.py#L709) | `name` |
| [`deeptutor memory clear`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/memory.py#L63) | `target`, `--force` |
| [`deeptutor memory show`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/memory.py#L21) | `target` |
| [`deeptutor module disable`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/module.py#L19) | `name`, `--dry-run`, `--wheelhouse` |
| [`deeptutor module enable`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/module.py#L19) | `name`, `--dry-run`, `--wheelhouse` |
| [`deeptutor module install`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/module.py#L19) | `name`, `--dry-run`, `--wheelhouse` |
| [`deeptutor module list`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/module.py#L13) | — |
| [`deeptutor module uninstall`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/module.py#L19) | `name`, `--dry-run`, `--wheelhouse` |
| [`deeptutor notebook add-md`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/notebook.py#L84) | `notebook_id`, `file_path`, `--title`, `--type` |
| [`deeptutor notebook create`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/notebook.py#L25) | `name`, `--description` |
| [`deeptutor notebook list`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/notebook.py#L19) | — |
| [`deeptutor notebook remove-record`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/notebook.py#L67) | `notebook_id`, `record_id` |
| [`deeptutor notebook replace-md`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/notebook.py#L124) | `notebook_id`, `record_id`, `file_path` |
| [`deeptutor notebook show`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/notebook.py#L35) | `notebook_id`, `--format` |
| [`deeptutor partner create`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/partner.py#L76) | `name`, `--name`, `--soul`, `--model` |
| [`deeptutor partner list`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/partner.py#L17) | — |
| [`deeptutor partner start`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/partner.py#L47) | `name` |
| [`deeptutor partner stop`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/partner.py#L62) | `name` |
| [`deeptutor plugin approve`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/plugin.py#L171) | `plugin_id` |
| [`deeptutor plugin disable`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/plugin.py#L294) | `plugin_id` |
| [`deeptutor plugin enable`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/plugin.py#L159) | `plugin_id` |
| [`deeptutor plugin info`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/plugin.py#L51) | `name` |
| [`deeptutor plugin install`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/plugin.py#L183) | `artifact`, `--sha256`, `--version`, `--allow-deprecated`, `--timeout` |
| [`deeptutor plugin list`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/plugin.py#L22) | — |
| [`deeptutor plugin rollback`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/plugin.py#L264) | `plugin_id` |
| [`deeptutor plugin search`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/plugin.py#L113) | `query` |
| [`deeptutor plugin show`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/plugin.py#L138) | `plugin_id` |
| [`deeptutor plugin state`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/plugin.py#L95) | — |
| [`deeptutor plugin uninstall`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/plugin.py#L279) | `plugin_id` |
| [`deeptutor provider login`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/provider_cmd.py#L24) | `provider` |
| [`deeptutor provider refresh-models`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/provider_cmd.py#L17) | `provider` |
| [`deeptutor run`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/main.py#L77) | `capability`, `message`, `--session`, `--workspace`, `--tool`, `--kb`, `--notebook-ref`, `--history-ref`, `--language`, `--config`, `--config-json`, `--format` |
| [`deeptutor serve`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/main.py#L184) | `--host`, `--port`, `--reload` |
| [`deeptutor session delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/session_cmd.py#L49) | `session_id` |
| [`deeptutor session list`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/session_cmd.py#L23) | `--limit`, `--offset`, `--format` |
| [`deeptutor session open`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/session_cmd.py#L42) | `session_id` |
| [`deeptutor session rename`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/session_cmd.py#L56) | `session_id`, `--title` |
| [`deeptutor session show`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/session_cmd.py#L34) | `session_id`, `--format` |
| [`deeptutor skill install`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/skill.py#L74) | `ref`, `--name`, `--force`, `--allow-unverified` |
| [`deeptutor skill list`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/skill.py#L140) | — |
| [`deeptutor skill remove`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/skill.py#L160) | `name` |
| [`deeptutor skill search`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/skill.py#L28) | `query`, `--hub`, `--limit` |
| [`deeptutor skills install`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/skill.py#L74) | `ref`, `--name`, `--force`, `--allow-unverified` |
| [`deeptutor skills list`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/skill.py#L140) | — |
| [`deeptutor skills remove`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/skill.py#L160) | `name` |
| [`deeptutor skills search`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/skill.py#L28) | `query`, `--hub`, `--limit` |
| [`deeptutor start`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/main.py#L123) | `--home`, `--dev`, `--detach`, `--open-browser` |
| [`deeptutor stop`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/main.py#L152) | `--home` |
| [`deeptutor workspace reset`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/workspace_cmd.py#L32) | — |
| [`deeptutor workspace set`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/workspace_cmd.py#L21) | `folder` |
| [`deeptutor workspace show`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor_cli/workspace_cmd.py#L11) | — |
