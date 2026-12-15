# План переноса голосового стека

Status: complete
Spec: spec.md
Design: design.md
Execution profile: adaptive
Execution scope: change
Evidence profile: normal
Knowledge update: `KnowledgeBase/architecture/voice-runtime.md` — описать реальные компоненты, границы и запуск

## Evidence strategy

- Primary verifier: сборка и интеграционный тест сессии по HTTP и WebSocket с тестовыми провайдерами
- Early verification: отдельно проверить импорт и запуск Pipecat с закреплёнными зависимостями
- Escalation: при несовместимости PCM или полей воспроизвести на реальных сокетах с контролируемыми кадрами

## Сверка плана

Готов — шаг включает согласованные голосовые интерфейсы, исключает CRM и RAG и оставляет результат локальным.

## Задачи

### T-001: Перенести и связать голосовые компоненты

- Status: done
- Depends on: none
- Covers: REQ-VOICE-1, REQ-VOICE-2, REQ-VOICE-3
- Knowledge: KnowledgeBase/architecture/service-contracts.md, KnowledgeBase/product/voice-service.md
- Boundaries: локальный перенос голосовой части KeyPass Auto
- Done when: доступны голосовое API, интерфейс и воркер с отдельными зависимостями
- Verification: сборка, запуск Pipecat и сценарии тестов протокола

#### Completion

- Changed: добавлены браузерный клиент, Voice API, воркер Pipecat, общий протокол и локальный запуск.
- Contract: перенесены голосовой WebSocket, диагностика, текстовый режим и настройки характера на сессию.
- Boundaries: CRM, RAG, клиентские данные и ключи провайдеров исключены из переноса.
- Leading risk: несовместимость кадров PCM и событий между независимыми компонентами.
- Evidence: подтверждено запуском. Сборка, проверка типов, 53 теста Node и 25 тестов Python прошли с кодом 0.
- verify_now: интеграционный тест голосовой сессии проверил PCM по WebSocket, распознавание, контекст, озвучку и завершение на управляемых ответах провайдеров.

### T-FINAL: Сверить перенос и базу знаний

- Status: done
- Depends on: T-001
- Covers: REQ-VOICE-1, REQ-VOICE-2, REQ-VOICE-3
- Knowledge: KnowledgeBase/architecture/voice-runtime.md
- Boundaries: локальное рабочее дерево
- Done when: подтверждены принятые критерии, описаны настройки и фактические границы тестов
- Verification: проверить основной сигнал и обновлённую статью

#### Completion

- Changed: дополнены корневые и компонентные инструкции, индекс и архитектурная статья.
- Contract: сверены REQ-VOICE-1, REQ-VOICE-2 и REQ-VOICE-3.
- Boundaries: все изменения сохранены локально. Полный разговор с облачными STT и TTS требует ключей и не запускался.
- Leading risk: разница между результатами тестовых провайдеров и реальной облачной сессией.
- Evidence: подтверждено запуском. Настоящий Pipecat вернул готовность, Chrome получил ответ локального Ollama в текстовом звонке. Финальный интерфейс проверен на ширине 390 px, ошибок в консоли нет. Голосовой обмен подтверждён интеграционным тестом.
- Knowledge result: `KnowledgeBase/architecture/voice-runtime.md` — описаны владельцы компонентов, форматы аудио, провайдеры и границы текущей реализации.
- Verdict: ready

### T-ARCHIVE: Перенести требования и закрыть изменение

- Status: done
- Depends on: T-FINAL
- Archive path: KnowledgeBase/SDD/changes/archive/2026-12-03-import-voice-stack
