# Допуск локальных моделей — 5 декабря 2026

Среда: macOS, Apple M2 Pro, 16 ГБ. Допуск разделяет запуск весов, лицензию, языковое качество и влияние на основной тракт. Реальные измерения ниже не заменяют микрофон/прослушивание. Веса находятся в локальном кэше, не в Git; обычный старт ничего не скачивает.

| Кандидат | Проверено | Решение |
| --- | --- | --- |
| MLX Whisper large-v3-turbo для playback alignment | Реальный Sulafat PCM, word timestamps; основной STT ждёт уже начатый нативный alignment | Отклонён для уточнения истории: общий декодер нельзя безопасно вытеснить |
| Systran/faster-whisper-base, CPU int8 | Закреплённые веса/хеши, известный текст и реальный Sulafat PCM RU/EN/mixed; отдельный процесс; сравнение с тремя основными декодированиями | Необязательный локальный пилот `VOICE_ANALYSIS_ENABLED=1`; общая аудиоприёмка и ручная ошибка границы ещё открыты |
| VoiceActivityProjection VAP | Закреплённый checkpoint реально загружен, 4 с stereo silence проходят CPU inference | `unavailable`: нет подтверждённой RU/mixed-калибровки и отдельной ясной лицензии checkpoint; акустический Jev off |
| FireRedChat pVAD + ECAPA | Apache-2.0 для модели/плагина подтверждена; реальное inference с явно выбранным синтетическим RU-образцом | `unavailable`: нет сравнительного RU/EN/mixed-набора двух говорящих/TV/overlap и гарантии сохранения коротких команд; фильтр off |

## Playback aligner

[Systran/faster-whisper-base](https://huggingface.co/Systran/faster-whisper-base/tree/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66), revision `ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66`, MIT, multilingual Whisper base. `faster-whisper==1.2.1`, CTranslate2 CPU int8, два CPU-потока, один native slot; GPU и основной MLX не используются. Манифест подготовки содержит SHA-256 пяти файлов, проверяется при загрузке. `model.bin`: `d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9`.

Обычный ASR-вариант занял 4,3–6,6 с и отклонён. Forced alignment с 30-секундным padding также оказался медленным (2,9–4,4 с). Выбран forced alignment известного текста по переменному окну реального PCM. Подтверждение слова требует совпадения с canonical text, confidence ≥0,65 и окончания минимум за 60 мс до курсора. На первом несовпадении/сомнении префикс заканчивается. В EN/mixed это иногда даёт всего несколько слов; неопределённый хвост сохраняется.

Артефакты: `alignment-mlx.json`, `alignment-cpu-asr.json`, `alignment-cpu-forced-padded.json`, `alignment-cpu.json`, `alignment-multilingual.json`, `alignment-isolation.json`. В последнем тесте использован обычный production MLX без word timestamps: по девять основных запросов без/с отдельным aligner. Три одновременных запроса сериализуются MLX: последний завершается за 3,63–3,75 с без aligner и 3,61–3,65 с с ним; alignment 156–159 мс, max RSS отдельного процесса около 507 МБ. В этой малой выборке ухудшения не видно; это не промышленный SLO. Проверка silence/чужого текста дала пустой подтверждённый префикс. Точная ошибка границы требует ручной разметки/прослушивания.

## VAP

[Код и checkpoint](https://github.com/ErikEkstedt/VoiceActivityProjection/tree/f39a78b23a6dccdbedd106e00b48c410b8739f5d), commit `f39a78b23a6dccdbedd106e00b48c410b8739f5d`; код MIT. Зависимый CPC_audio также имеет MIT. Checkpoint `example/VAP_3mmz3t0u_50Hz_ad20s_134-epoch9-val_2.56.pt`, 23 182 229 байт, SHA-256 `043f2800bb95a7c27ad4271b1034fe2c1b70766f20e3b4ff91fe76ee9dc2360e`. Собственной однозначной model card/лицензии этих весов и RU-оценки не установлено. Англоязычные обучающие корпуса не доказывают русскую уместность реакций.

Фактический smoke: `VapGPT(VapConfig(load_pretrained=0))`, полный state dict checkpoint, `eval`, `torch.inference_mode`, stereo 16 кГц/4 с; 260 мс, выход `p_now/p_future [1,200,2]`. Это только работоспособность на тишине, без акустической рекомендации Jev. Планируемые окна 4 с/шаг 200 мс/TTL 500 мс остаются дизайном, работающего runtime latest-window адаптера VAP нет. Reference capability поэтому false. Проверка русского микса, смеха, серьёзных тем и колонок не выполнена, модель не включена.

## pVAD

Корень [FireRedChat](https://github.com/FireRedTeam/FireRedChat) закреплён на `9d8c4b99fbd27380f6bf44f9b2f78ae615229a55`; agents gitlink `3f476b9b1ca29e4911e025bc4f40ce5bdac5fb88`; [pVAD plugin](https://github.com/FireRedTeam/livekit-plugins-fireredchat-pvad) `a196bb3716cb27358e64dfe4095e0e8de4b6a393`. `.gitmodules` проверен отдельно. [Веса FireRedTeam/fireredchat-pvad](https://huggingface.co/FireRedTeam/fireredchat-pvad/tree/74561b17a50fbe9d8f84dacc453f175cb97f567c), revision `74561b17a50fbe9d8f84dacc453f175cb97f567c`; model card прямо распространяет Apache-2.0 на веса и плагин. Заявлены zh/en, embedding — SpeechBrain ECAPA VoxCeleb, русская оценка не приведена.

`pvad.onnx`: 3 940 567 байт, SHA-256 `2114fd3c3fa87b560eaf4cad6a6e1a0a73aefba08da05521a27bfe2382ef4bdd`. ECAPA ckpt: 83 316 686 байт, SHA-256 `0575cb64845e6b9a10db9bcb74d5ac32b326b8dc90352671d345e2ee3d0126a2`. Все 12 файлов перечислены в `acoustic-weight-hashes.json`.

Реальный CPU/ONNX smoke: явно выбранные первые 5 с синтетического `ru-story.wav` → ECAPA/L2 → 991 последовательное окно по 10 мс. Inference вместе с загрузкой/enrollment занял 2289 мс, средняя вероятность 0,834. Это один и тот же синтетический голос, поэтому число не доказывает отделение телевизора. Совместный max RSS процесса smoke VAP+pVAD — 744 816 640 байт. `torch/torchaudio==2.8.0`, SpeechBrain 1.0.3; зависимости только в группе `acoustic` отдельного venv.

У исходного плагина min speech 160 мс, min silence 400 мс, prefix 500 мс и auto-update по первой реплике. Автоматический enrollment в наш runtime не перенесён. Пока нет допуска, интерфейс не запрашивает образец пользователя, embeddings не создаются и не сохраняются. Модель не управляет endpoint/перебиванием. Для будущего допуска нужен явный сессионный образец, короткие RU/EN/mixed-команды, другой голос/TV/overlap, удаление по end/TTL и три сессии с разными говорящими.

## Воспроизведение исследования

`tools/probe-acoustic.py` принимает локальный каталог моделей, synthetic enrollment WAV и путь JSON. Он не скачивает веса и не записывает embedding. Для группы зависимостей: `uv sync --locked --directory services/voice-analysis --group acoustic`. `acoustic-smoke.json` сохраняет фактический запуск; smoke не является допуском модели. Недопуск оставляет прежний текстовый Jev и базовую политику RU/EN/mixed.
