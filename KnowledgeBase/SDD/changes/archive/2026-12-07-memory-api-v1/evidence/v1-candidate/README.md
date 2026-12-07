# Доказательства кандидата v1

Это сохранённые журналы частичной приёмки, а не утверждение о готовности релиза. Ограничения и связь с критериями AC-01–AC-16 описаны в [tasks.md](../../tasks.md). Стенды используют вымышленные данные и управляемые ответы модели, кроме локального MiniLM в проверке переключения поиска. Общий стенд фиксирует расширенный образ контрольного извлекателя Memobase для `memory-profile-extraction-worker`; стандартный Compose использует обычный Python-образ. Качество реального модельного извлечения и оставшиеся пробелы критериев не подтверждены.

Все перечисленные команды завершились с exit 0. Закреплённые ID образов принадлежат локальному Docker: они позволяют сверить запущенные образы на том же хосте, но не являются опубликованными registry digest и не гарантируют доступность образов на другой VPS.

| Файл | Что выполнено |
| --- | --- |
| [images.lock.json](images.lock.json) | ID образов кандидата, сверявшиеся сетевыми стендами. |
| [previous-images.lock.json](previous-images.lock.json) | Предыдущий комплект, использованный только при проверке обновления. |
| [http-acceptance.log](http-acceptance.log) | `LOCKED_IMAGES=1 PROFILE_TRANSFER_PYTHON=/tmp/companion-implementation-venv/bin/python RELEASE_IMAGE_LOCK=... sh services/common/tests/run_image_lock_compose.sh`; общая установка, переходы адаптеров, HTTP, два приложения, 11 временных сценариев и автономный запуск. |
| [http-acceptance-worker-success.log](http-acceptance-worker-success.log) | Повтор общей приёмки на тех же образах после добавления успешной доставки нового claim фоновым worker. Для worker использован расширенный образ Memobase; окно извлечения и модельный ответ подготовлены тестом. |
| [integration.log](integration.log) | `PATH=/tmp/companion-implementation-venv/bin:$PATH sh services/common/tests/run_memory_session_integration.sh`; 190 тестов на исходниках, тестовая PostgreSQL, не на контейнерах релиза. |
| [fence.log](fence.log) | `LOCKED_IMAGES=1 RELEASE_IMAGE_LOCK=... sh services/common/tests/run_hindsight_fence_prototype.sh`; отложенные retain и другие операции, отзыв и обработка двух приложений. |
| [production-worker-images.lock.json](production-worker-images.lock.json), [production-worker-fence.log](production-worker-fence.log) | Тот же стенд ограждения со стандартным Python-образом фонового извлекателя вместо расширенного Memobase. Фоновый процесс доставил новый claim; окно и модельный ответ подготовлены тестом. Другие образы совпадают с `images.lock.json`. |
| [memory-cutover.log](memory-cutover.log) | `RELEASE_IMAGE_LOCK=... sh services/common/tests/run_engine_cutover_compose.sh`; Hindsight → pgvector → Hindsight и локальный MiniLM. |
| [restore.log](restore.log) | `RELEASE_IMAGE_LOCK=... sh services/common/tests/run_services_volume_restore.sh`; холодное восстановление. |
| [upgrade.log](upgrade.log) | `OLD_IMAGE_LOCK=... RELEASE_IMAGE_LOCK=... sh services/common/tests/run_release_upgrade_compose.sh`; обновление и откат к холодному снимку. PostgreSQL и Hindsight не обновлялись; откат не содержит записей после снимка. |

Указанные в командах lock-файлы соответствуют сохранённым здесь `images.lock.json` и `previous-images.lock.json`. При повторном запуске зависимости и образы должны быть доступны в локальной среде. Содержимое журналов сохранено без изменений; они относятся к указанным сценариям и конкретному комплекту, а не ко всем будущим сборкам.

Целостность копий проверяется командой `shasum -a 256 -c SHA256SUMS` из этого каталога. Контрольные суммы подтверждают неизменность сохранённых файлов, но сами по себе не подтверждают происхождение образов или успешность проверок.
