---
type: reference
title: "DeepTutor · HTTP · Чтение, книги и медиа"
description: "В разделе 157 операций. [Все разделы](http.md). Последний столбец показывает схему тела или формат загрузки. Параметры пути, запроса и права проверяйте в обработчике и OpenAPI."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/web/contracts/schema/openapi.json
---

# HTTP · Чтение, книги и медиа

[Справочник DeepTutor](../index.md) · [Как читать и обновлять](../evidence.md) · 1.7.7 · `37d9d984`

В разделе 157 операций. [Все разделы](http.md). Последний столбец показывает схему тела или формат загрузки. Параметры пути, запроса и права проверяйте в обработчике и OpenAPI.

## reading

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/reading/epub-pairings` | [`epub_pairings_api_reading_epub_pairings_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1175) | — |
| `POST /api/reading/epub-pairings` | [`create_epub_pairing_api_reading_epub_pairings_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1182) | `EpubPairingRequest` |
| `DELETE /api/reading/epub-pairings/{pairing_id}` | [`remove_epub_pairing_api_reading_epub_pairings__pairing_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1199) | — |
| `GET /api/reading/extensions` | [`list_extensions_api_reading_extensions_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading_extensions.py#L146) | — |
| `POST /api/reading/library/duplicate-check` | [`duplicate_check_api_reading_library_duplicate_check_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L503) | `DuplicateCheckRequest` |
| `POST /api/reading/library/import-urls` | [`import_urls_api_reading_library_import_urls_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L561) | `UrlImportRequest` |
| `POST /api/reading/library/import-zim-article` | [`import_zim_article_api_reading_library_import_zim_article_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L596) | `ZimArticleImportRequest` |
| `GET /api/reading/library/materials` | [`list_library_materials_api_reading_library_materials_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L450) | — |
| `GET /api/reading/materials` | [`list_materials_api_reading_materials_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1047) | — |
| `POST /api/reading/materials` | [`upload_material_api_reading_materials_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1060) | `multipart/form-data` |
| `DELETE /api/reading/materials/{material_id}` | [`delete_material_api_reading_materials__material_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1212) | — |
| `GET /api/reading/materials/{material_id}` | [`get_material_api_reading_materials__material_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1154) | — |
| `GET /api/reading/materials/{material_id}/annotations` | [`list_annotations_api_reading_materials__material_id__annotations_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1426) | — |
| `PUT /api/reading/materials/{material_id}/annotations` | [`save_annotation_api_reading_materials__material_id__annotations_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1521) | `AnnotationPayload` |
| `DELETE /api/reading/materials/{material_id}/annotations/{annotation_id}` | [`delete_annotation_api_reading_materials__material_id__annotations__annotation_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1533) | — |
| `GET /api/reading/materials/{material_id}/assets/{asset_name}` | [`get_snapshot_asset_api_reading_materials__material_id__assets__asset_name__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1365) | — |
| `GET /api/reading/materials/{material_id}/bookmarks` | [`list_bookmarks_api_reading_materials__material_id__bookmarks_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1479) | — |
| `POST /api/reading/materials/{material_id}/bookmarks` | [`add_bookmark_api_reading_materials__material_id__bookmarks_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1491) | `BookmarkPayload` |
| `DELETE /api/reading/materials/{material_id}/bookmarks/{bookmark_id}` | [`delete_bookmark_api_reading_materials__material_id__bookmarks__bookmark_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1508) | — |
| `GET /api/reading/materials/{material_id}/epub-pairing-candidates` | [`epub_pairing_candidates_api_reading_materials__material_id__epub_pairing_candidates_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1164) | — |
| `GET /api/reading/materials/{material_id}/export` | [`export_api_reading_materials__material_id__export_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1546) | — |
| `POST /api/reading/materials/{material_id}/extensions/quiz/answers` | [`submit_quiz_answers_api_reading_materials__material_id__extensions_quiz_answers_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading_extensions.py#L451) | `QuizAnswersPayload` |
| `POST /api/reading/materials/{material_id}/extensions/{extension_id}/actions/{action}` | [`run_extension_action_api_reading_materials__material_id__extensions__extension_id__actions__action__post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading_extensions.py#L200) | `ActionPayload` |
| `GET /api/reading/materials/{material_id}/media` | [`list_material_media_api_reading_materials__material_id__media_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1394) | — |
| `GET /api/reading/materials/{material_id}/media/{name}` | [`get_material_media_api_reading_materials__material_id__media__name__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1404) | — |
| `GET /api/reading/materials/{material_id}/position` | [`get_position_api_reading_materials__material_id__position_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1436) | — |
| `PUT /api/reading/materials/{material_id}/position` | [`save_position_api_reading_materials__material_id__position_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1447) | `PositionPayload` |
| `GET /api/reading/materials/{material_id}/quiz/rewards` | [`list_quiz_rewards_api_reading_materials__material_id__quiz_rewards_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading_extensions.py#L573) | — |
| `GET /api/reading/materials/{material_id}/raw` | [`get_raw_api_reading_materials__material_id__raw_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1332) | — |
| `POST /api/reading/materials/{material_id}/read-aloud` | [`read_material_aloud_api_reading_materials__material_id__read_aloud_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading_extensions.py#L156) | `ReadAloudAudioPayload` |
| `GET /api/reading/materials/{material_id}/render` | [`get_render_api_reading_materials__material_id__render_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1338) | — |
| `POST /api/reading/materials/{material_id}/retry` | [`retry_import_api_reading_materials__material_id__retry_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L680) | — |
| `GET /api/reading/materials/{material_id}/revisions` | [`list_material_revisions_api_reading_materials__material_id__revisions_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1300) | — |
| `GET /api/reading/materials/{material_id}/revisions/{revision}/units/{locator}` | [`get_revision_unit_api_reading_materials__material_id__revisions__revision__units__locator__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1310) | — |
| `GET /api/reading/materials/{material_id}/transcript` | [`get_transcript_api_reading_materials__material_id__transcript_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1243) | — |
| `GET /api/reading/materials/{material_id}/units/{locator}` | [`get_unit_api_reading_materials__material_id__units__locator__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1284) | — |
| `GET /api/reading/supported-formats` | [`supported_formats_api_reading_supported_formats_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1034) | — |
| `GET /api/reading/workspaces` | [`list_workspaces_api_reading_workspaces_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L695) | — |
| `POST /api/reading/workspaces` | [`create_workspace_api_reading_workspaces_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L729) | `WorkspaceCreateRequest` |
| `GET /api/reading/workspaces/index` | [`list_workspace_index_api_reading_workspaces_index_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L706) | — |
| `DELETE /api/reading/workspaces/{workspace_id}` | [`delete_workspace_api_reading_workspaces__workspace_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L786) | — |
| `GET /api/reading/workspaces/{workspace_id}` | [`get_workspace_api_reading_workspaces__workspace_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L744) | — |
| `PATCH /api/reading/workspaces/{workspace_id}` | [`update_workspace_api_reading_workspaces__workspace_id__patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L772) | `WorkspaceUpdateRequest` |
| `GET /api/reading/workspaces/{workspace_id}/ask-hint` | [`get_workspace_ask_hint_api_reading_workspaces__workspace_id__ask_hint_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L759) | — |
| `POST /api/reading/workspaces/{workspace_id}/materials` | [`add_workspace_material_api_reading_workspaces__workspace_id__materials_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L804) | `WorkspaceMaterialRequest` |
| `PUT /api/reading/workspaces/{workspace_id}/materials/order` | [`reorder_workspace_materials_api_reading_workspaces__workspace_id__materials_order_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L818) | `WorkspaceReorderRequest` |
| `DELETE /api/reading/workspaces/{workspace_id}/materials/{material_id}` | [`remove_workspace_material_api_reading_workspaces__workspace_id__materials__material_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L840) | — |
| `PUT /api/reading/workspaces/{workspace_id}/materials/{material_id}/active` | [`activate_workspace_material_api_reading_workspaces__workspace_id__materials__material_id__active_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L830) | — |
| `POST /api/reading/workspaces/{workspace_id}/notebook` | [`capture_reading_to_notebook_api_reading_workspaces__workspace_id__notebook_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L1012) | `NotebookCaptureRequest` |
| `POST /api/reading/workspaces/{workspace_id}/notes/organize` | [`organize_reading_notes_api_reading_workspaces__workspace_id__notes_organize_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L993) | `OrganizeNotesRequest` |
| `GET /api/reading/workspaces/{workspace_id}/sessions` | [`list_reading_sessions_api_reading_workspaces__workspace_id__sessions_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L850) | — |
| `POST /api/reading/workspaces/{workspace_id}/sessions` | [`create_reading_session_api_reading_workspaces__workspace_id__sessions_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L889) | `ReadingSessionCreateRequest` |
| `DELETE /api/reading/workspaces/{workspace_id}/sessions/{session_id}` | [`delete_reading_session_api_reading_workspaces__workspace_id__sessions__session_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L949) | — |
| `PATCH /api/reading/workspaces/{workspace_id}/sessions/{session_id}` | [`rename_reading_session_api_reading_workspaces__workspace_id__sessions__session_id__patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L934) | `ReadingSessionRenameRequest` |
| `POST /api/reading/workspaces/{workspace_id}/sessions/{session_id}/links` | [`link_reading_session_api_reading_workspaces__workspace_id__sessions__session_id__links_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L963) | `ReadingSessionLinkRequest` |
| `DELETE /api/reading/workspaces/{workspace_id}/sessions/{session_id}/links/{target_session_id}` | [`unlink_reading_session_api_reading_workspaces__workspace_id__sessions__session_id__links__target_session_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py#L978) | — |

## books

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/books` | [`list_books_api_books_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L633) | — |
| `POST /api/books` | [`create_book_api_books_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L858) | `CreateBookRequest` |
| `GET /api/books/block-types` | [`block_types_api_books_block_types_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L615) | — |
| `POST /api/books/change-block-type` | [`change_block_type_api_books_change_block_type_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1090) | `ChangeBlockTypeRequest` |
| `POST /api/books/compile-page` | [`compile_page_api_books_compile_page_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L952) | `CompilePageRequest` |
| `POST /api/books/confirm-proposal` | [`confirm_proposal_api_books_confirm_proposal_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L889) | `ConfirmProposalRequest` |
| `POST /api/books/confirm-spine` | [`confirm_spine_api_books_confirm_spine_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L920) | `ConfirmSpineRequest` |
| `POST /api/books/deep-dive` | [`deep_dive_api_books_deep_dive_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1255) | `DeepDiveRequest` |
| `POST /api/books/delete-block` | [`delete_block_api_books_delete_block_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1051) | `DeleteBlockRequest` |
| `GET /api/books/estimate-basis` | [`estimate_basis_api_books_estimate_basis_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L601) | — |
| `GET /api/books/health` | [`health_check_api_books_health_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L596) | — |
| `POST /api/books/insert-block` | [`insert_block_api_books_insert_block_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1020) | `InsertBlockRequest` |
| `POST /api/books/move-block` | [`move_block_api_books_move_block_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1068) | `MoveBlockRequest` |
| `POST /api/books/page-chat-session` | [`set_page_chat_session_api_books_page_chat_session_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1566) | `PageChatSessionRequest` |
| `POST /api/books/pause` | [`pause_book_api_books_pause_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1622) | `PauseBookRequest` |
| `POST /api/books/progress/bookmark` | [`toggle_bookmark_api_books_progress_bookmark_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1441) | `deeptutor__api__routers__book__ProgressRequest` |
| `POST /api/books/progress/visit` | [`mark_visited_api_books_progress_visit_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1431) | `deeptutor__api__routers__book__ProgressRequest` |
| `POST /api/books/quiz-attempt` | [`quiz_attempt_api_books_quiz_attempt_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1285) | `QuizAttemptRequest` |
| `POST /api/books/rebuild` | [`rebuild_book_api_books_rebuild_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1644) | `RebuildBookRequest` |
| `POST /api/books/regenerate-block` | [`regenerate_block_api_books_regenerate_block_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L978) | `RegenerateBlockRequest` |
| `POST /api/books/resume` | [`resume_book_api_books_resume_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1600) | `ResumeBookRequest` |
| `POST /api/books/supplement` | [`supplement_api_books_supplement_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1539) | `SupplementRequest` |
| `POST /api/books/update-block` | [`update_block_api_books_update_block_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1402) | `UpdateBlockRequest` |
| `DELETE /api/books/{book_id}` | [`delete_book_api_books__book_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L842) | — |
| `GET /api/books/{book_id}` | [`get_book_api_books__book_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L781) | — |
| `POST /api/books/{book_id}/chapters` | [`add_chapter_api_books__book_id__chapters_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1135) | `AddChapterRequest` |
| `DELETE /api/books/{book_id}/chapters/{chapter_id}` | [`delete_chapter_api_books__book_id__chapters__chapter_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1201) | — |
| `PATCH /api/books/{book_id}/chapters/{chapter_id}` | [`update_chapter_api_books__book_id__chapters__chapter_id__patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1168) | `UpdateChapterRequest` |
| `POST /api/books/{book_id}/chapters/{chapter_id}/move` | [`move_chapter_api_books__book_id__chapters__chapter_id__move_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1228) | `MoveChapterRequest` |
| `GET /api/books/{book_id}/edits` | [`get_book_edits_api_books__book_id__edits_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L2050) | — |
| `POST /api/books/{book_id}/edits/preview` | [`preview_book_edit_api_books__book_id__edits_preview_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L2039) | `BookEdit` |
| `POST /api/books/{book_id}/edits/{edit_id}/apply` | [`apply_book_edit_api_books__book_id__edits__edit_id__apply_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L2061) | `ApplyBookEditRequest` |
| `POST /api/books/{book_id}/edits/{edit_id}/undo` | [`undo_book_edit_api_books__book_id__edits__edit_id__undo_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L2074) | `ApplyBookEditRequest` |
| `GET /api/books/{book_id}/export` | [`export_book_api_books__book_id__export_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1450) | — |
| `GET /api/books/{book_id}/health` | [`book_health_api_books__book_id__health_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1471) | — |
| `GET /api/books/{book_id}/learning-captures` | [`list_learning_captures_api_books__book_id__learning_captures_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L653) | — |
| `POST /api/books/{book_id}/learning-captures` | [`create_learning_capture_api_books__book_id__learning_captures_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L666) | `LearningCaptureCreateRequest` |
| `PATCH /api/books/{book_id}/learning-captures/{capture_id}` | [`update_learning_capture_api_books__book_id__learning_captures__capture_id__patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L723) | `LearningCaptureUpdateRequest` |
| `GET /api/books/{book_id}/pages/{page_id}` | [`get_page_api_books__book_id__pages__page_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L824) | — |
| `POST /api/books/{book_id}/refresh-fingerprints` | [`refresh_fingerprints_api_books__book_id__refresh_fingerprints_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L1497) | — |
| `GET /api/books/{book_id}/spine` | [`get_spine_api_books__book_id__spine_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/book.py#L815) | — |

## documents

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `GET /api/documents` | [`list_documents_api_documents_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L695) | — |
| `POST /api/documents` | [`create_document_api_documents_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L707) | `CreateDocumentRequest` |
| `POST /api/documents/actions/automark` | [`auto_mark_text_api_documents_actions_automark_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L580) | `AutoMarkRequest` |
| `POST /api/documents/actions/edit` | [`edit_text_api_documents_actions_edit_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L521) | `EditRequest` |
| `POST /api/documents/actions/edit-react` | [`edit_text_react_api_documents_actions_edit_react_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L551) | `ReactEditRequest` |
| `POST /api/documents/actions/edit-react/stream` | [`edit_text_react_stream_api_documents_actions_edit_react_stream_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L566) | `ReactEditRequest` |
| `POST /api/documents/export/docx` | [`export_docx_api_documents_export_docx_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L825) | `ExportDocxRequest` |
| `GET /api/documents/flashcards/export` | [`export_all_flashcards_api_documents_flashcards_export_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L842) | — |
| `GET /api/documents/history` | [`get_history_api_documents_history_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L604) | — |
| `GET /api/documents/history/{operation_id}` | [`get_operation_api_documents_history__operation_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L616) | — |
| `POST /api/documents/import/docx` | [`import_docx_api_documents_import_docx_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L774) | `multipart/form-data` |
| `GET /api/documents/review/due` | [`due_note_cards_api_documents_review_due_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L1075) | — |
| `GET /api/documents/tool-calls/{operation_id}` | [`get_tool_call_api_documents_tool_calls__operation_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L633) | — |
| `DELETE /api/documents/{doc_id}` | [`delete_document_api_documents__doc_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L890) | — |
| `GET /api/documents/{doc_id}` | [`get_document_api_documents__doc_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L853) | — |
| `PUT /api/documents/{doc_id}` | [`update_document_api_documents__doc_id__put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L869) | `UpdateDocumentRequest` |
| `POST /api/documents/{doc_id}/assets` | [`upload_note_asset_api_documents__doc_id__assets_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L966) | `multipart/form-data` |
| `GET /api/documents/{doc_id}/assets/{name}` | [`read_note_asset_api_documents__doc_id__assets__name__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L1000) | — |
| `GET /api/documents/{doc_id}/backlinks` | [`note_backlinks_api_documents__doc_id__backlinks_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L953) | — |
| `POST /api/documents/{doc_id}/clips` | [`append_note_clip_api_documents__doc_id__clips_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L1024) | `ClipRequest` |
| `GET /api/documents/{doc_id}/flashcards/export` | [`export_document_flashcards_api_documents__doc_id__flashcards_export_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L1082) | — |
| `POST /api/documents/{doc_id}/review` | [`grade_note_card_api_documents__doc_id__review_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L1104) | `ReviewCardRequest` |
| `GET /api/documents/{doc_id}/suggestions` | [`note_suggestions_api_documents__doc_id__suggestions_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L907) | — |
| `POST /api/documents/{doc_id}/suggestions` | [`create_note_suggestion_api_documents__doc_id__suggestions_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L1126) | `CreateSuggestionRequest` |
| `POST /api/documents/{doc_id}/suggestions/{suggestion_id}` | [`review_note_suggestion_api_documents__doc_id__suggestions__suggestion_id__post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L938) | `ReviewSuggestionRequest` |
| `GET /api/documents/{doc_id}/threads` | [`note_threads_api_documents__doc_id__threads_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L1156) | — |
| `POST /api/documents/{doc_id}/threads` | [`anchor_note_thread_api_documents__doc_id__threads_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L1202) | `AnchorThreadRequest` |
| `DELETE /api/documents/{doc_id}/threads/{session_id}` | [`delete_note_thread_api_documents__doc_id__threads__session_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py#L1214) | — |

## visualizers

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `POST /api/visualizers/bundled/{visualizer_id}/install` | [`install_bundled_api_visualizers_bundled__visualizer_id__install_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/visualizers.py#L48) | — |
| `POST /api/visualizers/import` | [`import_visualizer_api_visualizers_import_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/visualizers.py#L89) | `multipart/form-data` |
| `GET /api/visualizers/list` | [`list_visualizers_api_visualizers_list_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/visualizers.py#L39) | — |
| `DELETE /api/visualizers/{visualizer_id}` | [`uninstall_visualizer_api_visualizers__visualizer_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/visualizers.py#L79) | — |
| `GET /api/visualizers/{visualizer_id}/assets/{asset_path}` | [`get_visualizer_asset_api_visualizers__visualizer_id__assets__asset_path__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/visualizers.py#L129) | — |
| `POST /api/visualizers/{visualizer_id}/disable` | [`disable_visualizer_api_visualizers__visualizer_id__disable_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/visualizers.py#L69) | — |
| `POST /api/visualizers/{visualizer_id}/enable` | [`enable_visualizer_api_visualizers__visualizer_id__enable_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/visualizers.py#L59) | — |

## video-learning

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `POST /api/video-learning/invidious/account/authorize` | [`authorize_invidious_account_api_video_learning_invidious_account_authorize_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L149) | — |
| `GET /api/video-learning/invidious/account/callback` | [`invidious_account_callback_api_video_learning_invidious_account_callback_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L161) | — |
| `POST /api/video-learning/invidious/account/disconnect` | [`disconnect_invidious_account_api_video_learning_invidious_account_disconnect_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L204) | — |
| `GET /api/video-learning/invidious/account/status` | [`get_invidious_account_status_api_video_learning_invidious_account_status_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L199) | — |
| `GET /api/video-learning/invidious/browse/{kind}` | [`browse_invidious_api_video_learning_invidious_browse__kind__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L179) | — |
| `POST /api/video-learning/materials/resolve` | [`resolve_video_api_video_learning_materials_resolve_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L212) | `ResolveRequest` |
| `GET /api/video-learning/materials/{material_id}` | [`get_video_material_api_video_learning_materials__material_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L226) | — |
| `POST /api/video-learning/materials/{material_id}/mark-suggestions` | [`suggest_video_marks_api_video_learning_materials__material_id__mark_suggestions_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L378) | `MarkSuggestionRequest` |
| `GET /api/video-learning/materials/{material_id}/marks` | [`list_video_marks_api_video_learning_materials__material_id__marks_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L318) | — |
| `POST /api/video-learning/materials/{material_id}/marks` | [`create_video_mark_api_video_learning_materials__material_id__marks_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L336) | `MarkCreateRequest` |
| `DELETE /api/video-learning/materials/{material_id}/marks/{mark_id}` | [`delete_video_mark_api_video_learning_materials__material_id__marks__mark_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L365) | — |
| `GET /api/video-learning/materials/{material_id}/marks/{mark_id}` | [`get_video_mark_api_video_learning_materials__material_id__marks__mark_id__get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L327) | — |
| `PATCH /api/video-learning/materials/{material_id}/marks/{mark_id}` | [`update_video_mark_api_video_learning_materials__material_id__marks__mark_id__patch`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L349) | `MarkPatchRequest` |
| `GET /api/video-learning/materials/{material_id}/notes` | [`list_video_notes_api_video_learning_materials__material_id__notes_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L260) | — |
| `POST /api/video-learning/materials/{material_id}/notes` | [`create_video_note_api_video_learning_materials__material_id__notes_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L284) | `CreateVideoNoteRequest` |
| `GET /api/video-learning/materials/{material_id}/notes.md` | [`export_video_notes_api_video_learning_materials__material_id__notes_md_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L268) | — |
| `DELETE /api/video-learning/materials/{material_id}/notes/{note_id}` | [`delete_video_note_api_video_learning_materials__material_id__notes__note_id__delete`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L309) | — |
| `PUT /api/video-learning/materials/{material_id}/notes/{note_id}` | [`update_video_note_api_video_learning_materials__material_id__notes__note_id__put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L297) | `UpdateVideoNoteRequest` |
| `PUT /api/video-learning/materials/{material_id}/progress` | [`save_video_progress_api_video_learning_materials__material_id__progress_put`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L242) | `deeptutor__api__routers__video_learning__ProgressRequest` |
| `GET /api/video-learning/materials/{material_id}/stream/{format_id}` | [`stream_video_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L518) | — |
| `HEAD /api/video-learning/materials/{material_id}/stream/{format_id}` | [`stream_video_head`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L518) | — |
| `GET /api/video-learning/materials/{material_id}/subtitles.vtt` | [`get_video_subtitles_api_video_learning_materials__material_id__subtitles_vtt_get`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L396) | — |
| `POST /api/video-learning/materials/{material_id}/transcript/refresh` | [`refresh_video_transcript_api_video_learning_materials__material_id__transcript_refresh_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py#L234) | — |

## voice

| Метод и путь | Идентификатор и исходник | Тело запроса |
| --- | --- | --- |
| `POST /api/voice/stt` | [`speech_to_text_api_voice_stt_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/voice.py#L122) | `multipart/form-data` |
| `POST /api/voice/tts` | [`text_to_speech_api_voice_tts_post`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/voice.py#L81) | `TTSRequest` |
