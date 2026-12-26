---
type: reference
title: "DeepTutor · HTTP · Агенты, беседы и память"
description: "В разделе 142 операций. [Все разделы](http.md). Последний столбец показывает схему тела или формат загрузки. Параметры пути, запроса и права проверяйте в обработчике и OpenAPI."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/web/contracts/schema/openapi.json
---

# HTTP · Агенты, беседы и память

[Справочник DeepTutor](../index.md) · [Как читать и обновлять](../evidence.md) · 1.7.7 · `37d9d984`

В разделе 142 операций. [Все разделы](http.md). Последний столбец показывает схему тела или формат загрузки. Параметры пути, запроса и права проверяйте в обработчике и OpenAPI.

## partners

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/partners` | [`list_partners_api_partners_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L642) | — |
| `POST /api/partners` | [`create_partner_api_partners_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L834) | `CreatePartnerRequest` |
| `GET /api/partners/channels/schema` | [`list_channel_schemas_api_partners_channels_schema_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L760) | — |
| `GET /api/partners/commands/palette` | [`partner_command_palette_api_partners_commands_palette_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1712) | — |
| `GET /api/partners/consultation-session` | [`get_partner_consultation_session_api_partners_consultation_session_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L737) | — |
| `GET /api/partners/drafts/{draft_id}` | [`get_partner_draft_api_partners_drafts__draft_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L921) | — |
| `POST /api/partners/drafts/{draft_id}/confirm` | [`confirm_partner_draft_api_partners_drafts__draft_id__confirm_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L933) | `ConfirmPartnerDraftRequest` |
| `GET /api/partners/navigation` | [`partner_navigation_api_partners_navigation_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L674) | — |
| `GET /api/partners/recent` | [`recent_partners_api_partners_recent_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L754) | — |
| `GET /api/partners/soul-sources` | [`soul_sources_api_partners_soul_sources_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L602) | — |
| `GET /api/partners/souls` | [`list_souls_api_partners_souls_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L562) | — |
| `POST /api/partners/souls` | [`create_soul_api_partners_souls_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L567) | `SoulCreateRequest` |
| `DELETE /api/partners/souls/{soul_id}` | [`delete_soul_api_partners_souls__soul_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L595) | — |
| `GET /api/partners/souls/{soul_id}` | [`get_soul_api_partners_souls__soul_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L579) | — |
| `PUT /api/partners/souls/{soul_id}` | [`update_soul_api_partners_souls__soul_id__put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L587) | `SoulTemplateUpdateRequest` |
| `GET /api/partners/tool-options` | [`tool_options_api_partners_tool_options_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L797) | — |
| `DELETE /api/partners/{partner_id}` | [`destroy_partner_api_partners__partner_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1192) | — |
| `GET /api/partners/{partner_id}` | [`get_partner_api_partners__partner_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1041) | — |
| `PATCH /api/partners/{partner_id}` | [`update_partner_api_partners__partner_id__patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1117) | `UpdatePartnerRequest` |
| `GET /api/partners/{partner_id}/assets` | [`get_partner_assets_api_partners__partner_id__assets_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1367) | — |
| `POST /api/partners/{partner_id}/assets` | [`add_partner_assets_api_partners__partner_id__assets_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1372) | `AssetAddRequest` |
| `DELETE /api/partners/{partner_id}/assets/{asset_type}/{name}` | [`delete_partner_asset_api_partners__partner_id__assets__asset_type___name__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1389) | — |
| `POST /api/partners/{partner_id}/channel-onboarding/start` | [`start_partner_channel_onboarding_api_partners__partner_id__channel_onboarding_start_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1275) | `ChannelOnboardingStartRequest` |
| `DELETE /api/partners/{partner_id}/channel-onboarding/{session_id}` | [`cancel_partner_channel_onboarding_api_partners__partner_id__channel_onboarding__session_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1305) | — |
| `GET /api/partners/{partner_id}/channel-onboarding/{session_id}` | [`get_partner_channel_onboarding_api_partners__partner_id__channel_onboarding__session_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1290) | — |
| `POST /api/partners/{partner_id}/channel-onboarding/{session_id}/apply` | [`apply_partner_channel_onboarding_api_partners__partner_id__channel_onboarding__session_id__apply_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1314) | — |
| `POST /api/partners/{partner_id}/channels/reload` | [`reload_partner_channels_api_partners__partner_id__channels_reload_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1205) | — |
| `GET /api/partners/{partner_id}/channels/status` | [`get_partner_channel_status_api_partners__partner_id__channels_status_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1228) | — |
| `POST /api/partners/{partner_id}/channels/weixin/qr` | [`start_weixin_qr_api_partners__partner_id__channels_weixin_qr_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L777) | — |
| `GET /api/partners/{partner_id}/channels/weixin/qr/{session_id}` | [`poll_weixin_qr_api_partners__partner_id__channels_weixin_qr__session_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L789) | — |
| `POST /api/partners/{partner_id}/chat` | [`partner_chat_http_api_partners__partner_id__chat_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1814) | `ChatMessageRequest` |
| `POST /api/partners/{partner_id}/chat/execute-stream` | [`partner_chat_http_stream_api_partners__partner_id__chat_execute_stream_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1932) | `ChatMessageRequest` |
| `GET /api/partners/{partner_id}/history` | [`get_partner_history_api_partners__partner_id__history_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1442) | — |
| `GET /api/partners/{partner_id}/history/page` | [`get_partner_history_page_api_partners__partner_id__history_page_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1554) | — |
| `GET /api/partners/{partner_id}/links` | [`list_partner_links_api_partners__partner_id__links_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1421) | — |
| `POST /api/partners/{partner_id}/links/code` | [`create_partner_link_code_api_partners__partner_id__links_code_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1403) | — |
| `DELETE /api/partners/{partner_id}/links/{key}` | [`delete_partner_link_api_partners__partner_id__links__key__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1429) | — |
| `POST /api/partners/{partner_id}/scheduled-tasks` | [`schedule_partner_task_api_partners__partner_id__scheduled_tasks_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1530) | `PartnerTaskBody` |
| `GET /api/partners/{partner_id}/scheduled-tasks/{job_id}` | [`get_partner_task_api_partners__partner_id__scheduled_tasks__job_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1494) | — |
| `PUT /api/partners/{partner_id}/scheduled-tasks/{job_id}` | [`edit_partner_task_api_partners__partner_id__scheduled_tasks__job_id__put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1507) | `PartnerTaskBody` |
| `GET /api/partners/{partner_id}/sessions` | [`get_partner_sessions_api_partners__partner_id__sessions_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1591) | — |
| `POST /api/partners/{partner_id}/sessions/archive` | [`archive_partner_session_api_partners__partner_id__sessions_archive_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1597) | `SessionKeyBody` |
| `POST /api/partners/{partner_id}/sessions/branch` | [`branch_partner_session_api_partners__partner_id__sessions_branch_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1676) | `SessionBranchBody` |
| `POST /api/partners/{partner_id}/sessions/delete` | [`delete_partner_session_api_partners__partner_id__sessions_delete_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1652) | `SessionKeyBody` |
| `POST /api/partners/{partner_id}/sessions/resume` | [`resume_partner_session_api_partners__partner_id__sessions_resume_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1621) | `SessionKeyBody` |
| `GET /api/partners/{partner_id}/soul` | [`get_partner_soul_api_partners__partner_id__soul_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1335) | — |
| `PUT /api/partners/{partner_id}/soul` | [`put_partner_soul_api_partners__partner_id__soul_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1340) | `SoulUpdateBody` |
| `POST /api/partners/{partner_id}/start` | [`start_partner_api_partners__partner_id__start_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1157) | — |
| `POST /api/partners/{partner_id}/stop` | [`stop_partner_api_partners__partner_id__stop_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1177) | — |
| `GET /api/partners/{partner_id}/web-continuity` | [`get_partner_web_continuity_api_partners__partner_id__web_continuity_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1569) | — |
| `PUT /api/partners/{partner_id}/web-continuity` | [`put_partner_web_continuity_api_partners__partner_id__web_continuity_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1574) | `WebContinuityBody` |
| `GET /api/partners/{partner_id}/workspaces` | [`get_partner_workspaces_api_partners__partner_id__workspaces_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partners.py#L1349) | — |

## partner-groups

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/partner-groups` | [`list_partner_groups_api_partner_groups_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L80) | — |
| `POST /api/partner-groups` | [`create_partner_group_api_partner_groups_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L95) | `CreatePartnerGroupRequest` |
| `GET /api/partner-groups/discussion-modes` | [`list_discussion_modes_api_partner_groups_discussion_modes_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L85) | — |
| `GET /api/partner-groups/shared-memory-types` | [`list_shared_memory_types_api_partner_groups_shared_memory_types_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L90) | — |
| `DELETE /api/partner-groups/{group_id}` | [`delete_partner_group_api_partner_groups__group_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L122) | — |
| `GET /api/partner-groups/{group_id}` | [`get_partner_group_api_partner_groups__group_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L104) | — |
| `PATCH /api/partner-groups/{group_id}` | [`update_partner_group_api_partner_groups__group_id__patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L110) | `UpdatePartnerGroupRequest` |
| `GET /api/partner-groups/{group_id}/history` | [`partner_group_history_api_partner_groups__group_id__history_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L129) | — |
| `GET /api/partner-groups/{group_id}/invocations` | [`partner_group_invocations_api_partner_groups__group_id__invocations_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L191) | — |
| `POST /api/partner-groups/{group_id}/invocations` | [`create_partner_invocation_api_partner_groups__group_id__invocations_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L201) | `CreatePartnerInvocationRequest` |
| `POST /api/partner-groups/{group_id}/invocations/{invocation_id}/approve` | [`approve_partner_invocation_api_partner_groups__group_id__invocations__invocation_id__approve_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L298) | `PartnerInvocationActionRequest` |
| `POST /api/partner-groups/{group_id}/invocations/{invocation_id}/reject` | [`reject_partner_invocation_api_partner_groups__group_id__invocations__invocation_id__reject_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L318) | `PartnerInvocationActionRequest` |
| `POST /api/partner-groups/{group_id}/messages` | [`send_partner_group_message_api_partner_groups__group_id__messages_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L220) | `PartnerGroupMessageRequest` |
| `POST /api/partner-groups/{group_id}/rounds/{turn_id}/summary` | [`summarize_partner_group_round_api_partner_groups__group_id__rounds__turn_id__summary_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L265) | `RoundSummaryRequest` |
| `GET /api/partner-groups/{group_id}/sessions` | [`list_partner_group_sessions_api_partner_groups__group_id__sessions_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L139) | — |
| `POST /api/partner-groups/{group_id}/sessions` | [`create_partner_group_session_api_partner_groups__group_id__sessions_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L145) | — |
| `DELETE /api/partner-groups/{group_id}/sessions/{session_key}` | [`delete_partner_group_session_api_partner_groups__group_id__sessions__session_key__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L151) | — |
| `POST /api/partner-groups/{group_id}/turns/{turn_id}/partners/{partner_id}/retry` | [`retry_partner_group_seat_api_partner_groups__group_id__turns__turn_id__partners__partner_id__retry_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L235) | `PartnerSeatRetryRequest` |
| `GET /api/partner-groups/{group_id}/whiteboard` | [`partner_group_whiteboard_api_partner_groups__group_id__whiteboard_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L163) | — |
| `POST /api/partner-groups/{group_id}/whiteboard/pins` | [`pin_partner_group_whiteboard_api_partner_groups__group_id__whiteboard_pins_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L172) | `WhiteboardPinRequest` |
| `DELETE /api/partner-groups/{group_id}/whiteboard/pins/{event_id}` | [`unpin_partner_group_whiteboard_api_partner_groups__group_id__whiteboard_pins__event_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/partner_groups.py#L183) | — |

## sessions

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/sessions` | [`list_sessions_api_sessions_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L262) | — |
| `GET /api/sessions/capabilities` | [`session_store_capabilities_api_sessions_capabilities_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L50) | — |
| `GET /api/sessions/recycle-bin` | [`list_recycle_bin_api_sessions_recycle_bin_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L432) | — |
| `GET /api/sessions/search` | [`search_sessions_api_sessions_search_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L292) | — |
| `POST /api/sessions/submission-replacement` | [`replace_submission_api_sessions_submission_replacement_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L70) | `SubmissionReplacementRequest` |
| `DELETE /api/sessions/{session_id}` | [`delete_session_api_sessions__session_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L708) | — |
| `GET /api/sessions/{session_id}` | [`get_session_api_sessions__session_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L467) | — |
| `PATCH /api/sessions/{session_id}` | [`rename_session_api_sessions__session_id__patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L548) | `SessionRenameRequest` |
| `GET /api/sessions/{session_id}/ask-hint` | [`get_session_ask_hint_api_sessions__session_id__ask_hint_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L540) | — |
| `PUT /api/sessions/{session_id}/branch-selection` | [`update_branch_selection_api_sessions__session_id__branch_selection_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L795) | `BranchSelectionRequest` |
| `DELETE /api/sessions/{session_id}/messages/{message_id}` | [`delete_turn_by_message_api_sessions__session_id__messages__message_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L809) | — |
| `GET /api/sessions/{session_id}/messages/{message_id}/events` | [`get_message_events_api_sessions__session_id__messages__message_id__events_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L526) | — |
| `POST /api/sessions/{session_id}/migrate-watching` | [`migrate_watching_session_api_sessions__session_id__migrate_watching_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L442) | — |
| `GET /api/sessions/{session_id}/organization` | [`get_session_organization_api_sessions__session_id__organization_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L481) | — |
| `PATCH /api/sessions/{session_id}/organization` | [`update_session_organization_api_sessions__session_id__organization_patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L584) | `SessionOrganizationRequest` |
| `DELETE /api/sessions/{session_id}/purge` | [`purge_session_api_sessions__session_id__purge_delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L777) | — |
| `POST /api/sessions/{session_id}/quiz-results` | [`record_quiz_results_api_sessions__session_id__quiz_results_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L831) | `QuizResultsRequest` |
| `PATCH /api/sessions/{session_id}/reply-language` | [`update_session_reply_language_api_sessions__session_id__reply_language_patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L569) | `SessionReplyLanguageRequest` |
| `POST /api/sessions/{session_id}/restore` | [`restore_session_api_sessions__session_id__restore_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L767) | — |
| `GET /api/sessions/{session_id}/threads` | [`list_session_threads_api_sessions__session_id__threads_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/sessions.py#L496) | — |

## memory

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/memory/backup` | [`list_backups_api_memory_backup_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L124) | — |
| `GET /api/memory/doc/{layer}/{key}` | [`get_doc_api_memory_doc__layer___key__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L140) | — |
| `PUT /api/memory/doc/{layer}/{key}` | [`put_doc_api_memory_doc__layer___key__put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L151) | `DocWriteRequest` |
| `POST /api/memory/doc/{layer}/{key}/apply` | [`apply_doc_ops_api_memory_doc__layer___key__apply_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L649) | `ApplyOpsRequest` |
| `POST /api/memory/doc/{layer}/{key}/audit` | [`audit_doc_api_memory_doc__layer___key__audit_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L544) | `application/json` |
| `POST /api/memory/doc/{layer}/{key}/dedup` | [`dedup_doc_api_memory_doc__layer___key__dedup_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L559) | `application/json` |
| `DELETE /api/memory/doc/{layer}/{key}/entry/{entry_id}` | [`delete_entry_api_memory_doc__layer___key__entry__entry_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L159) | — |
| `GET /api/memory/doc/{layer}/{key}/lines` | [`get_doc_lines_api_memory_doc__layer___key__lines_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L574) | — |
| `POST /api/memory/doc/{layer}/{key}/reset` | [`reset_doc_api_memory_doc__layer___key__reset_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L169) | — |
| `POST /api/memory/doc/{layer}/{key}/update` | [`update_doc_api_memory_doc__layer___key__update_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L529) | `application/json` |
| `GET /api/memory/overview` | [`get_overview_api_memory_overview_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L84) | — |
| `GET /api/memory/resolve_entry/{entry_id}` | [`resolve_entry_api_memory_resolve_entry__entry_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L95) | — |
| `GET /api/memory/runs` | [`list_runs_api_memory_runs_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L398) | — |
| `POST /api/memory/runs/start` | [`start_run_api_memory_runs_start_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L308) | `RunStartRequest` |
| `GET /api/memory/runs/{run_id}` | [`get_run_api_memory_runs__run_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L353) | — |
| `POST /api/memory/runs/{run_id}/cancel` | [`cancel_run_api_memory_runs__run_id__cancel_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L363) | — |
| `GET /api/memory/runs/{run_id}/events` | [`stream_run_events_api_memory_runs__run_id__events_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L409) | — |
| `POST /api/memory/runs/{run_id}/undo` | [`undo_run_edit_api_memory_runs__run_id__undo_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L373) | — |
| `GET /api/memory/settings` | [`get_memory_settings_endpoint_api_memory_settings_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L614) | — |
| `PUT /api/memory/settings` | [`put_memory_settings_api_memory_settings_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L622) | `object` |
| `GET /api/memory/snapshot/{surface}` | [`get_snapshot_api_memory_snapshot__surface__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L728) | — |
| `DELETE /api/memory/snapshot/{surface}/changes` | [`clear_snapshot_changes_api_memory_snapshot__surface__changes_delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L779) | — |
| `GET /api/memory/snapshot/{surface}/changes` | [`get_changes_api_memory_snapshot__surface__changes_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L765) | — |
| `POST /api/memory/snapshot/{surface}/refresh` | [`refresh_snapshot_api_memory_snapshot__surface__refresh_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L750) | — |
| `DELETE /api/memory/trace/{surface}` | [`clear_trace_api_memory_trace__surface__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L695) | — |
| `GET /api/memory/trace/{surface}` | [`get_trace_api_memory_trace__surface__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L680) | — |
| `DELETE /api/memory/trace/{surface}/day/{day}` | [`clear_trace_day_api_memory_trace__surface__day__day__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/memory.py#L708) | — |

## personas

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/personas` | [`list_personas_api_personas_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/personas.py#L68) | — |
| `POST /api/personas` | [`create_persona_api_personas_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/personas.py#L107) | `CreatePersonaRequest` |
| `DELETE /api/personas/{name}` | [`delete_persona_api_personas__name__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/personas.py#L145) | — |
| `GET /api/personas/{name}` | [`get_persona_api_personas__name__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/personas.py#L86) | — |
| `PUT /api/personas/{name}` | [`update_persona_api_personas__name__put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/personas.py#L126) | `UpdatePersonaRequest` |

## creations

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/creations/drafts/{draft_id}` | [`get_creation_draft_api_creations_drafts__draft_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/creations.py#L78) | — |
| `POST /api/creations/drafts/{draft_id}/approve` | [`approve_creation_draft_api_creations_drafts__draft_id__approve_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/creations.py#L84) | `ApproveCreationRequest` |

## agent-config

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/agent-config/agents` | [`get_agent_config_api_agent_config_agents_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/agent_config.py#L35) | — |
| `GET /api/agent-config/agents/{agent_type}` | [`get_single_agent_config_api_agent_config_agents__agent_type__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/agent_config.py#L46) | — |

## capabilities

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/capabilities/registered` | [`list_registered_capabilities_api_capabilities_registered_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/capabilities.py#L24) | — |
| `GET /api/capabilities/settings` | [`get_capabilities_settings_endpoint_api_capabilities_settings_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/capabilities_settings.py#L27) | — |
| `PUT /api/capabilities/settings` | [`put_capabilities_settings_api_capabilities_settings_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/capabilities_settings.py#L34) | `object` |

## tools

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/tools` | [`list_builtin_tools_api_tools_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/tools.py#L215) | — |

## subagents

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/subagents/backends/options` | [`backend_options_api_subagents_backends_options_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/subagents.py#L62) | — |
| `POST /api/subagents/backends/{kind}/sync` | [`sync_backend_api_subagents_backends__kind__sync_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/subagents.py#L75) | — |
| `GET /api/subagents/connections` | [`list_connections_api_subagents_connections_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/subagents.py#L93) | — |
| `POST /api/subagents/connections` | [`create_connection_api_subagents_connections_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/subagents.py#L123) | `ConnectSubagentRequest` |
| `DELETE /api/subagents/connections/{name}` | [`delete_connection_api_subagents_connections__name__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/subagents.py#L167) | — |
| `POST /api/subagents/connections/{name}/message` | [`message_connection_api_subagents_connections__name__message_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/subagents.py#L195) | `SubagentMessageRequest` |
| `GET /api/subagents/detect` | [`detect_subagents_api_subagents_detect_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/subagents.py#L55) | — |
| `GET /api/subagents/settings` | [`get_settings_api_subagents_settings_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/subagents.py#L286) | — |
| `PUT /api/subagents/settings` | [`update_settings_api_subagents_settings_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/subagents.py#L292) | `SubagentSettingsPayload` |
