# Браузерный клиент

Область команды интерфейса — микрофон, воспроизведение, состояние звонка и диагностика. React и Vite. Для обмена с сервисом используются схемы из [voice-protocol](../../packages/voice-protocol/protocol.ts).

Запуск всего стека описан в [README проекта](../../README.md). Для работы с интерфейсом запустите API и выполните `npm run dev -w @voice/web` из корня. Vite проксирует HTTP и WebSocket к API на loopback. Порт API берётся из корневого `.env` или переменной `PORT`. Команды проверки — `npm run check -w @voice/web` и `npm test -w @voice/web`.
