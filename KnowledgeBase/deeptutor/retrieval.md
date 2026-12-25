---
type: reference
title: "DeepTutor · Как выбрать поисковый движок и проверить ответ"
description: "Сравнение девяти вариантов RAG. Сначала проверьте, где хранится индекс, затем уточните тип запроса и требования к доказательству."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/rag/factory.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/customize/rag.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/rag/pipelines/modes.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/rag/source_visuals.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/rag/embedding_binding.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/SOURCE_VISUALS.md
---

# Как выбрать поисковый движок и проверить ответ

[Все возможности DeepTutor](index.md) · [Проверка версии](evidence.md) · 1.7.7 · `37d9d984`

Сравнение девяти вариантов RAG. Сначала проверьте, где хранится индекс, затем уточните тип запроса и требования к доказательству.

## Сравнение поисковых механизмов

| ID в конфигурации | Индекс и запрос | Пример, для которого стоит проверить |
| --- | --- | --- |
| `llamaindex` | Локальное векторное извлечение с гибридным поиском BM25 при доступности. Базовый вариант | Известный термин и несколько близких по смыслу абзацев |
| `pageindex-oss` | Локальная библиотека PageIndex и проход по структуре документа с помощью модели | Длинный учебник с хорошим оглавлением, поиск по главам |
| `pageindex` | Управляемый PageIndex Cloud, доступ к операциям через подключение сервиса | Поиск по документу с внешним управлением. Проверить допустимость передачи материалов |
| `graphrag` | Локальный индекс Microsoft GraphRAG. Среди режимов есть global, local, drift и basic | Сводный вопрос по нескольким документам и связям между темами |
| `lightrag` | Локальный LightRAG с графом и векторным поиском, поддержка обработки разных видов материала зависит от установки | Найти связанные понятия вместе с фрагментами |
| `lightrag-server` | Подключение к отдельному серверу LightRAG | У организации уже есть обслуживаемый корпус |
| `ima` | Запросы в удалённую базу Tencent IMA через API | Владелец ведёт материалы в IMA |
| `weknora` | Запросы к базе на сервере WeKnora | Нужен доступ к существующей внутренней коллекции |
| `kiwix` | Поиск в конкретном архиве ZIM, который отдаёт kiwix-serve | Ограниченный справочник с известной редакцией без копирования всей энциклопедии |

База привязана к провайдеру при создании. Перед сменой движка выясните, требуется ли новая индексация. В [выборе режима](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/rag/pipelines/modes.py) приоритеты идут от явного параметра запроса через настройку конкретной базы и провайдера к его встроенному значению. Названия режимов нельзя произвольно переносить между реализациями.

## От запроса к проверяемой ссылке

- `rag` даёт кандидатов. Помощники [переформулировки](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/rag/query_rewrite.py) и [поиска несколькими запросами](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/rag/smart_retriever.py) полезны, если ученик спрашивает на русском об английском термине. Их наличие не гарантирует запуск на каждой реплике.
- `read_source` нужен для проверки выбранного основания. Для исходного рисунка предусмотрены доступ к странице PDF, извлечённым визуальным объектам и отчёту о покрытии. Запрос строго определённой локальной страницы обходится без семантического поиска.
- При отсутствии графика в извлечённом тексте проверьте `source-page`, `visual-assets` и `visual-coverage`. Если доступна только подпись, проверку чтения осей следует отложить до получения самого рисунка.
- Для векторного индекса сравните привязку эмбеддингов, размерность и активную версию. Умение модели отвечать в чате не означает совместимость с существующими векторами. См. [версии индекса](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/rag/index_versioning.py).

## Как сравнить варианты на одном корпусе

Соберите вопросы четырёх видов — точное слово, перефразирование, связь нескольких глав и фрагмент с иллюстрацией. Заранее укажите правильный документ и страницу. Сравните попадание в первые результаты, доступность оригинала, число внешних обращений, время и стоимость переиндексации. Для воспроизводимой оценки доступны `deeptutor kb eval` и `deeptutor kb eval-diff`. Результат поиска оценивается отдельно от качества объяснения.

[Сбор корпуса](knowledge.md) · [Научный поиск](research.md) · [Реализации API](catalog/http-knowledge.md)

## Исходники и руководство

[rag/factory.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/rag/factory.py) · [customize/rag.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/customize/rag.md) · [pipelines/modes.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/rag/pipelines/modes.py) · [rag/source_visuals.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/rag/source_visuals.py) · [rag/embedding_binding.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/rag/embedding_binding.py) · [docs-for-dev/SOURCE_VISUALS.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/SOURCE_VISUALS.md)
