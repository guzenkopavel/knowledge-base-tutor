# Проверка Library и учебных материалов

Проверка охватывает [критерии приёмки](../../KnowledgeBase/SDD/changes/persea-learning-core/spec.md) на границе Library, подготовки материалов и Courses. Она дополняет прохождение Web. Все данные синтетические. Реальные PostgreSQL и HTTP запускаются отдельно от demo. В тестах проверяется конечное состояние через повторное чтение. Для недоступности, гонок, цены и утраты квитанции используются управляемые события и локальный поставщик. Реальный заказ на озвучку не отправлялся.

## Как повторить

Нужны Docker, окружение Courses и [локальный DeepTutor](local-model.md). Для проверки изоляции парсера на Mac используется системный sandbox-exec. Выполнить из корня репозитория в zsh или bash.

```sh
export LEARNING_LAB_TEST=1 COURSES_DB_TIMEOUT=30
git -C "$HOME/.local/share/persea-deeptutor/src" rev-parse HEAD
.venv/bin/python -B -m pytest -q --tb=short services/knowledge_library/tests packages/knowledge-contracts/test_contract.py
.venv/bin/python -B -m pytest -q --tb=short scripts/learning_lab/test_programs.py services/courses/tests/{test_learning_session,test_methods,test_learning_motion,test_appsec_learning,test_learning_publication,test_learning_progress,test_learning_effectiveness,test_learning_profiles}.py
```

DeepTutor закреплён на `37d9d984683e014a17c01751baf391dbe2933eec`. [Проверки подготовки](../../services/knowledge_library/tests/test_authoring.py) загружают настоящие модули чтения документов, структуры книги и временных меток в отдельном процессе с одноразовым HOME. Сетевой доступ и чтение соседнего файла запрещены. В тех же тестах проверяются очистка после ошибки и таймаута, изоляция индекса, происхождение и выбранный фрагмент. Английские формулировки для сверки задаются тестом. Проверяется процесс отказа и исправления перевода, а не качество языковой модели.

## Что подтверждают проверки

