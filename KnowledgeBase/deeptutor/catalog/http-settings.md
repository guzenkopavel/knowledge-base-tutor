---
type: reference
title: "DeepTutor · HTTP · Настройки и рабочие области"
description: "В разделе 125 операций. [Все разделы](http.md). Последний столбец показывает схему тела или формат загрузки. Параметры пути, запроса и права проверяйте в обработчике и OpenAPI."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/web/contracts/schema/openapi.json
---

# HTTP · Настройки и рабочие области

[Справочник DeepTutor](../index.md) · [Как читать и обновлять](../evidence.md) · 1.7.7 · `37d9d984`

В разделе 125 операций. [Все разделы](http.md). Последний столбец показывает схему тела или формат загрузки. Параметры пути, запроса и права проверяйте в обработчике и OpenAPI.

## settings

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/settings` | [`get_settings_api_settings_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1017) | — |
| `POST /api/settings/apply` | [`apply_catalog_api_settings_apply_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2182) | `application/json` |
| `POST /api/settings/apply/provider` | [`apply_provider_edit_api_settings_apply_provider_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2005) | `ProviderEditPayload` |
| `POST /api/settings/apply/registry` | [`apply_registry_edit_api_settings_apply_registry_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1973) | `RegistryEditPayload` |
| `POST /api/settings/apply/service` | [`apply_catalog_service_api_settings_apply_service_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2085) | `CatalogServicePayload` |
| `GET /api/settings/catalog` | [`get_catalog_api_settings_catalog_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1228) | — |
| `PUT /api/settings/catalog` | [`update_catalog_api_settings_catalog_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1961) | `CatalogPayload` |
| `GET /api/settings/chat-attachments` | [`get_chat_attachment_settings_api_settings_chat_attachments_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1355) | — |
| `PUT /api/settings/chat-attachments` | [`update_chat_attachment_settings_api_settings_chat_attachments_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1390) | `ChatAttachmentSettingsUpdate` |
| `PUT /api/settings/chat-response-timeout` | [`update_chat_response_timeout_api_settings_chat_response_timeout_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2398) | `ChatResponseTimeoutUpdate` |
| `GET /api/settings/chat-starters` | [`get_chat_starter_settings_api_settings_chat_starters_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1362) | — |
| `PUT /api/settings/chat-starters` | [`update_chat_starter_settings_api_settings_chat_starters_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1379) | `ChatStarterSettingsUpdate` |
| `GET /api/settings/display` | [`get_display_settings_api_settings_display_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2464) | — |
| `GET /api/settings/document-parsing` | [`get_document_parsing_settings_api_settings_document_parsing_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1528) | — |
| `PUT /api/settings/document-parsing` | [`update_document_parsing_settings_api_settings_document_parsing_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1621) | `DocumentParsingUpdate` |
| `POST /api/settings/document-parsing/docling/test` | [`test_docling_remote_connection_api_settings_document_parsing_docling_test_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1700) | `DoclingRemoteTest` |
| `POST /api/settings/document-parsing/install` | [`start_document_parsing_install_api_settings_document_parsing_install_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1746) | `DocumentParsingInstall` |
| `POST /api/settings/document-parsing/job/cancel` | [`cancel_document_parsing_job_api_settings_document_parsing_job_cancel_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1804) | — |
| `GET /api/settings/document-parsing/job/status` | [`document_parsing_job_status_api_settings_document_parsing_job_status_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1796) | — |
| `POST /api/settings/document-parsing/models/download` | [`start_document_parsing_model_download_api_settings_document_parsing_models_download_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1766) | `DocumentParsingInstall` |
| `POST /api/settings/document-parsing/test` | [`test_document_parsing_api_settings_document_parsing_test_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1670) | `DocumentParsingTest` |
| `POST /api/settings/document-parsing/tika/test` | [`test_tika_remote_connection_api_settings_document_parsing_tika_test_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1728) | `TikaRemoteTest` |
| `DELETE /api/settings/draft` | [`discard_settings_draft_api_settings_draft_delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2176) | — |
| `GET /api/settings/draft` | [`get_settings_draft_api_settings_draft_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2144) | — |
| `PUT /api/settings/draft` | [`update_settings_draft_api_settings_draft_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2158) | `SettingsDraftPayload` |
| `PUT /api/settings/enabled-tools` | [`update_enabled_tools_api_settings_enabled_tools_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2528) | `EnabledToolsUpdate` |
| `POST /api/settings/fetch-models` | [`fetch_models_from_provider_api_settings_fetch_models_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2264) | `FetchModelsPayload` |
| `PUT /api/settings/language` | [`update_language_api_settings_language_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2369) | `LanguageUpdate` |
| `GET /api/settings/llm-options` | [`get_llm_options_api_settings_llm_options_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1954) | — |
| `GET /api/settings/mcp` | [`get_mcp_settings_api_settings_mcp_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mcp_settings.py#L57) | — |
| `PUT /api/settings/mcp` | [`update_mcp_settings_api_settings_mcp_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mcp_settings.py#L68) | `MCPSettingsPayload` |
| `DELETE /api/settings/mcp/servers/{name}` | [`delete_mcp_server_api_settings_mcp_servers__name__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mcp_settings.py#L107) | — |
| `PUT /api/settings/mcp/servers/{name}` | [`upsert_mcp_server_api_settings_mcp_servers__name__put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mcp_settings.py#L81) | `MCPServerConfig` |
| `POST /api/settings/mcp/test` | [`test_mcp_server_api_settings_mcp_test_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/mcp_settings.py#L121) | `MCPServerConfig` |
| `GET /api/settings/mineru` | [`get_mineru_settings_api_settings_mineru_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1488) | — |
| `PUT /api/settings/mineru` | [`update_mineru_settings_api_settings_mineru_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1494) | `MinerUSettingsUpdate` |
| `POST /api/settings/mineru/models/download` | [`start_mineru_models_download_api_settings_mineru_models_download_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1812) | `MinerUModelDownloadPayload` |
| `POST /api/settings/mineru/models/download/cancel` | [`cancel_mineru_models_download_api_settings_mineru_models_download_cancel_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1857) | — |
| `GET /api/settings/mineru/models/download/status` | [`mineru_models_download_status_api_settings_mineru_models_download_status_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1849) | — |
| `POST /api/settings/mineru/test` | [`test_mineru_connection_api_settings_mineru_test_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1865) | `MinerUSettingsUpdate` |
| `POST /api/settings/model-capabilities` | [`resolve_model_capabilities_api_settings_model_capabilities_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2344) | `ModelCapabilitiesQuery` |
| `GET /api/settings/network` | [`get_network_settings_api_settings_network_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1234) | — |
| `PUT /api/settings/network` | [`update_network_settings_api_settings_network_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1240) | `NetworkSettingsUpdate` |
| `GET /api/settings/page-customization` | [`get_page_customization_api_settings_page_customization_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2439) | — |
| `PUT /api/settings/page-customization/chat` | [`update_chat_page_customization_api_settings_page_customization_chat_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2454) | `ChatPageCustomization` |
| `PUT /api/settings/page-customization/learning` | [`update_learning_page_customization_api_settings_page_customization_learning_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2459) | `LearningPageCustomization` |
| `GET /api/settings/presets` | [`get_settings_presets_api_settings_presets_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1563) | — |
| `POST /api/settings/presets/{preset_id}/draft` | [`stage_settings_preset_api_settings_presets__preset_id__draft_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1610) | `SettingsPresetDraftRequest` |
| `GET /api/settings/profile` | [`get_settings_profile_api_settings_profile_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1544) | — |
| `POST /api/settings/profile/diff` | [`diff_settings_profile_api_settings_profile_diff_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1552) | `SettingsProfileImportPayload` |
| `POST /api/settings/providers/codebuddy/auth/cancel` | [`cancel_codebuddy_auth_api_settings_providers_codebuddy_auth_cancel_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1119) | — |
| `POST /api/settings/providers/codebuddy/auth/logout` | [`logout_codebuddy_auth_api_settings_providers_codebuddy_auth_logout_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1125) | — |
| `POST /api/settings/providers/codebuddy/auth/start` | [`start_codebuddy_auth_api_settings_providers_codebuddy_auth_start_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1113) | — |
| `GET /api/settings/providers/codebuddy/auth/status` | [`get_codebuddy_auth_status_api_settings_providers_codebuddy_auth_status_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1107) | — |
| `POST /api/settings/providers/github-copilot/auth/cancel` | [`cancel_github_copilot_auth_api_settings_providers_github_copilot_auth_cancel_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1193) | — |
| `POST /api/settings/providers/github-copilot/auth/logout` | [`logout_github_copilot_auth_api_settings_providers_github_copilot_auth_logout_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1201) | — |
| `POST /api/settings/providers/github-copilot/auth/start` | [`start_github_copilot_auth_api_settings_providers_github_copilot_auth_start_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1185) | — |
| `GET /api/settings/providers/github-copilot/auth/status` | [`get_github_copilot_auth_status_api_settings_providers_github_copilot_auth_status_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1177) | — |
| `POST /api/settings/providers/openai-codex/models/reasoning-effort` | [`update_openai_codex_reasoning_effort_api_settings_providers_openai_codex_models_reasoning_effort_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1209) | `CodexReasoningEffortUpdate` |
| `POST /api/settings/providers/openai-codex/models/refresh` | [`refresh_openai_codex_models_api_settings_providers_openai_codex_models_refresh_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1098) | — |
| `POST /api/settings/providers/openai-codex/oauth/cancel` | [`cancel_openai_codex_oauth_api_settings_providers_openai_codex_oauth_cancel_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1080) | — |
| `POST /api/settings/providers/openai-codex/oauth/complete` | [`complete_openai_codex_oauth_api_settings_providers_openai_codex_oauth_complete_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1060) | `CodexOAuthCallbackPayload` |
| `POST /api/settings/providers/openai-codex/oauth/logout` | [`logout_openai_codex_oauth_api_settings_providers_openai_codex_oauth_logout_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1089) | — |
| `POST /api/settings/providers/openai-codex/oauth/start` | [`start_openai_codex_oauth_api_settings_providers_openai_codex_oauth_start_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1038) | — |
| `GET /api/settings/providers/openai-codex/oauth/status` | [`get_openai_codex_oauth_status_api_settings_providers_openai_codex_oauth_status_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1047) | — |
| `GET /api/settings/readiness` | [`get_settings_readiness_api_settings_readiness_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1534) | — |
| `POST /api/settings/reset` | [`reset_settings_api_settings_reset_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2486) | — |
| `POST /api/settings/services/{service}/preview` | [`preview_service_api_settings_services__service__preview_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2590) | `ServicePreviewPayload` |
| `GET /api/settings/sidebar` | [`get_sidebar_settings_api_settings_sidebar_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2505) | — |
| `PUT /api/settings/sidebar/description` | [`update_sidebar_description_api_settings_sidebar_description_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2516) | `SidebarDescriptionUpdate` |
| `PUT /api/settings/sidebar/nav-order` | [`update_sidebar_nav_order_api_settings_sidebar_nav_order_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2522) | `SidebarNavOrderUpdate` |
| `POST /api/settings/test-provider` | [`test_provider_connection_api_settings_test_provider_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2216) | `ProviderProbePayload` |
| `POST /api/settings/tests/{service}/start` | [`start_service_test_api_settings_tests__service__start_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2629) | `application/json` |
| `POST /api/settings/tests/{service}/{run_id}/cancel` | [`cancel_service_test_api_settings_tests__service___run_id__cancel_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2677) | — |
| `GET /api/settings/tests/{service}/{run_id}/events` | [`stream_service_test_events_api_settings_tests__service___run_id__events_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2648) | — |
| `PUT /api/settings/theme` | [`update_theme_api_settings_theme_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2363) | `ThemeUpdate` |
| `GET /api/settings/themes` | [`get_themes_api_settings_themes_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2492) | — |
| `POST /api/settings/tour/complete` | [`complete_tour_api_settings_tour_complete_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2707) | `application/json` |
| `POST /api/settings/tour/reopen` | [`reopen_tour_api_settings_tour_reopen_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2745) | — |
| `GET /api/settings/tour/status` | [`tour_status_api_settings_tour_status_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2685) | — |
| `GET /api/settings/ui` | [`get_ui_settings_api_settings_ui_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2416) | — |
| `PUT /api/settings/ui` | [`update_ui_settings_api_settings_ui_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2470) | `UISettingsUpdate` |
| `GET /api/settings/usage` | [`get_usage_statistics_api_settings_usage_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2753) | — |
| `GET /api/settings/video-learning` | [`get_video_learning_settings_api_settings_video_learning_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L128) | — |
| `PUT /api/settings/video-learning` | [`update_video_learning_settings_api_settings_video_learning_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L133) | `VideoLearningSettingsRequest` |
| `POST /api/settings/video-learning/test-invidious` | [`test_invidious_api_settings_video_learning_test_invidious_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L141) | `VideoLearningSettingsRequest` |
| `PUT /api/settings/voice-autoplay` | [`update_voice_autoplay_api_settings_voice_autoplay_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2375) | `VoiceAutoplayUpdate` |
| `PUT /api/settings/voice-math-speak` | [`update_voice_math_speak_api_settings_voice_math_speak_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2386) | `VoiceMathSpeakUpdate` |
| `POST /api/settings/voice/preview` | [`preview_voice_api_settings_voice_preview_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2555) | `VoicePreviewPayload` |
| `POST /api/settings/voice/voices` | [`list_voice_choices_api_settings_voice_voices_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L2535) | `VoiceDiscoveryPayload` |
| `GET /api/settings/web-fetch` | [`get_web_fetch_settings_api_settings_web_fetch_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1295) | — |
| `PUT /api/settings/web-fetch` | [`update_web_fetch_settings_api_settings_web_fetch_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/settings.py#L1301) | `WebFetchSettingsUpdate` |
| `GET /api/settings/workspace` | [`get_workspace_settings_api_settings_workspace_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L302) | — |
| `PUT /api/settings/workspace` | [`update_workspace_api_settings_workspace_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L312) | `WorkspacePathPayload` |
| `GET /api/settings/workspace/data/discover` | [`discover_workspace_data_api_settings_workspace_data_discover_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L111) | — |
| `POST /api/settings/workspace/data/export` | [`export_workspace_data_api_settings_workspace_data_export_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L144) | `DataMigrationPayload` |
| `GET /api/settings/workspace/data/exports/{operation_id}` | [`download_workspace_export_api_settings_workspace_data_exports__operation_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L171) | — |
| `POST /api/settings/workspace/data/migrate` | [`migrate_workspace_data_api_settings_workspace_data_migrate_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L131) | `DataMigrationPayload` |
| `GET /api/settings/workspace/data/operations` | [`workspace_data_operations_api_settings_workspace_data_operations_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L156) | — |
| `POST /api/settings/workspace/data/operations/{operation_id}/recover` | [`recover_workspace_migration_api_settings_workspace_data_operations__operation_id__recover_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L164) | — |
| `POST /api/settings/workspace/data/preview` | [`preview_workspace_data_api_settings_workspace_data_preview_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L118) | `DataMigrationPayload` |
| `DELETE /api/settings/workspace/files` | [`delete_file_api_settings_workspace_files_delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace_files.py#L185) | `application/json` |
| `GET /api/settings/workspace/files` | [`list_files_api_settings_workspace_files_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace_files.py#L94) | — |
| `POST /api/settings/workspace/files/folders` | [`post_folder_api_settings_workspace_files_folders_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace_files.py#L119) | `application/json` |
| `DELETE /api/settings/workspace/files/grant` | [`delete_grant_api_settings_workspace_files_grant_delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace_files.py#L113) | — |
| `GET /api/settings/workspace/files/grant` | [`get_grant_api_settings_workspace_files_grant_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace_files.py#L101) | — |
| `POST /api/settings/workspace/files/grant` | [`post_grant_api_settings_workspace_files_grant_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace_files.py#L107) | — |
| `GET /api/settings/workspace/files/preview` | [`get_preview_api_settings_workspace_files_preview_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace_files.py#L219) | — |
| `PATCH /api/settings/workspace/files/rename` | [`patch_rename_api_settings_workspace_files_rename_patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace_files.py#L175) | `application/json` |
| `POST /api/settings/workspace/files/restore` | [`post_restore_api_settings_workspace_files_restore_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace_files.py#L202) | `application/json` |
| `GET /api/settings/workspace/files/trash` | [`get_trash_api_settings_workspace_files_trash_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace_files.py#L195) | — |
| `POST /api/settings/workspace/files/upload` | [`post_upload_api_settings_workspace_files_upload_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace_files.py#L129) | `multipart/form-data` |
| `GET /api/settings/workspace/folders` | [`list_server_folders_api_settings_workspace_folders_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L35) | — |
| `POST /api/settings/workspace/knowledge-bases/move` | [`move_knowledge_base_api_settings_workspace_knowledge_bases_move_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L94) | `KnowledgeMovePayload` |
| `POST /api/settings/workspace/knowledge-bases/preview-move` | [`preview_knowledge_move_api_settings_workspace_knowledge_bases_preview_move_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L87) | `KnowledgeMovePayload` |
| `GET /api/settings/workspace/registrations` | [`list_workspaces_api_settings_workspace_registrations_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L186) | — |
| `POST /api/settings/workspace/registrations` | [`create_workspace_api_settings_workspace_registrations_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L271) | `CreateWorkspacePayload` |
| `POST /api/settings/workspace/registrations/migrate-root` | [`migrate_workspace_root_api_settings_workspace_registrations_migrate_root_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L230) | `WorkspaceMigrationPayload` |
| `GET /api/settings/workspace/registrations/system-snapshot` | [`system_workspace_snapshot_api_settings_workspace_registrations_system_snapshot_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L242) | — |
| `POST /api/settings/workspace/registrations/system-snapshot` | [`system_workspace_snapshot_api_settings_workspace_registrations_system_snapshot_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L242) | — |
| `PATCH /api/settings/workspace/registrations/{workspace_id}` | [`update_registered_workspace_api_settings_workspace_registrations__workspace_id__patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L285) | `UpdateWorkspacePayload` |
| `POST /api/settings/workspace/registrations/{workspace_id}/migrate` | [`migrate_registered_workspace_api_settings_workspace_registrations__workspace_id__migrate_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L235) | `WorkspaceMigrationPayload` |
| `GET /api/settings/workspace/resource-usage` | [`workspace_resource_usage_api_settings_workspace_resource_usage_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L251) | — |
| `GET /api/settings/workspace/resources` | [`workspace_resource_catalog_api_settings_workspace_resources_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L261) | — |
| `POST /api/settings/workspace/validate` | [`validate_workspace_api_settings_workspace_validate_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L307) | `WorkspacePathPayload` |
