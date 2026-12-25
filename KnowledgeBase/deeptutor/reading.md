---
type: reference
title: "DeepTutor · Как читать документы и обсуждать видео с привязкой к источнику"
description: "Immersive Reading объединяет документы, веб-страницы, аудио и видео в коллекции. Это также актуальный путь для старых ссылок Watching."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/reading.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/watching-workspace.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/READING_EXTENSIONS.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/video_learning/reading_migration.py
---

# Как читать документы и обсуждать видео с привязкой к источнику

[Все возможности DeepTutor](index.md) · [Проверка версии](evidence.md) · 1.7.7 · `37d9d984`

Immersive Reading объединяет документы, веб-страницы, аудио и видео в коллекции. Это также актуальный путь для старых ссылок Watching.

## Что открыть вместе с преподавателем

Руководство перечисляет PDF, EPUB, Word, таблицы, презентации, Markdown, обычный текст, HTML, загружаемые аудио и видео, веб-адреса, YouTube и Bilibili. Для документа в руководстве указан предел 200 МБ. Для конкретной установки сверяйте `supported-formats`. В API также есть импорт статьи из ZIM. Скан без извлечённого текста может потребовать предварительного OCR.

Материал имеет собственный идентификатор. Внутри пользователя повтор одинакового содержимого позволяет переиспользовать извлечение. Веб-страница хранится как очищенный снимок, повторное получение создаёт редакцию. Коллекция объединяет материалы во вкладках, а беседы сохраняют историю работы с ними. Название `workspace` в адресе коллекции Reading стоит отличать от общей [рабочей области](workspace.md).

## Вопросы к тексту и рисунку

1. `reading_list_tabs` и `reading_switch_tab` находят и меняют активный материал.
2. `material_outline`, `search_material` и `read_material` дают структуру, совпадения с адресами и сам фрагмент. В зависимости от формата единицей может быть страница, глава EPUB, слайд или раздел извлечённого текста. Ссылка вида `[p.7]` требует контекста материала.
3. `view_figure` обращается к иллюстрации. `reader_goto` переносит читателя к нужному месту, `reader_annotate` добавляет пометку. Для закладок, позиции, повторного открытия и экспорта аннотаций есть отдельные операции.
4. В точке расширения `deeptutor.reading_extensions` предусмотрены чтение вслух, учебные подсказки, словарь, опрос и перевод на выбранный язык. Доступность кнопок зависит от установленных расширений. Полезная комбинация для AppSec — сохранить английский первоисточник, запросить русское объяснение и отдельно разобрать термин.

## Видео, субтитры и таймкоды

Здесь обсуждается уже существующая запись. Ссылки вида `[03:12]` и `[1:02:03]` указывают на время. Учебный контекст строится по доступной расшифровке. Если субтитров нет, воспроизведение само по себе не даёт преподавателю сведений о сказанном. Видеоряд и пиксели графика по одной расшифровке достоверно не читаются.

У сервиса есть получение и обновление материала, поток, `subtitles.vtt`, прогресс, заметки и выгрузка `notes.md`, отметки времени и предложения отметок. Для подключений Invidious предусмотрены настройки и операции с учётной записью. У лиц, имеющих ссылку, доступ к воспроизведению и доступ к расшифровке могут различаться.

Старый отдельный Watching переводится в Reading при открытии совместимого разговора. В коде предусмотрена ситуация, когда прежний видеокэш отсутствует, а сама история переписки остаётся. Для создания новой записи см. [генерацию видео](media.md).

[HTTP чтения](catalog/http-materials.md#reading) · [HTTP видеоматериалов](catalog/http-materials.md#video-learning) · [База знаний](knowledge.md)

## Исходники и руководство

[learning-workspace/reading.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/reading.md) · [docs-for-dev/watching-workspace.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/watching-workspace.md) · [docs-for-dev/READING_EXTENSIONS.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/READING_EXTENSIONS.md) · [routers/reading.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/reading.py) · [routers/video_learning.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/video_learning.py) · [video_learning/reading_migration.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/video_learning/reading_migration.py)
