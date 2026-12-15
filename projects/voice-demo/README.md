# Демонстрационный проект

Это автономный пример. Для опыта с одной Анной, двумя голосами и отзывом сохранённых реплик используйте [отдельный тестовый проект](../voice-integration-pilot/README.md). Обычный запуск демо не читает и не пишет данные пары.

Запустите `npm run start:grok` из корня репозитория. Для локального запуска нужны `XAI_API_KEY` и `OPENROUTER_API_KEY`. Скрипт берёт их из окружения, файла `.env` или macOS Keychain. [Установка и настройка](../../README.md#локальный-запуск)

[Проект](project.json) использует Grok STT для русского, английского и смешанной речи. На простые и сложные реплики отвечает GLM 5.3 Flash через Wafer. Jev выбирает готовую запись, когда она уместна.

В настройках демо выберите «Личность» → «Liora · Grok» для разговора по-русски и по-английски. Браузер запоминает выбор для проекта на этом адресе. Без сохранённого выбора используется Carina. Liora использует тот же ключ xAI, автоматическое определение языка и скорость 1,05×. У Лиоры и Татьяны общий каталог текстов, у каждой свой набор аудио и оценок. Jev пропускает реакции, пока нет одобренной записи для данного языка, роли и ситуации.

Для пилота Лиоры запустите команду из корня и выберите Лиору без различения собеседников. Здесь контекст означает текущий разговор. Доступ к прошлым звонкам не включается.

```sh
VOICE_LIORA_RESPONSIVE=1 VOICE_EARLY_REVIEW=active VOICE_JEV_CONTEXT=1 VOICE_JEV_DELAYED_ACK=1 VOICE_JEV_TIMING=shadow GROK_STT_ENDPOINTING_MS=200 npm run start:grok
```

Команда `npm run voice:phrases -- --project projects/voice-demo/project.json --persona liora` проверяет банк без обращения к TTS. После прослушивания нужных файлов и сверки их SHA-256 укажите в той же команде `--approve --only <ID-через-запятую> --reviewer "<имя>"` и перезапустите сервер. Убедитесь, что все выбранные записи принадлежат Лиоре. Ограничение для короткой реакции составляет 1500 мс.

Для Tatiana · Voxtral Realtime требуется `MISTRAL_API_KEY` на сервере или запись `local.golos.mistral` / `voice-api` в macOS Keychain. Реакции Tatiana запускаются только при наличии допустимых записей того же голоса.

У Лиоры и Татьяны в [файле демо](project.json) задано `expressionMode: "pilot"`. GLM и Jev учитывают общую роль и ограничения на эмоции. Для вариантов без явного режима действует серверная настройка `VOICE_EXPRESSION_MODE` со значением `legacy` по умолчанию. Включить пилот для них можно командой `VOICE_EXPRESSION_MODE=pilot npm run start:grok`. Совместимые записи проходят проверку одобрения. Готовый основной ответ получает приоритет.

Для Carina используется [отдельный набор](phrases/calm-ru.json). В пилоте одобрены «Угу», тихий смешок и «Давай сравним». «М-м» отклонено. При отсутствии подходящей записи Jev пропускает реакцию. [Отбор и проверка банка Лиоры](../../KnowledgeBase/SDD/changes/voice-dialogue-latency/inputs/liora.md).

Команда `npm run voice:phrases -- --project projects/voice-demo/project.json` показывает, что отсутствует, несовместимо или ждёт оценки; без `--generate` она не обращается к TTS. Правила генерации, общего бюджета и смены провайдера — в [Voice API](../../services/voice-api/README.md#бюджет-tts-и-офлайн-записи). Общие контракты и ограничения пилота — в [голосовом контуре](../../KnowledgeBase/architecture/voice-runtime.md) и [плане согласованных реакций](../../KnowledgeBase/SDD/changes/natural-conversation/tasks.md).

В [банке WAV](../voice-clips/) хранятся записи, на которые ссылаются [манифесты](phrases/), и клипы старого режима, который ищет файлы по настройкам голоса и тексту. В манифестах сохраняются статусы прослушивания. Наличие файла в банке само по себе не даёт ему допуска в пилоте. Браузерные записи проверок остаются в локальном `output/playwright/`.

В проверке трёх параллельных звонков использовались настройки `TTS_MAX_CONCURRENT=1`, `GROK_TTS_MAX_CONCURRENT=4`; GLM — `OPENROUTER_LLM_PROVIDER=wafer` и `OPENROUTER_LLM_FALLBACK_PROVIDERS=relace`. Carina, Jev и модель GLM сохраняются. Четыре прямых TTS RPC проверены; персональная верхняя квота аккаунта остаётся неизвестной. Указанные значения относятся к проверке в одном процессе. Общего лимита между серверами пока нет. [Проверка трёх звонков](../../KnowledgeBase/SDD/changes/natural-conversation/inputs/concurrent-voice-pilot.md)

Tatiana использует силу подачи 3/5 в разговорных ответах. GLM выбирает тон по ситуации и темп normal/slow в том же потоке ответа. Сочувствие передаётся бережной формулировкой и тёплым тоном. Её `expressionMode: pilot` и `voiceBehavior.allowedPaces` независимы от остальных личностей. Правила озвучки и ограничения описаны в общей [базе знаний](../../KnowledgeBase/architecture/voice-runtime.md).


## Записи Jev для Tatiana

Демо использует 116 одобренных записей для общих и дружеских сценариев (69 RU, 45 EN и две вокализации). Другие проекты могут подключать банк с контекстом `teacher` или `diplomat` в `voiceBehavior.reactionContexts`. Утверждения о ходе или результате действий ждут доверенного сигнала, которого в текущем демо нет. [Манифест](phrases/tatiana.json) · [Каталог ситуаций](../../KnowledgeBase/discovery/jev-bilingual-phrase-catalog.md) · [WAV](../voice-clips/)

Необязательное поле `cue` задаёт ситуацию, в которой запись можно предложить Jev после завершения речи при `VOICE_JEV_CONTEXT=1`. Для этого пути размечена 71 из 116 готовых записей. Остальные остаются в банке. При добавлении пары учитывайте смысл обеих языковых версий. Метка `neutral` может разрешить отложенное подтверждение, поэтому подходит только для обычной короткой реакции без обещаний. [Правила отбора](../../KnowledgeBase/architecture/conversation-control.md#уточнение-отбора-для-татьяны-и-лиоры)

Проверка манифеста и повторный запуск только для недостающих записей:

```sh
OPENROUTER_LLM_PROVIDER=wafer npm run voice:phrases -- --project projects/voice-demo/project.json --persona tatiana
OPENROUTER_LLM_PROVIDER=wafer TTS_MAX_CONCURRENT=3 npm run voice:phrases -- --project projects/voice-demo/project.json --persona tatiana --jobs 3 --generate
```

Команда записи использует ключ Mistral и при зарегистрированной TTS-квоте требует остановить локальный голосовой API. `--only` принимает список ID через запятую. После прослушивания отметьте конкретные короткие кандидаты и перезапустите API для загрузки обновлённого манифеста.

```sh
OPENROUTER_LLM_PROVIDER=wafer npm run voice:phrases -- --project projects/voice-demo/project.json --persona tatiana --approve --only c01-ru,c01-en --reviewer 'Имя проверившего'
```
