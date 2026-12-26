---
type: reference
title: "DeepTutor · Что помнит преподаватель и как меняется его роль"
description: "Поисковые ориентиры — Memory L1/L2/L3, Learning Journal, персона, стиль объяснения, личная история и память пары."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/memory.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/memory/ops.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/learning_journal/__init__.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/persona/service.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/partner_memory.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/core/response_languages.py
---

# Что помнит преподаватель и как меняется его роль

[Все возможности DeepTutor](index.md) · [Проверка версии](evidence.md) · 1.7.7 · `37d9d984`

Поисковые ориентиры — Memory L1/L2/L3, Learning Journal, персона, стиль объяснения, личная история и память пары.

## Пять источников контекста

| Вопрос | Где искать | Как использовать |
| --- | --- | --- |
| Как обращаться и объяснять | Персона, профиль аккаунта, язык, предпочтения | Меняет подачу. Данные могут быть заявлены самим человеком |
| На чём остановились в свободной учёбе | `learning_status`, `learning_update` и Learning Journal | Долгосрочная задача, передача контекста следующей встрече, записи о решениях |
| Какой вопрос остался открытым | [Mastery Path](mastery.md) и состояние попытки | Восстанавливает конкретную работу, включая прогресс внутри группы |
| Какие знания и предпочтения выведены из истории | Memory, `read_memory`, `write_memory` | Возвращает предположения и контекст с разной точностью происхождения |
| Что знает конкретный собеседник | Память и история [Partner](partners.md) | Отношения с данным партнёром и доступные общие сведения отделяются от других собеседников |

## От истории к персонализации

1. **L1** отражает исходные объекты рабочих областей. Снимок хранит признаки изменений, метки и ссылки. Обновление снимка и подготовка вывода — разные этапы.
2. **L2** собирает сводки по источникам. Утверждение может ссылаться на исходный объект, например конкретную беседу или страницу. В руководстве перечислены чат, блокнот, тесты, база, книга, партнёр и редактор.
3. **L3** объединяет сведения между областями. Основные разделы — `profile`, `recent`, `scope` и `preferences`. Для автоматически собранных разделов ссылки могут указывать на категорию L2. Поэтому на графе памяти не вся цепочка до конкретной реплики доказана.

В [API памяти](catalog/http-agents.md#memory) есть обзор, снимок, обновление, аудит, поиск конфликтующих и повторяющихся записей, просмотр изменений, управление запусками, резервные копии и отмена. Перед использованием вывода в профиле компетенций проверяйте источник. Фраза «я изучал мобильную безопасность» полезна для выбора стартового вопроса. Для подтверждения навыка нужна работа.

## Личность и языки

Персона задаёт роль, тон и инструкции собеседника. У установки есть исходные варианты `peer`, `teacher` и `research-assistant`. У владельца могут быть собственные персоны. Персона, конкретная модель, голос синтеза и `mastery_session_mode` настраиваются раздельно. Преподаватель может оставаться одним и тем же при смене языка объяснения.

В перечне допустимых языков ответа 20 кодов — `en`, `zh`, `zh-tw`, `ja`, `ko`, `es`, `fr`, `de`, `ru`, `pt`, `it`, `ar`, `pl`, `uk`, `ms`, `vi`, `tr`, `hi`, `hu`, `fa`. Отсутствие принудительного выбора для беседы оставляет настройку аккаунта. Совпадение с языками интерфейса, голосов, распознавания и ресурсов зависит от конкретной интеграции.

**Применение.** Для англоязычного первоисточника можно выбрать русское объяснение и словарь в Reading. Заявленный уровень чтения в [профиле](school.md) не заменяет диагностику. В Persea уже определены [границы учебной памяти](../discovery/persea-learner-profile.md) и [роли преподавателя](../discovery/persea-teacher-profile.md). Отдельно решается, какой минимальный контекст разрешено передать движку.

## Исходники и руководство

[learning-workspace/memory.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/memory.md) · [memory/ops.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/memory/ops.py) · [learning_journal/__init__.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/learning_journal/__init__.py) · [persona/service.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/persona/service.py) · [tools/partner_memory.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/partner_memory.py) · [core/response_languages.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/core/response_languages.py)
