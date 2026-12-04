# Источник ответа в приложении

В этом примере команда приложения ведёт общий change. После согласования формата обе команды могут работать параллельно.

Status: draft
Spec: spec.md
Design: none
Execution profile: adaptive
Execution scope: change
Evidence profile: normal
Knowledge update: `KnowledgeBase/product/answer-sources.md` и `KnowledgeBase/index.md` — описать, когда приложение покажет источник ответа, и добавить статью в индекс.

## Evidence strategy

- Primary verifier: контрактные примеры для прежнего и нового клиентов с ответами обеих версий сервиса.
- Early verification: проверить на прежнем клиенте, допускает ли его декодер дополнительное поле.
- Escalation: если прежний клиент отклоняет ответ, пересмотреть способ выпуска до включения поля.

## Сверка плана

Готов — обе стороны примера имеют владельцев требований, условие совместимости и проверку.

## Задачи

### T-001: Передать известный источник в ответе сервиса

- Status: pending
- Владелец: services/answers
- Depends on: none
- Covers: KnowledgeBase/SDD/specs/answers/response/spec.md#REQ-1
- Knowledge: KnowledgeBase/architecture/service-contracts.md — обе стороны должны допускать независимый выпуск.
- Boundaries: существующие поля ответа сохраняют свой смысл.
- Done when: сервис передаёт известную ссылку, а для ответа без источника сохраняет прежний формат.
- Verification: проверить на обоих примерах декодер предыдущей версии клиента.

#### Completion

- Changed: pending
- Contract: pending
- Boundaries: pending
- Leading risk: pending
- Evidence: pending
- verify_now: pending

### T-002: Открыть источник из приложения

- Status: pending
- Владелец: apps/client
- Depends on: none
- Covers: KnowledgeBase/SDD/specs/client/answer-view/spec.md#REQ-1
- Knowledge: KnowledgeBase/architecture/service-contracts.md — поставщик может обновиться позже приложения.
- Boundaries: клиент принимает ответ прежней версии сервиса.
- Done when: по полученной ссылке можно перейти, а обычный ответ без ссылки отображается как раньше. Правило доступно через индекс знаний в статье об источниках ответа.
- Verification: использовать два примера ответа из согласованного контракта, со ссылкой и без неё.

#### Completion

- Changed: pending
- Contract: pending
- Boundaries: pending
- Leading risk: pending
- Evidence: pending
- verify_now: pending

### T-FINAL: Final review

- Status: pending
- Depends on: T-001, T-002
- Covers: USR-1, USR-2, KnowledgeBase/SDD/specs/answers/response/spec.md#REQ-1, KnowledgeBase/SDD/specs/client/answer-view/spec.md#REQ-1
- Knowledge: KnowledgeBase/architecture/service-contracts.md
- Boundaries: прежний пользовательский сценарий остаётся доступным.
- Done when: обе версии клиентов ведут себя согласно контракту.
- Verification: сверить diff обеих сторон и результаты контрактных примеров на передаваемой версии.

#### Completion

- Changed: pending
- Contract: pending
- Boundaries: pending
- Leading risk: pending
- Evidence: pending
- Knowledge result: pending
- Verdict: pending

### T-ARCHIVE: Перенести требования и закрыть изменение

- Status: pending
- Depends on: T-FINAL
- Archive path: none
