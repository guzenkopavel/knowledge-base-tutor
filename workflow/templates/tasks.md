# <Название изменения>: план

Status: draft
Spec: spec.md
Design: none
Execution profile: adaptive
Execution scope: change
Evidence profile: normal
Knowledge update: {{TODO}} — пути статей в обратных кавычках и ожидаемая правка либо none — причина

## Evidence strategy

- Primary verifier: {{TODO}} (один основной сигнал, область, этап и критерий успеха; none с причиной, если исполнение не нужно)
- Early verification: {{TODO}} (конкретный риск для раннего сигнала либо none)
- Escalation: {{TODO}} (какая новая причина или изменённая область требует повтора/расширения)

## Сверка плана

Не завершена — после составления плана применить `workflow/plan-review.md` и записать «готов — ...» либо «нужны изменения — ...».

## Задачи

### T-001: {{TODO}} (Результат)

- Status: pending
- Depends on: none
- Covers: REQ-1
- Knowledge: none — {{TODO}} (почему концепты базы не применяются)
- Boundaries: {{TODO}} (важные ограничения и сохраняемое поведение)
- Done when: {{TODO}} (наблюдаемый результат)
- Verification: {{TODO}} (выбранный полезный сигнал или причина отложить до финала)

#### Completion

- Changed: pending
- Contract: pending
- Boundaries: pending
- Leading risk: pending
- Evidence: не проверено — {{TODO}} (почему, либо команда/инструмент, область, версия, результат и exit code)
- verify_now: no — {{TODO}} (почему запуск отложен, уже актуален или нужен после этой задачи)

### T-FINAL: Final review

- Status: pending
- Depends on: T-001
- Covers: все USR/REQ, исходные материалы и весь diff
- Knowledge: объединение фактически относящихся концептов задач и изменений
- Boundaries: сохранить согласованные ограничения и не включать соседнюю работу
- Done when: сверены контракт, реализация, границы и достаточность доказательств
- Verification: один основной полезный сигнал, если он нужен; переиспользовать актуальный результат

#### Completion

- Changed: pending
- Contract: pending
- Boundaries: pending
- Leading risk: pending
- Evidence: не проверено — {{TODO}} (почему, либо команда/инструмент, область, версия, результат и exit code)
- Knowledge result: pending
- Verdict: pending

### T-ARCHIVE: Перенести требования и закрыть изменение

- Status: pending
- Depends on: T-FINAL
- Archive path: none

## Проверки

Общий для задач результат или блокер сохранять здесь один раз: сигнал, область, версия, результат, exit code при запуске и условие повтора. Не создавать запись до первого фактического сигнала.
