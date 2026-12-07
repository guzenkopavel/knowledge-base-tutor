# Проверки сборки с явными зависимостями

Кандидат после закрепления `requests==2.34.2` и `pydantic==2.14.4`. Все указанные ниже команды завершились с exit 0. Ограничения и незакрытые требования см. в [tasks.md](../../tasks.md); эти результаты сами по себе не означают принятия релиза.

| Файл | Проверка |
| --- | --- |
| [images.lock.json](images.lock.json) | ID нового комплекта на локальном Docker; общий стенд использует расширенный worker Memobase. |
| [http-acceptance.log](http-acceptance.log) | `LOCKED_IMAGES=1 PROFILE_TRANSFER_PYTHON=/tmp/companion-implementation-venv/bin/python RELEASE_IMAGE_LOCK_OUT=... sh services/common/tests/run_image_lock_compose.sh`: общая HTTP-приёмка, переходы адаптеров, автономность сервисов и временные сценарии. |
| [restore.log](restore.log) | `RELEASE_IMAGE_LOCK=... sh services/common/tests/run_services_volume_restore.sh`: холодное восстановление. |
| [upgrade.log](upgrade.log) | `OLD_IMAGE_LOCK=... RELEASE_IMAGE_LOCK=... sh services/common/tests/run_release_upgrade_compose.sh`: обновление с [предыдущего комплекта](../v1-candidate/previous-images.lock.json) и холодный откат. После снимка записи откатом не сохраняются; PostgreSQL и Hindsight не обновлялись. |
| [memory-cutover.log](memory-cutover.log) | `RELEASE_IMAGE_LOCK=... sh services/common/tests/run_engine_cutover_compose.sh`: переход Hindsight → pgvector → Hindsight и семантический поиск с локальным MiniLM. |
| [production-worker-images.lock.json](production-worker-images.lock.json), [production-worker-fence.log](production-worker-fence.log) | `LOCKED_IMAGES=1 RELEASE_IMAGE_LOCK=... sh services/common/tests/run_hindsight_fence_prototype.sh`: тот же комплект со стандартным Python-образом извлекателя вместо контрольного Memobase. Успешная доставка claim штатным worker, отложенные операции и восстановление. |

| [profile-legacy-boundary.log](profile-legacy-boundary.log) | `PYTHON=/tmp/companion-implementation-venv/bin/python TEST_IMAGE=<ID postgres из lock> sh services/common/tests/run_profile_transfer_integration.sh services.common.tests.test_profile_transfer_copy_integration.ProfileTransferCopyTest.test_closed_app_copies_to_empty_store_with_portable_history`: интеграционный тест исходников на локальном Python и закреплённом PostgreSQL; граница истории приложения при переносе в занятую базу. |

Стенды используют вымышленные данные, управляемые модельные ответы и подготовленные окна извлечения; они не подтверждают качество настоящей модели. Lock содержит локальные ID образов конкретной архитектуры, а не опубликованные registry digest. Проверка целостности сохранённых файлов: `shasum -a 256 -c SHA256SUMS` из этого каталога. Контрольная сумма не доказывает происхождение образа.
