# Voice Analysis

Необязательный локальный обработчик уточнения услышанного. Python 3.12, отдельный venv и процесс; основной Pipecat/STT не зависит от его доступности. Владелец области — команда голосового runtime. Проверка из корня: `npm run test:analysis`.

Подготовьте закреплённые MIT-веса aligner явно:

```sh
npm run voice:prepare-alignment -- "$HOME/.cache/golos/aligner-base"
VOICE_ANALYSIS_ENABLED=1 VOICE_ALIGNER_MODEL="$HOME/.cache/golos/aligner-base" npm run start:demo
```

Обычный запуск не скачивает модели. Подготовка сохраняет revision/хеши; загрузка сверяет манифест. Без переменных выше базовый звонок работает без уточнения слов. Процесс поднимается на loopback `VOICE_ANALYSIS_PORT` (4388), получает только общий внутренний Bearer-токен и путь весов. Chutes/OpenRouter-ключи ему не передаются. При отсутствии весов readiness явно сообщает unavailable; отказ запуска не останавливает основной сервис.

Интерфейс `/v1/ready` и `/v1/align-playback` — закрытый WS v1. До трёх соединений, одно CPU int8 вычисление без очереди; повторный запрос получает busy. До 12 с PCM16 mono/16 кГц, чанки ≤32 КиБ, весь запрос ≤384000 байт, deadline вычисления 2,5 с. Timeout/cancel не освобождает native slot до фактического завершения. Voice Input проксирует запрос на своём закрытом listener, API проверяет identity/revision/canonical prefix; ошибка сохраняет неопределённый хвост истории. PCM живёт в памяти ограниченного звонка и не попадает в обычный журнал.

VAP/pVAD не включены. Установленные для исследования веса прошли smoke, но не языковую/пользовательскую приёмку. Readiness возвращает unavailable, браузер не отправляет acoustic reference. Группа `acoustic` в lockfile нужна только для воспроизводимого офлайн-исследования, обычный запуск её не загружает. [Результаты, лицензии, хеши и причины отказа](../../KnowledgeBase/SDD/changes/natural-conversation/inputs/model-admission.md) · [Управление разговором](../../KnowledgeBase/architecture/conversation-control.md)
