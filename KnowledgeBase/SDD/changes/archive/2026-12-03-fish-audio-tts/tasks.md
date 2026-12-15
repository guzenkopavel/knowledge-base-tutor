# Подключение Fish Audio

Status: complete
Spec: spec.md
Design: none
Execution profile: adaptive
Execution scope: change
Evidence profile: normal
Knowledge update: `KnowledgeBase/architecture/voice-runtime.md` — описать прямой Fish Audio и S3 Pro Free через OpenRouter, частоту PCM, отдельные ключи, локальный запуск и лимиты бесплатных запросов

## Evidence strategy

- Primary verifier: реальная сессия `/ws` с S3 Pro Free через OpenRouter возвращает непустое моно PCM16 с подтверждённой частотой провайдера для приветствия выбранным голосом.
- Early verification: тесты адаптера с управляемым HTTP-потоком проверяют границы PCM, выдачу до EOF и отмену. Вызов API проверяет ключ и доступ к модели до переключения локального запуска.
- Escalation: при несовпадении формата или отказе модели проверить заголовки и код HTTP, воспроизвести на нейтральной фразе, зафиксировать внешнее ограничение.

## Сверка плана

Готов — существующий SpeechOptions и очередь синтеза позволяют использовать Fish Audio через OpenRouter. Контракт событий и браузерный проигрыватель уже принимают частоту PCM. Реальный запрос S3 Pro Free подтвердил 44,1 кГц и доступ к выбранному голосу. Последний запрос пользователя разрешает смену модели; отдельный ключ предоставлен и сохранён. Прямой адаптер остаётся доступен, платная подмена не добавляется.

## Задачи

### T-001: Добавить потоковый адаптер Fish Audio

- Status: done
- Depends on: none
- Covers: REQ-VOICE-4
- Knowledge: KnowledgeBase/architecture/voice-runtime.md, KnowledgeBase/architecture/service-contracts.md
- Boundaries: адаптер TTS и серверные настройки Fish Audio
- Done when: доступны выбор провайдера, модель и голос, поток PCM передаётся по сегментам и корректно отменяется
- Verification: узкие тесты Fish Audio и проверка типов Voice API

#### Completion

- Changed: добавлены Fish Audio, серверные FISH_API_KEY, FISH_TTS_MODEL и FISH_VOICE_ID, выбор провайдера и пять узких тестов
- Contract: сохранены порядок сегментов, частота 24 кГц, PCM16 и отмена реплики
- Boundaries: модуль провайдера использует существующие SpeechOptions и speechQueue
- Leading risk: границы двухбайтовых PCM-сэмплов и поздние данные после отмены
- Evidence: подтверждено запуском — пять тестов Fish Audio и существующий интеграционный тест голосовой сессии прошли, exit code 0. Проверка типов Voice API прошла, exit code 0
- verify_now: no — повторить только после изменения адаптера или конфигурации

### T-003: Поддержать S3 Pro Free в адаптере OpenRouter

- Status: done
- Depends on: T-001
- Covers: USR-2, USR-3, REQ-VOICE-4
- Knowledge: KnowledgeBase/architecture/voice-runtime.md, KnowledgeBase/architecture/service-contracts.md
- Boundaries: существующий адаптер OpenRouter и узкие тесты
- Done when: Fish PCM 44,1 кГц передаётся с верной частотой, сохраняются очередь и отмена, модель не подменяется
- Verification: тесты OpenRouter с потоком PCM 44,1 кГц, проверка типов Voice API

#### Completion

- Changed: адаптер OpenRouter принимает частоту Fish Audio из Content-Type, передаёт 24 или 44,1 кГц клиенту и освобождает поздний HTTP-ответ после отмены. Добавлены три теста
- Contract: сохранены порядок сегментов, PCM16 и отмена; выбранная бесплатная модель не подменяется, маршрут закреплён за Fish Audio
- Boundaries: изменён существующий адаптер; формат публичных событий и браузерный проигрыватель сохранены
- Leading risk: неверная частота приведёт к изменению темпа и высоты голоса
- Evidence: подтверждено запуском — три теста воспроизвели дефекты до исправления и прошли после него. npm test: 61 тест прошёл, exit code 0; npm run check: pass, exit code 0. Живая сессия /ws вернула моно PCM16 44100 Гц
- verify_now: no — повторить при изменении адаптера, формата OpenRouter или модели

### T-002: Настроить локальный запуск и проверить синтез

- Status: done
- Depends on: T-001, T-003
- Covers: USR-1, USR-2, USR-3, REQ-VOICE-4
- Knowledge: KnowledgeBase/architecture/voice-runtime.md
- Boundaries: локальный профиль S3 Pro Free через OpenRouter и документация
- Done when: ключ OpenRouter загружается из Keychain, бесплатная модель и выбранный голос настроены, реальный `/ws` возвращает аудио и статья актуальна
- Verification: основной сигнал и проверка запуска shell-скрипта

#### Completion