| Критерий | Проверяемое поведение и место проверки |
| --- | --- |
| AC-05 | [test_link_without_copy](../../services/knowledge_library/tests/test_catalog.py) разрешает ссылку и отклоняет копию. [test_two_private_shelves_and_revoked_chapter](../../services/knowledge_library/tests/test_revisions.py) проверяет одну главу в двух учебных записях, отдельную заметку, отказ другому ученику и запрет повторного открытия после приостановки источника. Проверки бюджета и отсутствующего основания приведены в AC-22 и AC-43. |
| AC-12 | [test_visual_description_and_multi_resource_graph](../../services/knowledge_library/tests/test_graph.py) находит пять форматов по K1 и две сцены у V1. [test_versions_and_license](../../services/knowledge_library/tests/test_catalog.py) проверяет одновременный повтор импорта и неизменность содержания. |
| AC-13 | [test_two_editions_and_counterexample](../../services/knowledge_library/tests/test_revisions.py) изменяет копию размещений. Для новой версии с новым таймкодом прежнего одобрения недостаточно. После отзыва V1 сохраняется V2. [test_publish](../../services/courses/tests/test_learning_publication.py) проверяет сохранность прежней редакции в Courses. |
| AC-14 | [test_three_projections](../../services/knowledge_library/tests/test_delivery.py) разделяет условие, разбор и ключ. [test_actual_worker_and_selected_source](../../services/knowledge_library/tests/test_authoring.py) отклоняет целую главу и передаёт в DeepTutor только условие. Текстовое описание не проходит одобрение как наблюдение кадра. |
| AC-15 | [test_import_contract_dependency_order_and_visibility](test_programs.py) различает 12–18 тысяч мс записи и 2–4 с опыта. [test_translation_and_subject_visibility](../../services/knowledge_library/tests/test_graph.py) сохраняет одно основание после перевода. [test_graph_reuse_and_unseen_transfer](test_programs.py) сверяет ссылку в двух программах. |
| AC-16 | [test_suggestions_and_rejection](../../services/knowledge_library/tests/test_graph.py) повторяет импорт в обоих порядках. Предложение не обходит отказ «Не видны оси». У другой версии новый фрагмент и собственное решение. [test_counterexample](../../services/courses/tests/test_learning_motion.py) отдельно выявляет ошибку знака скорости. |
| AC-17 | [test_partial_criteria_and_observed_action](../../services/knowledge_library/tests/test_graph.py) подтверждает только заголовок и превью. [Проверки А-17](../../services/courses/tests/test_appsec_learning.py) разделяют сохранность, видимость и авторство. |
| AC-18 | [test_pinned_book_mark_and_retrieval](../../services/knowledge_library/tests/test_authoring.py) различает одинаковые локальные ID в двух книгах. [test_merge_split_and_cycles](../../services/knowledge_library/tests/test_graph.py) проверяет раздельные ID, отмену объединения, историю и чтение прежнего объекта после разделения. |
| AC-19 | [test_no_evidence_no_display](../../services/knowledge_library/tests/test_graph.py) запрещает выдачу черновика, добавляет основание, разрешает объяснение без демонстрации и проверяет потерю основания. [test_late_evidence_watch](../../services/knowledge_library/tests/test_revisions.py) проверяет подписку на это позднее основание. |
| AC-20 | [test_two_editions_and_counterexample](../../services/knowledge_library/tests/test_revisions.py) сначала допускает только сцену. Затем редактор подтверждает контрпример 6 → 8 → 6 м. Размещение шестого класса и K1 сохраняются. |
| AC-21 | [test_correction_and_reuse_of_translation](../../services/knowledge_library/tests/test_budget.py) проверяет общую задачу, отказ при пропуске превью, доступность оригинала и новую версию без удвоения числа оснований. |
| AC-22 | [test_budget_limits_crash_and_lease](../../services/knowledge_library/tests/test_budget.py) объединяет два запроса на озвучку и отменяет один. До увеличения лимита нет вызовов. После имитации потери обработчика подтверждается одна операция на 100 микроединиц с нулевым остатком резерва. |
| AC-23 | [test_stale_after_real_parse](../../services/knowledge_library/tests/test_authoring.py) после обработки создаёт новую редакцию A2 и закрывает исходную. Поздняя квитанция подтверждает расход, публикации нет. Независимые A1 и A3 читаются. [test_suspend_nested_derivative](../../services/knowledge_library/tests/test_revisions.py) проверяет блокировку через две производные. |
| AC-24 | [test_preference_precedence_and_expiry](../../services/courses/tests/test_learning_profiles.py) проверяет просьбу начать с показа, ожидание, окончание встречи и возврат к договорённости. [test_intro_branches_and_recovery_point](test_programs.py) проверяет отдельную самостоятельную пробу. |
| AC-25 | [test_disclosing_audio_and_unavailable_graph](../../services/knowledge_library/tests/test_material_roles.py) проверяет, что раскрывающее ответ аудио, текст и анимация не заменяют чтение графика. |
| AC-26 | [test_training_assistance_is_criterion_scoped](../../services/courses/tests/test_appsec_learning.py) учитывает подсказки таблицы и преподавателя только по видимости. Перенос на отчёт выполняется без них. [test_live_decisions_and_revocations](../../services/courses/tests/test_learning_effectiveness.py) не смешивает разную помощь. |
| AC-28 | [test_live_decisions_and_revocations](../../services/courses/tests/test_learning_effectiveness.py) даёт 12/16 при охвате 16/20 и 6/8 при охвате 8/12. Повторное использование зачёта не дублирует исходную сдачу. Также проверены оспаривание, исправление, отзыв согласия, отсутствие доступа и подавление малой группы. |
| AC-29 | [test_same_revision_different_subjects_and_revocation и test_branch_conflicts](../../services/courses/tests/test_methods.py) проверяют совместное использование M5, предел повторов, раскрытие решения и запрет старой редакции. [test_late_result](../../services/courses/tests/test_learning_session.py) проверяет блокировку шага в PostgreSQL. |
| AC-30 | [test_intro_branches_and_recovery_point](test_programs.py) проверяет путь через показ, разбор и снятие опоры, а также выход в паузу. [test_fresh](../../services/courses/tests/test_learning_motion.py) вычисляет ответы независимо от учебного обработчика. |
| AC-31 | [test_same_interval_distinct_measurements](../../services/knowledge_library/tests/test_material_roles.py) сверяет остановку 1–3 с, путь F2 7 м и проекцию F3 −1,5 м/с. Отказ от диалога переводит на другой пример. |
| AC-32 | [test_consent_and_teacher](../../services/courses/tests/test_learning_session.py) проверяет отказ от подсказки, согласие на тренировку, сохранение черновика, паузу и другого преподавателя. Независимый отчёт проверен отдельно в AC-26. |
| AC-41 | [test_isolation и test_private_derivative_and_binary](../../services/knowledge_library/tests/test_isolation.py) проверяют два приложения, совпадающие ID и ключи операций, счётчики, чтение и производные. |
| AC-42 | [test_unknown_receipt_and_late_revoke](../../services/knowledge_library/tests/test_budget.py) оставляет резерв 100 до сверки. После подтверждения списано 75 один раз, результат заблокирован. Повтор с иным телом проверяет test_concurrent_requests_and_receipts. |
| AC-43 | [test_revocation_after_first_chunk](../../services/knowledge_library/tests/test_delivery.py) проверяет запрет следующей порции и производной до доставки события, сохранение доступа Q. [test_lagging_subscription](../../services/knowledge_library/tests/test_courses_subscription.py) проверяет дубли и восстановление пропуска по снимку. [test_revocation_between_dispatch_intent_and_supplier](../../services/knowledge_library/tests/test_budget.py) предотвращает отправку. [test_late_result](../../services/courses/tests/test_learning_session.py) останавливает проверку без действующего основания. |

## Результат прогона

| Запуск | Результат |
| --- | --- |
| Library и Python-контракт до добавления новых регрессий | 97 прошли за 754,51 с. Единственное предупреждение касается устаревающего интеграционного клиента Starlette с httpx |
| Две редакции, контрпример, вложенная производная, позднее основание, отмена озвучки и новая версия A2 | 5 прошли за 296,78 с |
| Повтор проверок графа и двух личных полок | 8 прошли за 298,89 с |
| График, раскрывающее аудио и независимый пересчёт F2/F3 | 2 прошли за 0,40 с |
| Материалы, сессии, методики, физика, А-17, публикация, прогресс, эффективность и профили Courses | 98 прошли за 298,06 с |

Запуски частично пересекаются. Первые 97 проверок использовали конфигурацию с отдельным подключением PostgreSQL на запрос. После изменений редакционной проверки и подписок затронутые сценарии проверялись повторно. Пул подключений демонстрационного процесса проверяется при запуске стенда отдельно. В тесте личной полки две учебные записи создаются как фикстуры. Чтение материалов идёт через настоящий HTTP Library c назначенным тестовым клиентом, заметки сохраняются в транзакции PostgreSQL с последующим откатом.
