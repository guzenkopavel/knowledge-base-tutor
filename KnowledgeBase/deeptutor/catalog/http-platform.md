---
type: reference
title: "DeepTutor · HTTP · Платформа, учётные записи и расширения"
description: "В разделе 109 операций. [Все разделы](http.md). Последний столбец показывает схему тела или формат загрузки. Параметры пути, запроса и права проверяйте в обработчике и OpenAPI."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/web/contracts/schema/openapi.json
---

# HTTP · Платформа, учётные записи и расширения

[Справочник DeepTutor](../index.md) · [Как читать и обновлять](../evidence.md) · 1.7.7 · `37d9d984`

В разделе 109 операций. [Все разделы](http.md). Последний столбец показывает схему тела или формат загрузки. Параметры пути, запроса и права проверяйте в обработчике и OpenAPI.

## system

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/system/memory` | [`get_memory_usage_api_system_memory_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/system.py#L405) | — |
| `GET /api/system/runtime` | [`get_runtime_status_api_system_runtime_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/system.py#L116) | — |
| `GET /api/system/status` | [`get_system_status_api_system_status_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/system.py#L318) | — |
| `POST /api/system/test/embeddings` | [`test_embeddings_connection_api_system_test_embeddings_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/system.py#L527) | — |
| `POST /api/system/test/llm` | [`test_llm_connection_api_system_test_llm_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/system.py#L459) | — |
| `POST /api/system/test/search` | [`test_search_connection_api_system_test_search_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/system.py#L584) | — |
| `GET /api/system/update` | [`get_update_status_api_system_update_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/system.py#L236) | — |
| `POST /api/system/update` | [`request_managed_update_api_system_update_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/system.py#L263) | `ManagedUpdateRequest` |
| `POST /api/system/update/check` | [`check_for_update_api_system_update_check_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/system.py#L243) | — |
| `GET /api/system/update/job` | [`get_update_job_api_system_update_job_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/system.py#L258) | — |
| `PUT /api/system/update/settings` | [`update_check_settings_api_system_update_settings_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/system.py#L250) | `UpdateSettingsRequest` |

## auth

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/auth/avatar/{user_id}` | [`get_avatar_image_api_auth_avatar__user_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1477) | — |
| `POST /api/auth/device-login` | [`device_login_api_auth_device_login_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1001) | `DeviceLoginRequest` |
| `POST /api/auth/device/heartbeat` | [`device_heartbeat_api_auth_device_heartbeat_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1204) | — |
| `GET /api/auth/devices` | [`list_devices_api_auth_devices_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1560) | — |
| `POST /api/auth/devices` | [`issue_device_api_auth_devices_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1578) | `DeviceCredentialCreateRequest` |
| `DELETE /api/auth/devices/{device_credential_id}` | [`revoke_device_api_auth_devices__device_credential_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1618) | — |
| `GET /api/auth/is_first_user` | [`check_is_first_user_api_auth_is_first_user_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1324) | — |
| `POST /api/auth/login` | [`login_api_auth_login_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L935) | `LoginRequest` |
| `POST /api/auth/logout` | [`logout_api_auth_logout_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1236) | — |
| `GET /api/auth/openai-codex/callback` | [`receive_codex_oauth_callback_api_auth_openai_codex_callback_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L851) | — |
| `GET /api/auth/profile` | [`get_profile_api_auth_profile_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1365) | — |
| `PUT /api/auth/profile` | [`update_profile_api_auth_profile_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1384) | `UpdateProfileRequest` |
| `DELETE /api/auth/profile/avatar` | [`remove_avatar_api_auth_profile_avatar_delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1463) | — |
| `PUT /api/auth/profile/avatar` | [`upload_avatar_api_auth_profile_avatar_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1405) | `multipart/form-data` |
| `GET /api/auth/profile/learner-profile` | [`get_current_learner_profile_api_auth_profile_learner_profile_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1664) | — |
| `PUT /api/auth/profile/learner-profile` | [`put_current_learner_profile_api_auth_profile_learner_profile_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1672) | `LearnerProfileRequest` |
| `PUT /api/auth/profile/password` | [`change_password_api_auth_profile_password_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1516) | `ChangePasswordRequest` |
| `POST /api/auth/register` | [`register_api_auth_register_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1247) | `RegisterRequest` |
| `POST /api/auth/session-handoff` | [`create_session_handoff_api_auth_session_handoff_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1032) | `SessionHandoffCreateRequest` |
| `POST /api/auth/session-handoff/complete` | [`complete_session_handoff_api_auth_session_handoff_complete_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1143) | `SessionHandoffCompleteRequest` |
| `POST /api/auth/session-handoff/exchange` | [`exchange_session_handoff_api_auth_session_handoff_exchange_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1109) | `SessionHandoffExchangeRequest` |
| `GET /api/auth/status` | [`auth_status_api_auth_status_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L880) | — |
| `GET /api/auth/users` | [`get_users_api_auth_users_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1641) | — |
| `POST /api/auth/users` | [`admin_create_user_api_auth_users_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1845) | `AdminCreateUserRequest` |
| `POST /api/auth/users/batch-delete` | [`batch_remove_users_api_auth_users_batch_delete_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L2014) | `AdminBatchDeleteRequest` |
| `POST /api/auth/users/import` | [`admin_import_users_api_auth_users_import_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1859) | `multipart/form-data` |
| `DELETE /api/auth/users/{username}` | [`remove_user_api_auth_users__username__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L2002) | — |
| `GET /api/auth/users/{username}/learner-profile` | [`get_learner_profile_api_auth_users__username__learner_profile_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1697) | — |
| `PUT /api/auth/users/{username}/learner-profile` | [`put_learner_profile_api_auth_users__username__learner_profile_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L1712) | `LearnerProfileRequest` |
| `PUT /api/auth/users/{username}/password` | [`admin_reset_password_api_auth_users__username__password_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L2064) | `AdminResetPasswordRequest` |
| `PUT /api/auth/users/{username}/role` | [`update_user_role_api_auth_users__username__role_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/auth.py#L2041) | `SetRoleRequest` |

## multi-user

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/multi-user/admin/books` | [`admin_books_api_multi_user_admin_books_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L384) | — |
| `GET /api/multi-user/admin/resources` | [`admin_resources_api_multi_user_admin_resources_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L363) | — |
| `POST /api/multi-user/admin/skills/install` | [`admin_install_skill_api_multi_user_admin_skills_install_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L880) | `SkillInstallPayload` |
| `GET /api/multi-user/guardians` | [`list_guardian_relationships_api_multi_user_guardians_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L391) | — |
| `POST /api/multi-user/guardians` | [`authorize_guardian_relationship_api_multi_user_guardians_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L404) | `GuardianAuthorizationPayload` |
| `DELETE /api/multi-user/guardians/{relationship_id}` | [`revoke_guardian_relationship_api_multi_user_guardians__relationship_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L436) | — |
| `POST /api/multi-user/learners/{learner_user_id}/credentials/reset` | [`reset_learner_credentials_api_multi_user_learners__learner_user_id__credentials_reset_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L751) | `GuardianCredentialResetPayload` |
| `GET /api/multi-user/learners/{learner_user_id}/guardian-report` | [`guardian_report_api_multi_user_learners__learner_user_id__guardian_report_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L498) | — |
| `GET /api/multi-user/learners/{learner_user_id}/materials` | [`guardian_material_catalog_api_multi_user_learners__learner_user_id__materials_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L548) | — |
| `PUT /api/multi-user/learners/{learner_user_id}/materials` | [`assign_guardian_materials_api_multi_user_learners__learner_user_id__materials_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L578) | `GuardianMaterialsPayload` |
| `GET /api/multi-user/learners/{learner_user_id}/restrictions` | [`get_guardian_restrictions_api_multi_user_learners__learner_user_id__restrictions_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L646) | — |
| `PUT /api/multi-user/learners/{learner_user_id}/restrictions` | [`put_guardian_restrictions_api_multi_user_learners__learner_user_id__restrictions_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L669) | `GuardianRestrictionsPayload` |
| `GET /api/multi-user/me/guardianships` | [`my_guardianships_api_multi_user_me_guardianships_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L459) | — |
| `DELETE /api/multi-user/me/guardianships/{relationship_id}` | [`revoke_my_guardianship_api_multi_user_me_guardianships__relationship_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L473) | — |
| `GET /api/multi-user/users` | [`multi_user_list_users_api_multi_user_users_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L937) | — |
| `GET /api/multi-user/users/{user_id}/book-permission` | [`get_user_book_permission_api_multi_user_users__user_id__book_permission_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L829) | — |
| `PUT /api/multi-user/users/{user_id}/book-permission` | [`put_user_book_permission_api_multi_user_users__user_id__book_permission_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L847) | `BookPermissionPayload` |
| `GET /api/multi-user/users/{user_id}/grants` | [`get_user_grants_api_multi_user_users__user_id__grants_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L784) | — |
| `PUT /api/multi-user/users/{user_id}/grants` | [`put_user_grants_api_multi_user_users__user_id__grants_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py#L790) | `GrantPayload` |

## plugins

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/plugins/catalog` | [`plugin_catalog_api_plugins_catalog_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L299) | — |
| `GET /api/plugins/extensions` | [`list_extensions_api_plugins_extensions_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L168) | — |
| `GET /api/plugins/state` | [`plugin_state_api_plugins_state_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L304) | — |
| `POST /api/plugins/{plugin_id}/approve` | [`approve_plugin_api_plugins__plugin_id__approve_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L317) | `ApprovalRequest` |
| `POST /api/plugins/{plugin_id}/disable` | [`disable_plugin_api_plugins__plugin_id__disable_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L337) | — |
| `POST /api/plugins/{plugin_id}/enable` | [`enable_plugin_api_plugins__plugin_id__enable_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L329) | — |
| `GET /api/plugins/{plugin_id}/info` | [`plugin_info_api_plugins__plugin_id__info_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L309) | — |
| `POST /api/plugins/{plugin_id}/install` | [`install_plugin_api_plugins__plugin_id__install_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L345) | `InstallRequest` |
| `DELETE /api/plugins/{plugin_id}/installation` | [`uninstall_plugin_api_plugins__plugin_id__installation_delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L370) | — |
| `GET /api/plugins/{plugin_id}/pages/{extension_id}` | [`redirect_plugin_frontend_page_api_plugins__plugin_id__pages__extension_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L173) | — |
| `GET /api/plugins/{plugin_id}/pages/{extension_id}/` | [`get_plugin_frontend_page_api_plugins__plugin_id__pages__extension_id___get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L184) | — |
| `GET /api/plugins/{plugin_id}/pages/{extension_id}/assets/{asset_path}` | [`get_plugin_frontend_asset_api_plugins__plugin_id__pages__extension_id__assets__asset_path__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L209) | — |
| `POST /api/plugins/{plugin_id}/rollback` | [`rollback_plugin_api_plugins__plugin_id__rollback_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L361) | — |
| `DELETE /api/plugins/{plugin_id}/{plugin_path}` | [`dispatch_plugin_route_delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L235) | — |
| `GET /api/plugins/{plugin_id}/{plugin_path}` | [`dispatch_plugin_route_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L235) | — |
| `PATCH /api/plugins/{plugin_id}/{plugin_path}` | [`dispatch_plugin_route_patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L235) | — |
| `POST /api/plugins/{plugin_id}/{plugin_path}` | [`dispatch_plugin_route_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L235) | — |
| `PUT /api/plugins/{plugin_id}/{plugin_path}` | [`dispatch_plugin_route_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/plugins.py#L235) | — |

## modules

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/modules` | [`list_modules_api_modules_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/modules.py#L10) | — |

## skills

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `POST /api/skills/create` | [`create_skill_api_skills_create_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/skills.py#L224) | `CreateSkillRequest` |
| `GET /api/skills/hub/catalog` | [`hub_catalog_api_skills_hub_catalog_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/skills.py#L153) | — |
| `GET /api/skills/hub/detail` | [`hub_detail_api_skills_hub_detail_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/skills.py#L179) | — |
| `POST /api/skills/install` | [`install_skill_api_skills_install_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/skills.py#L243) | `InstallSkillRequest` |
| `GET /api/skills/list` | [`list_skills_api_skills_list_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/skills.py#L132) | — |
| `POST /api/skills/tags/create` | [`create_tag_api_skills_tags_create_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/skills.py#L91) | `CreateTagRequest` |
| `GET /api/skills/tags/list` | [`list_tags_api_skills_tags_list_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/skills.py#L85) | — |
| `DELETE /api/skills/tags/{tag}` | [`delete_tag_api_skills_tags__tag__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/skills.py#L117) | — |
| `PUT /api/skills/tags/{tag}` | [`rename_tag_api_skills_tags__tag__put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/skills.py#L103) | `RenameTagRequest` |
| `DELETE /api/skills/{name}` | [`delete_skill_api_skills__name__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/skills.py#L304) | — |
| `GET /api/skills/{name}` | [`get_skill_api_skills__name__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/skills.py#L200) | — |
| `PUT /api/skills/{name}` | [`update_skill_api_skills__name__put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/skills.py#L280) | `UpdateSkillRequest` |

## space

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/space/cli-apps/apps` | [`list_apps_api_space_cli_apps_apps_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/space_cli_apps.py#L61) | — |
| `DELETE /api/space/cli-apps/apps/{app_id}` | [`uninstall_api_space_cli_apps_apps__app_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/space_cli_apps.py#L162) | — |
| `PUT /api/space/cli-apps/apps/{app_id}/enabled` | [`set_enabled_api_space_cli_apps_apps__app_id__enabled_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/space_cli_apps.py#L87) | `EnabledPayload` |
| `GET /api/space/cli-apps/catalog` | [`get_catalog_api_space_cli_apps_catalog_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/space_cli_apps.py#L109) | — |
| `POST /api/space/cli-apps/catalog/{app_id}/install` | [`install_api_space_cli_apps_catalog__app_id__install_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/space_cli_apps.py#L135) | — |
| `GET /api/space/mcp/catalog` | [`get_catalog_api_space_mcp_catalog_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/space_mcp.py#L339) | — |
| `POST /api/space/mcp/catalog/{entry_id}/install` | [`install_catalog_entry_api_space_mcp_catalog__entry_id__install_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/space_mcp.py#L371) | `InstallPayload` |
| `GET /api/space/mcp/oauth/callback` | [`oauth_callback_api_space_mcp_oauth_callback_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/space_mcp.py#L210) | — |
| `GET /api/space/mcp/servers` | [`list_servers_api_space_mcp_servers_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/space_mcp.py#L92) | — |
| `DELETE /api/space/mcp/servers/{name}` | [`remove_server_api_space_mcp_servers__name__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/space_mcp.py#L159) | — |
| `PUT /api/space/mcp/servers/{name}` | [`upsert_server_api_space_mcp_servers__name__put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/space_mcp.py#L140) | `ServerPayload` |
| `POST /api/space/mcp/servers/{name}/authorize` | [`authorize_server_api_space_mcp_servers__name__authorize_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/space_mcp.py#L171) | — |
| `POST /api/space/mcp/servers/{name}/test` | [`test_server_api_space_mcp_servers__name__test_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/space_mcp.py#L257) | `ServerPayload` |

## live

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /health/live` | [`health_live_health_live_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/main.py#L541) | — |

## ready

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /health/ready` | [`health_ready_health_ready_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/main.py#L546) | — |

## health

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /health` | [`health_ready`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/main.py#L546) | `вне схемы` |

## root

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /` | [`root__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/main.py#L536) | — |
