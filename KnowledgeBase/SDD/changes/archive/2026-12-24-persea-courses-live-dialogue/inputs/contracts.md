# Live Dialogue · примеры для клиентских и серверных тестов

T-002 · [Архитектура §2–3](../design.md) · [Эпизоды](acceptance.md). Синтетические значения. В блоках JSONL каждая строка — отдельное тело. Идентификаторы непрозрачны, секрет билета заменён меткой. Все новые DTO закрыты для неизвестных полей. Версии и счётчики — целые неотрицательные числа в безопасном диапазоне JavaScript. Номера seq положительны.

## Согласование и HTTP

Префикс /v1/courses. Web запрашивает GET /enrollments/e/lesson/live-capabilities. Вторая строка — тело POST /enrollments/e/lesson/live-calls. Третья — результат. Courses владеет protocols и признаками доступности выдачи, ожидания и авточтения. Web хранит отдельное согласие autoSpeak только в памяти вкладки, изначально false.

~~~jsonl
{"protocols":["course.v1","course.v2"],"feedback":true,"wait":true,"autoSpeak":true}
{"lessonId":"cafe","generation":2,"modeRev":4,"scopeRev":"s","protocol":"course.v2"}
{"callId":"c","ticket":"fixture","url":"ws://127.0.0.1:9000/course.v2","expiresAt":"2026-12-22T00:01:00Z"}
~~~

- Courses определяет lessonId, поколение движка generation, редакции режима modeRev и области scopeRev. Web копирует их из текущего занятия. Для POST использовать If-Match с версией зачисления в кавычках и Idempotency-Key с уникальным ключом действия Web. Повторять только прежнее тело и предусловия. На конфликт 409 или 412 перечитать состояние. При 401/403 очистить данные, прекратить речь. После 5xx сверить исход по исходному ключу.
- Courses закрепляет протокол за callId, выдаёт ticket до expiresAt (UTC), адрес url определяет маршрут. Новый допуск отзывает предыдущий. Билет другой версии или просроченный отклоняется без выдачи. При 404 capabilities либо отсутствии v2 использовать текст и прежний маршрут звонка с отдельным билетом v1. Переключение после отправки требует сверки операции, очередь не переносится. Web не активирует микрофон разрешением на вывод.
- Примеры альтернативных открытий и подтверждения v2. Идентификаторы разных звонков не смешиваются. Ввод v2 сохраняет поля v1 для mute, start, partial, final, decision, lease и closed, заменяется только префикс. Voice задаёт turnId, inputRev и последовательный seq ввода в пределах звонка. Courses возвращает решение и при сдаче operationId. Повтор уже принятого ввода сверять по ходу, пропуск последовательности не восполнять выдуманными событиями.

~~~jsonl
{"type":"course.v1.open","callId":"old","ticket":"fixture-v1"}
{"type":"course.v2.open","callId":"c","ticket":"fixture"}
{"type":"course.v2.ready","callId":"c"}
~~~

## L04 · карточка закрыта

1. Остановить начатый образец. Восстановление занятия сохраняет помощь. После A04 дождаться результата по operationId, даже когда current уже закрылась.
2. GET /operations/op/wait без after немедленно возвращает снимок Courses. Затем один запрос с after=k1 до двух секунд. При 204 продолжать с k1. При изменении приходит k2. Курсор связан с операцией, состоянием, версией зачисления и пересмотром. Отсутствие поддержки переводит Web на обычный опрос. Поля operation соответствуют существующему Operation. До confirmed отсутствует право на разбор.
3. Использовать POST /enrollments/e/lesson/feedback-deliveries с If-Match "8". Сверяются attemptId, operationId и область Courses. locale выбирает Web из ru и en. Повтор действительного запроса возвращает ту же выдачу без новой попытки, смены версии или запуска звука.

~~~jsonl
{"cursor":"k1","operation":{"operationId":"op","state":"processing"},"enrollmentVersion":7}
{"cursor":"k2","operation":{"operationId":"op","state":"confirmed","attemptId":"a","version":8},"enrollmentVersion":8}
{"attemptId":"a","operationId":"op","scopeRev":"s","generation":2,"locale":"ru"}
{"deliveryId":"d","contentRev":"h","resultRev":1,"parts":[{"kind":"achievement","text":"Фраза верная.","lang":"ru","start":0,"end":13},{"kind":"next","text":"Теперь попробуем без образца.","lang":"ru","start":14,"end":43}],"nextAction":"next"}
~~~

Courses определяет уникальную выдачу deliveryId по области, попытке, ревизии результата resultRev, языку и версии рендера. contentRev обозначает digest содержания. nextAction обозначает разрешённое действие, ученик сам выбирает переход. Для A04 met без самостоятельного зачёта, A05 и A11 проверяются отдельно. Web помечает автоматический запуск по операции и ревизии до первого ожидания, только для своего текущего действия и неизменившейся области с включённым звуком с начала хода. Вторая вкладка читает результат молча.

Courses задаёт kind (achievement, correction, next, completion), text и lang каждой части. Склейка одним пробелом. start включительно и end исключительно в кодовых точках Unicode от нуля. Клиент использует Array.from. Отдельный тест смешанного произношения для разрешённого примера, без раскрытия активного задания.

