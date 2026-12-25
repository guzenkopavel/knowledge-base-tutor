---
type: reference
title: "DeepTutor · Голос, аудиообзоры, визуализация, анимация и видео"
description: "Различайте синтез одной фразы, генерацию готового учебного материала и обсуждение уже существующего видео. Для этих задач предусмотрены разные входы."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/voice.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/VOICE_CONFIGURATION.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/audio_overview/request_config.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/visualizers/builtin.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/video_lesson/capability.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/multimodal-studio/math-animator.md
---

# Голос, аудиообзоры, визуализация, анимация и видео

[Все возможности DeepTutor](index.md) · [Проверка версии](evidence.md) · 1.7.7 · `37d9d984`

Различайте синтез одной фразы, генерацию готового учебного материала и обсуждение уже существующего видео. Для этих задач предусмотрены разные входы.

## Речь

- `POST /api/voice/stt` принимает запись для распознавания, `POST /api/voice/tts` синтезирует текст. Для выдачи аудио есть потоковый вариант. Конфигурация моделей, выбор голоса, предварительное прослушивание, подготовка текста и обработка аудио вынесены в службы.
- Сервисы TTS и STT задаются независимо от подключения языковой модели. Есть настройки автоматического озвучивания и чтения математического текста. [Таблица адаптеров](catalog/providers.md#адаптеры-генерации-и-речи) различает направления по классам. Доступность конкретного голоса и языка проверяют пробой.
- По описанию маршрута голос используется как общая служба авторизованных пользователей. Проверку доступа к его вызову в конкретной установке нужно отличать от выдачи модели LLM. Политика показа определённой карточки остаётся отдельным вопросом.
- Для непрерывного звонка Persea дополнительно нужны остановка звука, обнаружение перебивания, связь черновика с ответом и подтверждение воспроизведения. Два HTTP-метода сами по себе этих свойств не подтверждают. [Голосовой контур проекта](../architecture/voice-runtime.md).

## Создание материалов

| Что получить | Механизм | Условия |
| --- | --- | --- |
| Диалог ведущего и эксперта по базе | `audio_overview` | Подбор контекста, сценарий, озвучка, публикация. Цель 1–15 минут, по умолчанию 5. Отдельные голоса `host_voice` и `expert_voice`. Число фрагментов 1–12, по умолчанию 6 |
| Статичная иллюстрация или короткий ролик по запросу | `imagegen`, `videogen` | Выбор внешнего генератора и модели в конфигурации. Сами инструменты доступны по настройкам |
| Объясняющий график или интерактивная схема | `visualize` и `submit_visualization` | Автовыбор или явный `render_mode`, проверка представления, результат для клиента |
| Математическое построение | `math_animator` | Сцена Manim, контроль построения, повтор при ошибке и результат в виде видео или последовательности кадров. Проверить Manim, FFmpeg, LaTeX и dvisvgm |
| Короткий урок с репликами и субтитрами | `video_lesson` | Подготовка сцены Remotion, проверка раскладки и рендер. Для установки из исходников руководство указывает Node.js 22+ и npm. Для озвучки используется настройка TTS либо запасной вариант Edge |
| Существующая запись с обсуждением | [Reading](reading.md) | Первичный материал, расшифровка и позиция в записи. Генерация видео не нужна |

## Восемь встроенных типов визуализации

`svg` подходит для схемы или отдельного рисунка. `mermaid` и `mindmap` — для структуры и связей. `chartjs` — для графиков по числам. `html` — для интерактивного элемента. `geogebra` — для геометрии. `manim_image` и `manim_video` — для кадра либо анимации. Доступные типы зависят от реестра и установленных компонентов. Для Manim параметры `quality`, `style_hint` и `enable_visual_review` предусмотрены [конфигурацией визуализации](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/runtime/request_contracts.py#L57). Проверка кадров добавляет вызовы и время.

Для физики 6-го класса возможна линейка с движущейся точкой, для 9-го — график координаты от времени с управляемым интервалом. Такие представления должны опираться на одни исходные числа. Проверять корректность рисунка и самостоятельность последующего ответа нужно раздельно.

## Что с аватаром

[Страница avatar-preview](https://github.com/HKUDS/DeepTutor/blob/37d9d984/web/app/%28utility%29/avatar-preview/page.tsx) демонстрирует статусы значка беседы в боковой панели. Она не доказывает наличие говорящего персонажа с синхронизацией губ, жестов и перебивания. Для будущего аватара полезны разрешённая речь, метки материала и состояние хода. Готовый полный контур такого преподавателя в исследованной версии не установлен.

[Голосовые методы и визуализаторы](catalog/http-materials.md) · [Аудиообзор и видеоурок](catalog/runtime.md)

## Исходники и руководство

[routers/voice.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/voice.py) · [docs-for-dev/VOICE_CONFIGURATION.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/VOICE_CONFIGURATION.md) · [audio_overview/request_config.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/audio_overview/request_config.py) · [visualizers/builtin.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/visualizers/builtin.py) · [video_lesson/capability.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/video_lesson/capability.py) · [multimodal-studio/math-animator.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/multimodal-studio/math-animator.md)
