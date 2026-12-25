---
type: reference
title: "DeepTutor · Научный поиск, исследование и разбор задачи"
description: "Выбор между поиском одного источника, исследовательским отчётом, проверкой публикации и пошаговым решением."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/research.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/SCIENTIFIC_RESEARCH.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/research/pipeline.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/research_tools.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/knowledge_frontier.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/vision-solver.md
---

# Научный поиск, исследование и разбор задачи

[Все возможности DeepTutor](index.md) · [Проверка версии](evidence.md) · 1.7.7 · `37d9d984`

Выбор между поиском одного источника, исследовательским отчётом, проверкой публикации и пошаговым решением.

## Что выбрать для запроса

| Вопрос | Механизм | Ограничение |
| --- | --- | --- |
| «Что сказано в имеющихся документах?» | `rag`, `read_source`, `kb_files` | Поиск только по доступному корпусу |
| «Какие источники есть в сети?» | `web_search` для обнаружения, `web_fetch` для чтения выбранной страницы | Найденная ссылка не гарантирует доступность самого материала |
| «Какие научные работы и заметки уже есть?» | `paper_search`, `zotero_search`, `research_lit` | Проверять провайдера, версию работы, полноту поиска и права на библиотеку |
| «Что нового по темам моей базы?» | `knowledge_frontier` использует имеющийся корпус как отправную точку для поиска свежих работ arXiv | Результаты обнаружения не добавляются автоматически в общую базу |
| «Покажи страницу с рисунком» | `preprint`, действия `read` и `figures` | Рендер страницы подтверждает, что она получена. Что именно распознала модель, проверяют отдельно |
| «Совпадает ли описание статьи с указанным кодом?» | `research_audit` сопоставляет фрагменты публикации и статических файлов конкретной редакции GitHub | Выполнение эксперимента и воспроизводимость результатов этим не проверяются |
| «Как решить задачу?» | `deep_solve`, `solve_plan`, `solve_finish_step`, `solve_replan` | Ход решения может содержать помощь. Учитывайте это при оценке ученика |

## Deep Research

Режим `deep_research` проходит уточнение вопроса, декомпозицию, сбор сведений и подготовку отчёта. Используются очередь тем, накопленные источники и ссылки. По мере исследования могут появляться дополнительные вопросы. В конце формируется связный текст с основаниями. Итог ответа обычного чата и отчёт отличаются объёмом работы и расходами на обращения к модели и внешним источникам.

Для материала курса стоит сохранять исходный вопрос, ограничения по источникам, дату, версии, ссылки на проверенные фрагменты и непокрытые утверждения. Научная статья и пересказ автора блога могут содержать разные основания. Перед учебной публикацией уточняйте, на какой странице действительно сформулирован нужный вывод.

Для `preprint` в этой версии описаны пределы одного прохода в 20 страниц и 36 000 символов. При работе с рисунками в текущий контекст может попасть до двух изображений. Для `research_audit` предусмотрено до восьми статических файлов. Указывайте фактический охват проверки. В научном поиске есть интеграции alphaXiv и исследовательских MCP при соответствующем подключении.

## Solve и Vision Solver

Для фотографии задачи используется режим Solve с вложением. Отдельно существуют [обработка изображения](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/vision_solver/vision_solver_agent.py) и анализ геометрических построений через GeoGebra. Полезный порядок для графика — убедиться, что видны оси и единицы, переспросить неразборчивую отметку, после этого перейти к расчёту. Файл с полным решением и попытка ученика должны различаться в последующем разборе.

[Карта инструментов](catalog/tools.md) · [Генерация вопросов](practice.md) · [Библиотека](knowledge.md)

## Исходники и руководство

[learning-workspace/research.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/research.md) · [docs-for-dev/SCIENTIFIC_RESEARCH.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs-for-dev/SCIENTIFIC_RESEARCH.md) · [research/pipeline.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/agents/research/pipeline.py) · [tools/research_tools.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/research_tools.py) · [tools/knowledge_frontier.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/knowledge_frontier.py) · [learning-workspace/vision-solver.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/learning-workspace/vision-solver.md)