~~~jsonl
{"deliveryId":"mix","contentRev":"mh","resultRev":1,"parts":[{"kind":"achievement","text":"Получилось сказать","lang":"ru","start":0,"end":18},{"kind":"achievement","text":"thank you.","lang":"en","start":19,"end":29}],"nextAction":"next"}
~~~

## L09 · пересмотр и устаревшие идентификаторы

При возражении сверить принятый текст. Reference сохраняет историю пересмотра, DeepTutor без доказательства остаётся в сверке. Новую попытку не создавать. При смене решения или отзыве остановить старую выдачу и закрыть её локальный epoch. Пример обращения со старой редакцией области и попытки воспроизведения старого digest после пересмотра.

~~~jsonl
{"attemptId":"a","operationId":"op","scopeRev":"old","generation":2,"locale":"ru"}
{"type":"course.v2.speak","requestId":"obsolete","deliveryId":"d","contentRev":"h","voice":"auto"}
{"type":"course.v2.error","requestId":"obsolete","code":"stale"}
~~~

HTTP возвращает конфликт версии либо отказ доступа. Voice не передаёт PCM. При смене активной вкладки старый звонок теряет право выдачи. Новая вкладка не наследует requestId и согласие.

## L11 · проигрывание и остановка

Успех и дубль. Web выбирает новый requestId для одного намерения в пределах callId и голос voice (auto, ru, en). Запрещены text, произвольные части и клиентский playbackId в speak. Второй идентичный запрос не порождает второй синтез. Иное содержание с тем же ключом отклоняется. Voice назначает один playbackId, подтверждает запуск speaking и отправляет сегменты. Тестовый pcm содержит два нулевых отсчёта для проверки формы пакета, без доказательства слышимости.

~~~jsonl
{"type":"course.v2.speak","requestId":"r","deliveryId":"d","contentRev":"h","voice":"auto"}
{"type":"course.v2.speak","requestId":"r","deliveryId":"d","contentRev":"h","voice":"auto"}
{"type":"course.v2.speaking","requestId":"r","playbackId":"p"}
{"type":"course.v2.audio","requestId":"r","playbackId":"p","deliveryId":"d","segment":0,"pcm":"AAAAAA==","sampleRate":24000,"spanStart":0,"spanEnd":0}
{"type":"course.v2.played","requestId":"r","playbackId":"p","segment":0,"playedSamples":2}
{"type":"course.v2.audioEnd","requestId":"r","playbackId":"p"}
~~~

Voice задаёт segment от нуля, pcm mono s16le base64, sampleRate в Гц, spanStart и spanEnd в кодовых точках. Пустой диапазон до завершения фрагмента не расширяет доставленный текст. Web подтверждает playedSamples по фактически проигранным отсчётам от начала данного сегмента. Дубликат не продвигает курсор. Пропуск, превышение выданного объёма или иной playbackId не засчитываются. audioEnd завершает передачу, полноту определяют подтверждения. Ошибка code относится к requestId при выдаче, для сбоя подключения достаточно code.

Отдельный прогон с остановкой до первого PCM, затем явный повтор. Остановка действует локально немедленно, в том числе до получения speaking. Обе стороны сохраняют терминальный requestId. Поздние speaking, audio, played и повтор stop не запускают речь и не расширяют доставку. Повторить на середине и последнем слове, сменить роль и дождаться запоздавшего итога. В новой области старую выдачу не запускать.

~~~jsonl
{"type":"course.v2.speak","requestId":"r2","deliveryId":"d","contentRev":"h"}
{"type":"course.v2.stop","requestId":"r2"}
{"type":"course.v2.interrupted","requestId":"r2","playbackId":"p2"}
{"type":"course.v2.speak","requestId":"r3","deliveryId":"d","contentRev":"h"}
~~~

## Voice → Courses

POST /internal/course-v2/turn-events с серверной авторизацией. Voice использует отдельный seq в пределах (callId, requestId). Courses извлекает владельца из допуска и проверяет права перед каждой разрешённой частью. Синтезировать можно только ответ владельца. Для повторного разрешения той же выдачи перепроверить актуальность. Повтор квитанции не создаёт второе исполнение. После interrupted последующие части запрещены.

~~~jsonl
{"type":"course.v2.speak","callId":"c","generation":2,"scopeRev":"s","requestId":"r4","playbackId":"p4","deliveryId":"d","contentRev":"h","seq":1}
{"type":"course.v2.playback","callId":"c","generation":2,"scopeRev":"s","requestId":"r4","playbackId":"p4","deliveryId":"d","contentRev":"h","seq":2,"segment":0,"sampleRate":24000,"playedSamples":2,"totalSamples":2,"spanStart":0,"spanEnd":0,"complete":false}
{"type":"course.v2.interrupted","callId":"c","generation":2,"scopeRev":"s","requestId":"r4","playbackId":"p4","deliveryId":"d","contentRev":"h","seq":3}
~~~

Voice вычисляет totalSamples по размеру выданного сегмента, complete только при подтверждении всего последнего сегмента без пробелов в префиксе. При утрате права, сбое проверки или несовпадении области остановить выдачу. Подтверждение разбора не исполняет обещаний Memory.
