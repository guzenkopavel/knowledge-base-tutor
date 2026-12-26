# AT-03 · отдельный эпизод 2

## Исход

В новой попытке D подтверждены два шага, третий, `weather_first`, остался unproven. Следующие 20 шагов не начинались. A не начиналась, все её 23 шага остаются неначатыми. Исход D находится в карантине. Повтор и продолжение этого эпизода запрещены.

На остановленных копиях PG17 оператор сверил 3 из 3 показанных сообщений, 7 из 7 dispatch в committed, 8 подтверждённых операций и два открытия с отзывом разрешения. В Memory обнаружены 15 источников и задач, ни одного окна, извлечённого профиля или claim. Это состояние после остановки, оно не доказывает, что исходный запрос получил актуальный профиль.

Наблюдались два WebSocket-вызова, у последнего G были заголовки и PCM провайдера, 15 событий нормализации, `first_send`, отмена примерно через 5359 мс от начала вызова и через 2004 мс от `first_send`, затем release без `audio_end`. В копии есть 50 неполных delivery parts и один complete. Входных ходов нет. Эти признаки не устанавливают причину unproven, полный воспроизводимый звук или акустическое начало C4. Внешнего прослушивания и подтверждения смыслового результата нет.

## Граница учёта

W80→81: 8397→8413, 2 454 891→2 456 379 µUSD. Приращение 1 488 µUSD относится к router, верх xAI не изменился. В интервале 1 G, 3 tutor, 4 grader и 8 memory. Все 16 записей имеют состояние unknown, у G HTTP 200, у остальных HTTP NULL. Сверка аккаунта не устанавливает индивидуальные счета. Остаток до 10 USD по этой границе 7.543621 USD.

SHA-256 файлов плана `b3423223f367236bceedece9dcfdd646a681f7604a0cd04800b6f743a92655da`, seal `eb280439a19c8d95e763b58e54155b5d852c783c629e4ab53a2d4be9d8d66e3a`, карантина `a4b05c32c680fab03b7e7d47788253785891fcaffe59cc5895c754e4dc7e0279`, D.accounting `0e7ee3e62c6883b17d5a02da0b996c003aa0651066fc06240f4a7fb5d271762a` и D.browser-failure `a278f4bec7d9db593a025e6eef53ca63364b16059bcff23f456c8b7a630e02b3` относятся к байтам файлов. Они не заменяют независимый допуск или квитанции провайдера.

## Повтор сверки

Из корня проекта, с закрытым каталогом пилота в `P` и абсолютным путём к общей SQLite в `LEDGER`.

```sh
(cd "$P" && printf '%s  %s\n' \
  b3423223f367236bceedece9dcfdd646a681f7604a0cd04800b6f743a92655da at03-episode2/plan.json \
  eb280439a19c8d95e763b58e54155b5d852c783c629e4ab53a2d4be9d8d66e3a at03-episode2/seal.json \
  a4b05c32c680fab03b7e7d47788253785891fcaffe59cc5895c754e4dc7e0279 at03-episode2/quarantine.json \
  0e7ee3e62c6883b17d5a02da0b996c003aa0651066fc06240f4a7fb5d271762a at03-episode2/D.accounting.json \
  a278f4bec7d9db593a025e6eef53ca63364b16059bcff23f456c8b7a630e02b3 at03-episode2/D.browser-failure.json \
  | shasum -a 256 -c -)
sqlite3 -readonly "$LEDGER" 'PRAGMA query_only=ON; SELECT seq,through_id,router_micro,xai_bound FROM billing_window WHERE seq IN (80,81) ORDER BY seq;'
sqlite3 -readonly "$LEDGER" 'PRAGMA query_only=ON; SELECT route,state,status,count(*) FROM dispatch WHERE rowid>8397 AND rowid<=8413 GROUP BY route,state,status ORDER BY route,state;'
```

Указанные команды читают файлы и кассу. Они не запускают эпизод. Прогноз будущих серий отделён от расходов в [журнале](conformance.md#условный-прогноз-после-w81). AT-03 остаётся открытым.
