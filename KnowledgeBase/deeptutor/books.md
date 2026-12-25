---
type: reference
title: "DeepTutor · Как из материалов получить интерактивный учебник"
description: "Book Engine поддерживает согласование структуры, генерацию по страницам, интерактивные задания, локальные правки и повторную сборку."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/books.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/models.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/compiler.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/estimate.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/authoring.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/export.py
---

# Как из материалов получить интерактивный учебник

[Все возможности DeepTutor](index.md) · [Проверка версии](evidence.md) · 1.7.7 · `37d9d984`

Book Engine поддерживает согласование структуры, генерацию по страницам, интерактивные задания, локальные правки и повторную сборку.

## От замысла до страницы

1. `BookInputs` связывает тему с выбранными базами, блокнотами, вопросами и фрагментами истории диалога. Выбранные сообщения могут фиксироваться как снимки. Для книги по общему шаблону особенно важно не включить личный разговор другого ученика.
2. Предложение `BookProposal` позволяет проверить охват глав. `Spine` фиксирует структуру, в том числе главы и связи понятий. Доступны уровни глубины `brief`, `standard` и `deep`. Граф книги служит навигации по этому изданию.
3. До подтверждения полезно запросить `estimate-basis`. Оценка строится по шаблонам глав, числу запланированных действий и блокам. Это основание для оценки расходов. Точную стоимость провайдера и число повторных генераций оно не гарантирует.
4. Компилятор планирует страницы и генерирует отдельные блоки. Состояния `paused`, `error` и частичная готовность страницы `partial` имеют разный смысл. Проверяйте пригодность уже созданных блоков перед запуском полной пересборки.
5. У ученика есть просмотр, закладки, попытки, диалог о странице, углубление по фрагменту и сохранение выбранного материала для дальнейшей работы. [Модель прогресса](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/progress.py) относится к книге. Прогресс посещения страниц не равен подтверждённому навыку.

## Все 19 типов блоков этой ревизии

| Задача | Значения `BlockType` | Что можно построить |
| --- | --- | --- |
| Дать изложение | `text`, `section`, `callout`, `deep_dive` | Короткое введение, раздел с подразделами, важная оговорка, дополнительное объяснение |
| Дать опору для работы | `figure`, `interactive`, `animation`, `code`, `timeline`, `concept_graph` | Рисунок, управляемая модель, анимация, пример кода, шкала времени, карта понятий |
| Собрать практику | `quiz`, `flash_cards`, `diagnostic`, `pretest`, `retrieval_practice`, `error_diagnosis`, `module_test` | Самопроверка, стартовая диагностика, воспроизведение, объяснение ошибки и проверка модуля |
| Зафиксировать работу | `user_note`, `progress_dashboard` | Личный комментарий и сводка по книге |

Тип в модели не гарантирует ручную вставку через каждый интерфейс. Список доступных операций сверяйте с `block-types` и действующим редактором.

## Как исправлять книгу

Для адресной правки есть вставка, перенос, изменение типа, правка содержимого, повторная генерация и удаление блока. Для диалоговой правки используется `propose_book_edit` с последующим просмотром предложения. Отдельно доступны операции подтверждения, отмены правки, компиляции страницы, приостановки и возобновления. Смотрите [HTTP книг](catalog/http-materials.md#books) и `/ws/books`.

Для сопровождения издания есть `book health` и `book refresh-fingerprints`. Сначала выясните, какие материалы изменились. Обновление контрольных признаков файлов не доказывает актуальность учебного вывода. При экспорте в Markdown живые блоки могут превращаться в описание или указатель. Не обещайте интерактивность за пределами исходного интерфейса.

**Пример для физики.** Одну последовательность координат можно использовать как рисунок линейки, интерактивный график и задачу на расчёт. Если анимация уже раскрыла остановку, повтор того же сюжета даёт тренировку. Для проверки переноса нужен новый пример. [Персональная библиотека Persea](../discovery/persea-learning-library.md).

## Какие данные можно перенести в занятие

[Проба на 37d9d984](../discovery/experiments/persea-deeptutor-library.py) проверяет локальные функции Book Engine на синтетических ответах. Внешняя модель не вызывалась. Страница книги в браузере не открывалась.

- [Timeline](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/blocks/timeline.py) возвращает `date`, `title` и `description`. В опыте пять событий А-17 сохранили время и порядок, дополнительные ID отсутствовали. [Запрос модели](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/prompts/en/timeline.yaml) рассчитан на 4–8 событий. На специально удлинённом входе из девяти в результат попали первые восемь, без возвращения Анны в 10:00. Прежде чем управлять макетами по шкале, проверить обязательные события и сопоставить их с исходными ID.
- [Quiz](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/blocks/quiz.py#L83) при извлечении тестового вопроса сохранил `correct_answer` и `explanation` вместе с текстом. Это внутренний результат. Из него не следует, что штатный клиент показывает ответ до сдачи. Для проверочного занятия нужна отдельная открытая проекция.
- [Interactive](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/blocks/interactive.py) описывает готовый HTML-документ. [Animation](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/blocks/animation.py) подготавливает видео через Manim. Это вывод из кода. Их генерация в пробе не выполнялась. Для пилота Persea принимает разрешённые данные и материалы. Выбор учеником двух точек требует поддерживаемого компонента с явным результатом.

[Проверка смысла графика](media.md#проверка-смысла-графика) · [Библиотека инструментов Persea](../product/persea-learning-tools.md).

## Как книга готовит интерактивный блок

[InteractiveGenerator](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/blocks/interactive.py#L138) берёт тему блока, контекст главы, цели и язык. Для подготовки вызывает `VisualizePipeline.run_analysis` с `render_mode="html"`. Затем `run_code_generation` получает результаты анализа. На выходе один HTML-документ в `code.content`, описание и `chart_type`. [Компонент книги](https://github.com/HKUDS/DeepTutor/blob/37d9d984/web/app/%28workspace%29/learning/books/components/blocks/InteractiveBlock.tsx#L13) строит из блока объект визуализации и передаёт его общему просмотрщику.

[Нормализация документа](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/blocks/interactive.py#L95) проверяет начало и конец документа. При пустом ответе или характерном обрыве `_OutOfRoom` генератор один раз повторяет написание страницы, меняя режим рассуждения. Повторный анализ главы при этом не вызывается. В [локальной пробе](../discovery/experiments/persea-deeptutor-interactive.py) на обрезанном G6 и затем полном документе получены один анализ и два вызова генерации кода. Для бюджета учитывать оба вызова.

Запись `Passed local validation.` означает прохождение [локальной проверки](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/visualize/utils.py#L195). Статическая страница с текстом прошла этот путь. В отдельном [режиме визуализации](media.md#интерактивная-страница-и-граница-проверки) проверяются дополнительные признаки интерактивности. Ни одна из этих проверок не нажимает кнопку сброса. Для Persea книжный блок полезен, если замысел зависит от объяснения в главе. Для испытания самого инструмента нужны [отдельные пробы](../product/persea-learning-tools.md#как-проверить-интерактивный-прототип).

## Исходники и руководство

[learning-workspace/books.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/books.md) · [book/models.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/models.py) · [book/compiler.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/compiler.py) · [book/estimate.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/estimate.py) · [book/authoring.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/authoring.py) · [book/export.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/book/export.py)
