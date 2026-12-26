---
type: reference
title: "DeepTutor · Рабочие области, личная библиотека и редактор"
description: "Как выбрать между рабочей областью, коллекцией для чтения, базой знаний, избранным и страницей учебной тетради."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/workspaces.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/resources.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/notebook.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/favorites.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/workspaces.md
---

# Рабочие области, личная библиотека и редактор

[Все возможности DeepTutor](index.md) · [Проверка версии](evidence.md) · 1.7.7 · `37d9d984`

Как выбрать между рабочей областью, коллекцией для чтения, базой знаний, избранным и страницей учебной тетради.

## Куда положить результат

| Что сохраняем | Объект | Где продолжать |
| --- | --- | --- |
| Отдельный предмет, проект, набор бесед, инструкции и материалы | Workspace | Переключение между рабочими областями. Проверять рабочую область активной беседы и принадлежность созданных файлов |
| Оригинал и контекст чтения | Материал и коллекция Reading | [Чтение](reading.md), закладки, аннотации и позиция |
| Много документов для поиска | Knowledge Base | [Поисковый корпус](knowledge.md), сведения об индексе и источниках |
| Фрагмент ответа, удачный пример, выдержка | Favorites, исторические названия Notebook и Record | Сохранённые записи с источниками можно копировать, перемещать, экспортировать и использовать при подготовке книги |
| Собственная работа ученика | Learning notebook, Co-Writer, маршрут `/co-writer` | Страница с блоками и обсуждением правок |
| Вопрос для самостоятельной работы | Question Notebook, Practice | [Банк](practice.md), история и следующая дата повторения |
| Подготовленное издание | Book | [Редактирование структуры](books.md), сборка, страницы и контрольные блоки |

Слово `notebook` встречается в нескольких API. При запросе «перенести мой блокнот» сначала выясните, речь о коллекции сохранённых записей, редактируемой странице или банке вопросов. Идентификаторы между ними не взаимозаменяемы.

## Учебная тетрадь и Dito

Страница может иметь подстраницы, обложку, ссылки и обратные ссылки. Можно начать с пустой страницы, импортировать DOCX, Markdown или извлекаемый текст PDF, добавить блоки и закрепить часто используемую работу. Скану нужен текстовый слой.

Ученик выделяет фрагмент и просит объяснить, сократить, переписать, привести пример, перевести или задать вопрос по тексту. Помощник Dito работает рядом с документом. Предлагаемое изменение можно обсудить, принять или отклонить. Ответ можно вставить или сохранить отдельной страницей. В учебную страницу также добавляют задания, карточки и диаграммы.

Путь `/api/documents` включает историю, экспорт, вложения, связанные обсуждения, предложения правок и операции повторения. Для генерации и чтения используются `write_note`, `search_notes`, `note_read` и `note_suggest`. Для зачёта своей работы полезно сохранить состояние до и после применения совета.

## Файлы проекта и перенос

Инструменты `workspace_list`, `workspace_search`, `workspace_read`, `workspace_present` и `workspace_export` обслуживают разные действия. Право найти файл не доказывает право показать его другому пользователю. Подготовка, проверка, перенос корня, экспорт и восстановление рабочей области имеют отдельные операции. Отличайте их от [резервной копии всего сервера](operations.md).

[Документы](catalog/http-materials.md#documents) · [Блокноты](catalog/http-courses.md#notebooks) · [Файлы](catalog/http-knowledge.md) · [Управление рабочими областями](catalog/http-settings.md)

## Исходники и руководство

[learning-workspace/workspaces.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/workspaces.md) · [learning-workspace/resources.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/resources.md) · [learning-workspace/notebook.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/notebook.md) · [learning-workspace/favorites.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/favorites.md) · [routers/co_writer.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/co_writer.py) · [docs-for-dev/workspaces.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/workspaces.md)
