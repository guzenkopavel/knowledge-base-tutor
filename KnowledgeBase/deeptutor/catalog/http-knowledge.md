---
type: reference
title: "DeepTutor · HTTP · Знания, загрузки и файлы"
description: "В разделе 117 операций. [Все разделы](http.md). Последний столбец показывает схему тела или формат загрузки. Параметры пути, запроса и права проверяйте в обработчике и OpenAPI."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/web/contracts/schema/openapi.json
---

# HTTP · Знания, загрузки и файлы

[Справочник DeepTutor](../index.md) · [Как читать и обновлять](../evidence.md) · 1.7.7 · `37d9d984`

В разделе 117 операций. [Все разделы](http.md). Последний столбец показывает схему тела или формат загрузки. Параметры пути, запроса и права проверяйте в обработчике и OpenAPI.

## knowledge-bases

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/knowledge-bases` | [`list_knowledge_bases_api_knowledge_bases_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2877) | — |
| `POST /api/knowledge-bases` | [`create_knowledge_base_api_knowledge_bases_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3676) | `multipart/form-data` |
| `GET /api/knowledge-bases/configs` | [`get_all_kb_configs_api_knowledge_bases_configs_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2116) | — |
| `POST /api/knowledge-bases/configs/sync` | [`sync_configs_from_metadata_api_knowledge_bases_configs_sync_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2205) | — |
| `POST /api/knowledge-bases/connect-folder` | [`connect_linked_folder_route_api_knowledge_bases_connect_folder_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2354) | `ConnectFolderRequest` |
| `POST /api/knowledge-bases/connect-ima` | [`connect_ima_route_api_knowledge_bases_connect_ima_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2779) | `ConnectImaRequest` |
| `POST /api/knowledge-bases/connect-kiwix` | [`connect_kiwix_route_api_knowledge_bases_connect_kiwix_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2705) | `ConnectKiwixRequest` |
| `POST /api/knowledge-bases/connect-lightrag-server` | [`connect_lightrag_server_route_api_knowledge_bases_connect_lightrag_server_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2456) | `ConnectLightRagServerRequest` |
| `POST /api/knowledge-bases/connect-marginnote4` | [`connect_marginnote4_api_knowledge_bases_connect_marginnote4_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2293) | `ConnectMarginNote4Request` |
| `POST /api/knowledge-bases/connect-obsidian` | [`connect_obsidian_vault_api_knowledge_bases_connect_obsidian_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2255) | `ConnectObsidianRequest` |
| `POST /api/knowledge-bases/connect-weknora` | [`connect_weknora_route_api_knowledge_bases_connect_weknora_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2536) | `ConnectWeKnoraRequest` |
| `GET /api/knowledge-bases/default` | [`get_default_kb_api_knowledge_bases_default_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2219) | — |
| `PUT /api/knowledge-bases/default/{kb_name}` | [`set_default_kb_api_knowledge_bases_default__kb_name__put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2231) | — |
| `POST /api/knowledge-bases/delete` | [`delete_knowledge_base_by_name_api_knowledge_bases_delete_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3519) | `DeleteKnowledgeBaseRequest` |
| `GET /api/knowledge-bases/embedding-usage` | [`get_embedding_usage_api_knowledge_bases_embedding_usage_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1970) | — |
| `GET /api/knowledge-bases/health` | [`health_check_api_knowledge_bases_health_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1440) | — |
| `GET /api/knowledge-bases/kiwix-articles` | [`search_kiwix_articles_api_knowledge_bases_kiwix_articles_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2732) | — |
| `GET /api/knowledge-bases/kiwix-catalog` | [`list_kiwix_catalog_api_knowledge_bases_kiwix_catalog_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2675) | — |
| `GET /api/knowledge-bases/list` | [`list_knowledge_bases_proxy_alias`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3064) | `вне схемы` |
| `POST /api/knowledge-bases/list-ima` | [`list_ima_route_api_knowledge_bases_list_ima_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2623) | `ListImaRequest` |
| `POST /api/knowledge-bases/probe-folder` | [`probe_linked_folder_route_api_knowledge_bases_probe_folder_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2335) | `ProbeFolderRequest` |
| `POST /api/knowledge-bases/probe-ima` | [`probe_ima_route_api_knowledge_bases_probe_ima_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2760) | `ProbeImaRequest` |
| `POST /api/knowledge-bases/probe-kiwix` | [`probe_kiwix_route_api_knowledge_bases_probe_kiwix_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2692) | `KiwixConnectionRequest` |
| `POST /api/knowledge-bases/probe-lightrag-server` | [`probe_lightrag_server_route_api_knowledge_bases_probe_lightrag_server_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2432) | `ProbeLightRagServerRequest` |
| `POST /api/knowledge-bases/probe-weknora` | [`probe_weknora_route_api_knowledge_bases_probe_weknora_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2516) | `ProbeWeKnoraRequest` |
| `PUT /api/knowledge-bases/rag-pipelines/active-model` | [`set_rag_active_model_api_knowledge_bases_rag_pipelines_active_model_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2054) | `ActiveModelUpdate` |
| `GET /api/knowledge-bases/rag-pipelines/graphrag/config` | [`get_graphrag_pipeline_config_api_knowledge_bases_rag_pipelines_graphrag_config_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1708) | — |
| `PUT /api/knowledge-bases/rag-pipelines/graphrag/config` | [`update_graphrag_pipeline_config_api_knowledge_bases_rag_pipelines_graphrag_config_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1720) | `GraphRagConfigUpdate` |
| `POST /api/knowledge-bases/rag-pipelines/graphrag/model-compatibility` | [`test_graphrag_model_compatibility_api_knowledge_bases_rag_pipelines_graphrag_model_compatibility_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2031) | `GraphRagModelCompatibilityRequest` |
| `GET /api/knowledge-bases/rag-pipelines/ima/config` | [`get_ima_pipeline_config_api_knowledge_bases_rag_pipelines_ima_config_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1601) | — |
| `PUT /api/knowledge-bases/rag-pipelines/ima/config` | [`update_ima_pipeline_config_api_knowledge_bases_rag_pipelines_ima_config_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1611) | `ImaConfigUpdate` |
| `GET /api/knowledge-bases/rag-pipelines/lightrag-server/config` | [`get_lightrag_server_pipeline_config_api_knowledge_bases_rag_pipelines_lightrag_server_config_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1858) | — |
| `PUT /api/knowledge-bases/rag-pipelines/lightrag-server/config` | [`update_lightrag_server_pipeline_config_api_knowledge_bases_rag_pipelines_lightrag_server_config_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1868) | `LightRagServerConfigUpdate` |
| `GET /api/knowledge-bases/rag-pipelines/lightrag/config` | [`get_lightrag_pipeline_config_api_knowledge_bases_rag_pipelines_lightrag_config_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1772) | — |
| `PUT /api/knowledge-bases/rag-pipelines/lightrag/config` | [`update_lightrag_pipeline_config_api_knowledge_bases_rag_pipelines_lightrag_config_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1794) | `LightRagConfigUpdate` |
| `GET /api/knowledge-bases/rag-pipelines/lightrag/model-options` | [`get_lightrag_model_options_api_knowledge_bases_rag_pipelines_lightrag_model_options_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1784) | — |
| `GET /api/knowledge-bases/rag-pipelines/llamaindex/config` | [`get_llamaindex_pipeline_config_api_knowledge_bases_rag_pipelines_llamaindex_config_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1655) | — |
| `PUT /api/knowledge-bases/rag-pipelines/llamaindex/config` | [`update_llamaindex_pipeline_config_api_knowledge_bases_rag_pipelines_llamaindex_config_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1680) | `LlamaIndexConfigUpdate` |
| `GET /api/knowledge-bases/rag-pipelines/model-options` | [`get_rag_model_options_api_knowledge_bases_rag_pipelines_model_options_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1955) | — |
| `GET /api/knowledge-bases/rag-pipelines/pageindex/config` | [`get_pageindex_pipeline_config_api_knowledge_bases_rag_pipelines_pageindex_config_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1548) | — |
| `PUT /api/knowledge-bases/rag-pipelines/pageindex/config` | [`update_pageindex_pipeline_config_api_knowledge_bases_rag_pipelines_pageindex_config_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1558) | `PageIndexConfigUpdate` |
| `GET /api/knowledge-bases/rag-pipelines/{provider}/preflight` | [`get_rag_pipeline_preflight_api_knowledge_bases_rag_pipelines__provider__preflight_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1890) | — |
| `GET /api/knowledge-bases/rag-providers` | [`get_rag_providers_api_knowledge_bases_rag_providers_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1487) | — |
| `PUT /api/knowledge-bases/rag-providers/{provider}/mode` | [`set_rag_provider_mode_api_knowledge_bases_rag_providers__provider__mode_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L1505) | `ProviderModeUpdate` |
| `GET /api/knowledge-bases/supported-file-types` | [`get_supported_file_types_api_knowledge_bases_supported_file_types_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2092) | — |
| `GET /api/knowledge-bases/tasks/{task_id}/stream` | [`stream_task_logs_api_knowledge_bases_tasks__task_id__stream_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3544) | — |
| `DELETE /api/knowledge-bases/{kb_name}` | [`delete_knowledge_base_api_knowledge_bases__kb_name__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3538) | — |
| `GET /api/knowledge-bases/{kb_name}` | [`get_knowledge_base_details_api_knowledge_bases__kb_name__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3079) | — |
| `GET /api/knowledge-bases/{kb_name}/config` | [`get_kb_config_api_knowledge_bases__kb_name__config_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2129) | — |
| `PUT /api/knowledge-bases/{kb_name}/config` | [`update_kb_config_api_knowledge_bases__kb_name__config_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L2143) | `object` |
| `GET /api/knowledge-bases/{kb_name}/file-preview-text/{filename}` | [`serve_kb_raw_file_text_preview_api_knowledge_bases__kb_name__file_preview_text__filename__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3335) | — |
| `GET /api/knowledge-bases/{kb_name}/files` | [`list_kb_raw_files_api_knowledge_bases__kb_name__files_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3204) | — |
| `POST /api/knowledge-bases/{kb_name}/files/move` | [`move_kb_file_api_knowledge_bases__kb_name__files_move_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3268) | `MoveFilePayload` |
| `DELETE /api/knowledge-bases/{kb_name}/files/{filename}` | [`delete_kb_file_api_knowledge_bases__kb_name__files__filename__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3459) | — |
| `GET /api/knowledge-bases/{kb_name}/files/{filename}` | [`serve_kb_raw_file_api_knowledge_bases__kb_name__files__filename__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3357) | — |
| `POST /api/knowledge-bases/{kb_name}/folders` | [`create_kb_folder_api_knowledge_bases__kb_name__folders_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3254) | `CreateFolderPayload` |
| `POST /api/knowledge-bases/{kb_name}/github-source` | [`add_github_source_api_knowledge_bases__kb_name__github_source_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L5144) | `AddGitHubSourceRequest` |
| `DELETE /api/knowledge-bases/{kb_name}/github-source/{source_id}` | [`remove_github_source_api_knowledge_bases__kb_name__github_source__source_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L5161) | — |
| `GET /api/knowledge-bases/{kb_name}/github-sources` | [`get_github_sources_api_knowledge_bases__kb_name__github_sources_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L5154) | — |
| `GET /api/knowledge-bases/{kb_name}/ima-files` | [`list_ima_kb_files_api_knowledge_bases__kb_name__ima_files_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3164) | — |
| `PUT /api/knowledge-bases/{kb_name}/indexing-policy` | [`update_pending_indexing_policy_api_knowledge_bases__kb_name__indexing_policy_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L4448) | `application/json` |
| `GET /api/knowledge-bases/{kb_name}/indexing-readiness` | [`get_indexing_readiness_api_knowledge_bases__kb_name__indexing_readiness_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L4519) | — |
| `GET /api/knowledge-bases/{kb_name}/indexing-run` | [`get_indexing_run_api_knowledge_bases__kb_name__indexing_run_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L4497) | — |
| `POST /api/knowledge-bases/{kb_name}/indexing-run/{task_id}/cancel` | [`cancel_indexing_run_api_knowledge_bases__kb_name__indexing_run__task_id__cancel_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L4506) | — |
| `POST /api/knowledge-bases/{kb_name}/link-folder` | [`link_folder_api_knowledge_bases__kb_name__link_folder_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L4883) | `LinkFolderRequest` |
| `GET /api/knowledge-bases/{kb_name}/linked-folders` | [`get_linked_folders_api_knowledge_bases__kb_name__linked_folders_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L4913) | — |
| `DELETE /api/knowledge-bases/{kb_name}/linked-folders/{folder_id}` | [`unlink_folder_api_knowledge_bases__kb_name__linked_folders__folder_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L4929) | — |
| `GET /api/knowledge-bases/{kb_name}/progress` | [`get_progress_api_knowledge_bases__kb_name__progress_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L4550) | — |
| `POST /api/knowledge-bases/{kb_name}/progress/clear` | [`clear_progress_api_knowledge_bases__kb_name__progress_clear_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L4568) | — |
| `POST /api/knowledge-bases/{kb_name}/reindex` | [`reindex_knowledge_base_api_knowledge_bases__kb_name__reindex_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L4265) | `application/x-www-form-urlencoded` |
| `GET /api/knowledge-bases/{kb_name}/reindex-config` | [`get_reindex_config_api_knowledge_bases__kb_name__reindex_config_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L4249) | — |
| `POST /api/knowledge-bases/{kb_name}/retry` | [`retry_knowledge_base_api_knowledge_bases__kb_name__retry_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L4462) | — |
| `GET /api/knowledge-bases/{kb_name}/source-page` | [`kb_source_page_api_knowledge_bases__kb_name__source_page_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3429) | — |
| `POST /api/knowledge-bases/{kb_name}/sync-folder/{folder_id}` | [`sync_folder_api_knowledge_bases__kb_name__sync_folder__folder_id__post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L4948) | — |
| `POST /api/knowledge-bases/{kb_name}/sync-github` | [`sync_github_sources_api_knowledge_bases__kb_name__sync_github_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L5170) | — |
| `POST /api/knowledge-bases/{kb_name}/sync-web` | [`sync_web_sources_api_knowledge_bases__kb_name__sync_web_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L5344) | — |
| `POST /api/knowledge-bases/{kb_name}/upload` | [`upload_files_api_knowledge_bases__kb_name__upload_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3556) | `multipart/form-data` |
| `GET /api/knowledge-bases/{kb_name}/visual-assets/{asset_id}` | [`serve_kb_visual_asset_api_knowledge_bases__kb_name__visual_assets__asset_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3374) | — |
| `GET /api/knowledge-bases/{kb_name}/visual-coverage` | [`kb_visual_coverage_api_knowledge_bases__kb_name__visual_coverage_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3407) | — |
| `POST /api/knowledge-bases/{kb_name}/web-source` | [`add_web_source_api_knowledge_bases__kb_name__web_source_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L5199) | `AddWebSourceRequest` |
| `GET /api/knowledge-bases/{kb_name}/web-source-sync` | [`get_web_source_sync_jobs_api_knowledge_bases__kb_name__web_source_sync_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L5233) | — |
| `DELETE /api/knowledge-bases/{kb_name}/web-source/{source_id}` | [`remove_web_source_api_knowledge_bases__kb_name__web_source__source_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L5218) | — |
| `POST /api/knowledge-bases/{kb_name}/web-source/{source_id}/cancel` | [`cancel_web_source_sync_api_knowledge_bases__kb_name__web_source__source_id__cancel_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L5299) | — |
| `GET /api/knowledge-bases/{kb_name}/web-source/{source_id}/pairings` | [`get_web_source_pairings_api_knowledge_bases__kb_name__web_source__source_id__pairings_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L5245) | — |
| `POST /api/knowledge-bases/{kb_name}/web-source/{source_id}/retry` | [`retry_web_source_sync_api_knowledge_bases__kb_name__web_source__source_id__retry_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L5315) | — |
| `PUT /api/knowledge-bases/{kb_name}/web-source/{source_id}/schedule` | [`update_web_source_schedule_api_knowledge_bases__kb_name__web_source__source_id__schedule_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L5272) | `WebSourceScheduleUpdate` |
| `GET /api/knowledge-bases/{kb_name}/web-sources` | [`get_web_sources_api_knowledge_bases__kb_name__web_sources_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L5211) | — |

## marginnote4

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/marginnote4/devices` | [`list_devices_api_marginnote4_devices_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/marginnote4.py#L177) | — |
| `DELETE /api/marginnote4/devices/{device_id}` | [`revoke_device_api_marginnote4_devices__device_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/marginnote4.py#L194) | — |
| `POST /api/marginnote4/heartbeat` | [`heartbeat_api_marginnote4_heartbeat_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/marginnote4.py#L267) | — |
| `POST /api/marginnote4/pair` | [`pair_device_api_marginnote4_pair_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/marginnote4.py#L149) | `PairRequest` |
| `GET /api/marginnote4/status` | [`status_api_marginnote4_status_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/marginnote4.py#L203) | — |
| `POST /api/marginnote4/sync` | [`sync_objects_api_marginnote4_sync_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/marginnote4.py#L217) | `SyncRequest` |

## imports

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/imports/chat-history` | [`list_imported_chat_history_api_imports_chat_history_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/imports.py#L139) | — |
| `POST /api/imports/chat-history` | [`import_chat_history_api_imports_chat_history_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/imports.py#L74) | `ChatHistoryImportRequest` |

## attachments

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /files/attachments/{session_id}/{attachment_id}/{filename}` | [`get_attachment_files_attachments__session_id___attachment_id___filename__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/attachments.py#L40) | — |
| `HEAD /files/attachments/{session_id}/{attachment_id}/{filename}` | [`get_attachment`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/attachments.py#L40) | `вне схемы` |

## library

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /files/library/` | [`library_list · list_library_files`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/file_library.py#L54) | — |
| `POST /files/library/` | [`library_add · add_library_file`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/file_library.py#L64) | `multipart/form-data` |
| `GET /files/library/search` | [`library_search · search_library_files`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/file_library.py#L85) | — |
| `DELETE /files/library/{file_id}` | [`library_delete · delete_library_file`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/file_library.py#L148) | — |
| `GET /files/library/{file_id}` | [`library_get · get_library_file`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/file_library.py#L94) | — |
| `GET /files/library/{file_id}/download` | [`library_download · download_library_file`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/file_library.py#L106) | — |
| `HEAD /files/library/{file_id}/download` | [`library_download_head · download_library_file_head`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/file_library.py#L133) | — |
| `POST /files/library/{file_id}/restore` | [`library_restore · restore_library_file`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/file_library.py#L160) | — |

## outputs

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /files/outputs/{output_path}` | [`read_output_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/outputs.py#L87) | — |
| `HEAD /files/outputs/{output_path}` | [`read_output_head`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/outputs.py#L87) | — |

## file-preview

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/file-preview/pdf` | [`preview_office_source_api_file_preview_pdf_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/file_preview.py#L186) | — |
| `POST /api/file-preview/pdf` | [`preview_office_upload_api_file_preview_pdf_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/file_preview.py#L194) | `multipart/form-data` |

## workspace-items

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /files/workspace-items/{workspace_id}/{workspace_item_id}` | [`read_workspace_item_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L363) | — |
| `HEAD /files/workspace-items/{workspace_id}/{workspace_item_id}` | [`read_workspace_item_head`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/workspace.py#L363) | — |
| `POST /files/workspace-items/{workspace_id}/{workspace_item_id}/clean-render-cache` | [`clean_render_cache_files_workspace_items__workspace_id___workspace_item_id__clean_render_cache_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/render_storage.py#L73) | `RenderCleanupPayload` |
| `GET /files/workspace-items/{workspace_id}/{workspace_item_id}/file-storage` | [`chat_output_file_storage_files_workspace_items__workspace_id___workspace_item_id__file_storage_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/render_storage.py#L137) | — |
| `POST /files/workspace-items/{workspace_id}/{workspace_item_id}/remove-generated-output` | [`remove_chat_output_file_files_workspace_items__workspace_id___workspace_item_id__remove_generated_output_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/render_storage.py#L157) | `GeneratedOutputCleanupPayload` |
| `GET /files/workspace-items/{workspace_id}/{workspace_item_id}/render-storage` | [`render_storage_files_workspace_items__workspace_id___workspace_item_id__render_storage_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/render_storage.py#L56) | — |
| `POST /files/workspace-items/{workspace_id}/{workspace_item_id}/reveal` | [`reveal_render_file_files_workspace_items__workspace_id___workspace_item_id__reveal_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/render_storage.py#L113) | — |
| `POST /files/workspace-items/{workspace_id}/{workspace_item_id}/reveal-generated-output` | [`reveal_chat_output_file_files_workspace_items__workspace_id___workspace_item_id__reveal_generated_output_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/render_storage.py#L196) | — |