- Changed: ключ OpenRouter сохранён в macOS Keychain, сервис local.golos.openrouter, аккаунт voice-api. start:local выбирает S3 Pro Free; локальный .env содержит имя модели и voice ID c35aeeb5f9c145199fbffdbc2ef8ed95 без секрета. Обновлены README, .env.example и архитектурная статья
- Contract: выбранный ранее голос работает через OpenRouter, бесплатная модель закреплена; прямой Fish Audio остаётся отдельной настройкой
- Boundaries: STT остаётся локальным Vosk, LLM — Chutes. Удалён оставшийся без родителя прежний воркер этой рабочей копии; новый запуск использует штатный start:local
- Leading risk: лимиты и доступность бесплатного endpoint; у проверенного аккаунта лимит 1000 запросов в сутки
- Evidence: подтверждено запуском — start:local собрал веб-клиент, поднял Pipecat и API; GET / и /api/health вернули HTTP 200, ready=true. Живая /ws-сессия 06488782-718c-4feb-9aea-6a7a68ed761d получила 344064 байта PCM16 44100 Гц в 95 блоках, первый блок за 1185 мс, продолжительность 3,9 с, peak=30975. Сессия завершена штатно
- verify_now: no — повторить при изменении запуска, ключа или доступности модели

### T-FINAL: Сверить интеграцию и знания

- Status: done
- Depends on: T-001, T-003, T-002
- Covers: USR-1, USR-2, USR-3, REQ-VOICE-4
- Knowledge: KnowledgeBase/architecture/voice-runtime.md, KnowledgeBase/architecture/service-contracts.md
- Boundaries: интеграция Fish Audio в локальном рабочем дереве
- Done when: код и доказательства соответствуют контракту, база знаний обновлена
- Verification: переиспользовать основной сигнал, сверить код адаптера, конфигурацию и статью

#### Completion

- Changed: сверены адаптеры Fish Audio и OpenRouter, серверные настройки, локальный запуск, потребление sampleRate браузером и статьи
- Contract: USR-1, USR-2, USR-3 и REQ-VOICE-4 обеспечены. Выбранная S3 Pro Free и голос подтверждены живой сессией; частота, очередь, ошибки и отмена — тестами
- Boundaries: изменения относятся к Fish Audio и локальным настройкам синтеза
- Leading risk: бесплатные лимиты OpenRouter и будущая доступность модели; задержка проверена одним нейтральным приветствием, качество голоса человеком ещё не оценено
- Evidence: подтверждено запуском — npm test, npm run check, сборка start:local, sh -n, git diff --check и реальный /ws прошли. Итоговое ревью текущей рабочей копии не выявило блокирующих дефектов в границах изменения. Проверка не оценивает точность STT или скорость ответа LLM
- Knowledge result: `KnowledgeBase/architecture/voice-runtime.md` — актуализированы локальная S3 Pro Free, отдельные ключи, частота PCM и лимиты; README и пример настроек согласованы со статьёй
- Verdict: ready

### T-ARCHIVE: Перенести требования и закрыть изменение

- Status: done
- Depends on: T-FINAL
- Archive path: KnowledgeBase/SDD/changes/archive/2026-12-03-fish-audio-tts

## Проверки

- Каталог Fish Audio, 3 декабря 2026 года — ключ принят, поиск по названию вернул несколько голосов. Меню выбранного голоса в открытой вкладке пользователя подтвердило ID c35aeeb5f9c145199fbffdbc2ef8ed95.
- node --import tsx --test services/voice-api/tests/fish-tts.test.ts services/voice-api/tests/voice-session.test.ts — шесть тестов прошли, exit code 0. npm run check -w @voice/api — pass, exit code 0. sh -n scripts/start-local.sh — pass, exit code 0. Повторить при изменении соответствующего кода.
- POST /v1/tts, модель s2.1-pro, нейтральная фраза — HTTP 402. Fish Audio указал на отсутствие API credit и его отдельный учёт от кредитов веб-приложения. Повторить после пополнения API или согласования бесплатного тарифа.
- 3 декабря 2026 года, OpenRouter: ключ авторизован; GET /key вернул лимит 1000 бесплатных запросов в сутки. POST /audio/speech для fish-audio/s3-pro:free и прежнего voice ID вернул HTTP 200, 339968 байт audio/pcm;rate=44100;channels=1; первый блок 1532 мс. Это заменяет прежний блокер прямого Fish Audio для локального профиля.
- node --import tsx --test services/voice-api/tests/openrouter-tts.test.ts — три ожидаемых отказа на исходном адаптере; после исправления три теста прошли, exit code 0. Проверены поток 44,1 кГц до EOF, границы сэмплов, очередь, закреплённая бесплатная модель, освобождение позднего ответа после отмены и отказы на некорректный формат.
- npm test — 17 тестов Voice Web и 44 теста Voice API прошли, exit code 0; существующее предупреждение Node о MockTimers. npm run check — pass, exit code 0. start:local собрал Vite и запустил сервис. sh -n scripts/start-local.sh, git diff --check, python3 workflow/check_sdd.py — pass, exit code 0.
- Реальная /ws-сессия 06488782-718c-4feb-9aea-6a7a68ed761d, локальный start:local — 344064 байта моно PCM16 44100 Гц, 95 блоков, первый блок 1185 мс. Аудио непустое, чётное, peak=30975. GET /api/health ready=true, модель fish-audio/s3-pro:free и выбранный voice ID. Нейтральная запись сохранена вне репозитория под именем `golos-s3-pro-free-live.wav`. Повторить при изменении адаптера или запуска; качество озвучки пока не оценено на слух.

## Продолжение

План завершён и архивирован штатным --finish; REQ-VOICE-4 перенесён в основной контракт. Локальный сервис на момент закрытия работает на http://127.0.0.1:4317, ready=true, активных звонков нет. Публикация изменений не поручена.
