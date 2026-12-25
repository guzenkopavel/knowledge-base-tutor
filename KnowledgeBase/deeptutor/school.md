---
type: reference
title: "DeepTutor · Ученик, школьная программа и права взрослого"
description: "Перед проектированием школьного курса проверьте три независимые настройки — описание ученика, действующие полномочия и выдачу конкретных материалов."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/multi_user/learner_profile.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/multi_user/grants.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/multi_user/learning_access.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/multi_user/guardians.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/multi_user/guardian_reading.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py
---

# Ученик, школьная программа и права взрослого

[Все возможности DeepTutor](index.md) · [Проверка версии](evidence.md) · 1.7.7 · `37d9d984`

Перед проектированием школьного курса проверьте три независимые настройки — описание ученика, действующие полномочия и выдачу конкретных материалов.

## Самая важная граница

**Стандартный пресет `learner` этой ревизии не открывает `mastery_path`.** При изолированной проверке функции `apply_learning_policy` с результатом `learner_grant` были разрешены `chat` и `immersive_reading`. Проверенные `mastery_path`, `deep_question`, `deep_solve` и `deep_research` получили отказ. Это проверка конкретной политики на уровне Python, без реального аккаунта и браузера. Смотрите [методику](evidence.md).

В стандартной конфигурации выбран диапазон `9-12`, зафиксирована роль `teacher`, начальный режим — `immersive_reading`, доступны поверхности чата и чтения. По умолчанию собственная загрузка в Reading отключена. Список назначенных материалов и расширений изначально пуст. Политика хода убирает произвольные инструменты, прямой выбор KB, партнёра и веб-поиск. Инструменты самого открытого материала получают контекст отдельно.

Для школьной интеграции следует отдельно проверять разрешение открыть раздел и разрешение выполнить учебный ход. Успех взрослого в Mastery Path не доказывает доступность того же сценария в профиле ученика. До отдельной проверки продукта это исследование не даёт оснований запускать уроки с детьми.

## Какие данные получает преподаватель

| Поле | Значение для подачи |
| --- | --- |
| `age` | Возраст. Диапазон валидатора профиля 3–120 относится только к проверке данных |
| `grade_level` | Текстовое обозначение класса, года обучения или уровня |
| `curriculum` | Название учебной программы и её контекста |
| `language` | Языковая настройка для преподавателя |
| `reading_level` | Заявленная сложность доступных для чтения материалов |
| `explanation_style` | Предпочитаемая форма объяснений |

Функция `prompt_block` передаёт профиль как данные для адаптации объяснений. Эти поля не задают права, не подтверждают достигнутый уровень и не содержат готовой таблицы равенства российских и английских классов. В политике доступа этой ревизии есть отдельные группы `6-8`, `9-12` и `13-15`. Из этих констант нельзя вывести поддержку всех возрастов или юридические условия применения.

## Представитель ученика

Связь между двумя учётными записями оформляется явно. У неё есть собственный идентификатор и набор прав. Код поддерживает назначение и отзыв связи, просмотр доступных связей и аудит отдельных действий.

| Право | Что предусмотрено |
| --- | --- |
| `view_reports` | Отчёт по ученику, назначенным материалам, чтению и доступным ресурсам. Проверяйте конкретные поля ответа перед показом |
| `assign_materials` | Выбор и назначение книг из доступного каталога. Тело операции использует `book_ids` |
| `manage_restrictions` | Возрастная группа, загрузка, доступные поверхности и расширения |
| `reset_credentials` | Отдельное полномочие для восстановления доступа ученика |

Возможность открыть отчёт не означает разрешения читать произвольную переписку. Для книг отдельно учитываются [уровни доступа](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/multi_user/book_permission.py). Схема отчёта об активности чтения не покрывает автоматически школьный журнал, домашние задания и итоговую аттестацию.

## Что переиспользовать в Persea

Для физики 6-го и 9-го классов полезны поля программы, сложности чтения и способа объяснения. Состав обязательных тем, версию учебного плана и допустимые свидетельства компетенции хранит [региональная модель](../product/persea-learning-domain.md). На синтетических данных стоит проверить назначение одной книги, отказ при отзыве доступа и границы отчёта. Роль «учитель» в настройке голоса сама по себе не выдаёт административных полномочий.

[HTTP учётных записей](catalog/http-platform.md#auth) · [Права и отчёты](catalog/http-platform.md#multi-user) · [Школьная практика Persea](../discovery/persea-school-practice.md)

## Исходники и руководство

[multi_user/learner_profile.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/multi_user/learner_profile.py) · [multi_user/grants.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/multi_user/grants.py) · [multi_user/learning_access.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/multi_user/learning_access.py) · [multi_user/guardians.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/multi_user/guardians.py) · [multi_user/guardian_reading.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/multi_user/guardian_reading.py) · [routers/multi_user.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/multi_user.py)
