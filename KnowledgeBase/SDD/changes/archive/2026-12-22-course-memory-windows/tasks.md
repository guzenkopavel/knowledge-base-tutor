# Окна памяти: план

Status: complete
Spec: spec.md
Design: design.md
Execution profile: adaptive
Execution scope: change
Evidence profile: normal
Knowledge update: `KnowledgeBase/architecture/companion-services.md` — настройки и результаты

## Evidence strategy

- Primary verifier: живые пять окон с повторным чтением и проверкой БД
- Early verification: автономные проверки границ
- Escalation: при сбое проверить затронутый путь повторно

## Сверка плана

Готов — требования, границы, исходные наблюдения и проверка сопоставлены.

## Задачи

### T-001: Обработка окон и живой прогон

- Status: done
- Depends on: none
- Covers: REQ-MEM-12
- Knowledge: `KnowledgeBase/architecture/companion-services.md`
- Boundaries: изолировать роли и права, сохранить прежние настройки
- Done when: пройден повтор на общем движке
- Verification: сквозная проверка и контрольные запросы

#### Completion

- Changed: Memory хранит ссылки на показанные действия и через User Profile снимает исправленные утверждения. В стенде появился режим --engine.
- Contract: REQ-MEM-12, существующий API, параметры по умолчанию выключены.
- Boundaries: частная область, редакции и права, раздельная память ролей, без изменений в DeepTutor.
- Leading risk: время и вариативность Reflect, переходное состояние профиля до квитанции.
- Evidence: локальный PostgreSQL, Hindsight, DeepTutor 37d9d984, 49 тестов unittest и live_audit.py прошли с кодом 0. Подробности в KnowledgeBase/discovery/persea-english-mvp.md.
- verify_now: no — проверено на итоговых данных

### T-FINAL: Final review

- Status: done
- Depends on: T-001
- Covers: все USR/REQ, исходные материалы и весь diff
- Knowledge: объединение фактически относящихся концептов задач и изменений
- Boundaries: сохранить согласованные ограничения и не включать соседнюю работу
- Done when: сверены контракт, реализация, границы и достаточность доказательств
- Verification: один основной полезный сигнал, если он нужен; переиспользовать актуальный результат

#### Completion

- Changed: Memory хранит ссылки на показанные действия и через User Profile снимает исправленные утверждения. В стенде появился режим --engine.
- Contract: REQ-MEM-12, существующий API, параметры по умолчанию выключены.
- Boundaries: частная область, редакции и права, раздельная память ролей, без изменений в DeepTutor.
- Leading risk: время и вариативность Reflect, переходное состояние профиля до квитанции.
- Evidence: локальный PostgreSQL, Hindsight, DeepTutor 37d9d984, 49 тестов unittest и live_audit.py прошли с кодом 0. Подробности в KnowledgeBase/discovery/persea-english-mvp.md.
- Knowledge result: `KnowledgeBase/architecture/companion-services.md` — описаны параметры, границы и повтор обработки окон
- Verdict: ready

### T-ARCHIVE: Перенести требования и закрыть изменение

- Status: done
- Depends on: T-FINAL
- Archive path: KnowledgeBase/SDD/changes/archive/2026-12-22-course-memory-windows
