---
type: reference
title: "DeepTutor · HTTP по предметным областям"
description: "Указатель для поиска по адресу, operationId, имени обработчика или типу тела запроса. Применимость зависит от версии, набора модулей и полномочий."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/web/contracts/schema/openapi.json
---

# HTTP по предметным областям

[Справочник DeepTutor](../index.md) · [Как читать и обновлять](../evidence.md) · 1.7.7 · `37d9d984`

Указатель для поиска по адресу, operationId, имени обработчика или типу тела запроса. Применимость зависит от версии, набора модулей и полномочий.

[Эталонная схема](https://github.com/HKUDS/DeepTutor/blob/37d9d984/web/contracts/schema/openapi.json) содержит **752 HTTP-операции на 622 путях**. При обходе реально смонтированных обработчиков обнаружены ещё три операции. Локальная сверка охватывает методы и адреса без запроса данных пользователей. Служебные страницы FastAPI для просмотра документации в счёт не входят.

## [Обучение и практика](http-courses.md) · 105

- [mastery-paths](http-courses.md#mastery-paths) · 36
- [question-notebook](http-courses.md#question-notebook) · 24
- [learning-journal](http-courses.md#learning-journal) · 1
- [notebooks](http-courses.md#notebooks) · 15
- [calendar](http-courses.md#calendar) · 15
- [task-board](http-courses.md#task-board) · 7
- [dashboard](http-courses.md#dashboard) · 7

## [Чтение, книги и медиа](http-materials.md) · 157

- [reading](http-materials.md#reading) · 56
- [books](http-materials.md#books) · 41
- [documents](http-materials.md#documents) · 28
- [visualizers](http-materials.md#visualizers) · 7
- [video-learning](http-materials.md#video-learning) · 23
- [voice](http-materials.md#voice) · 2

## [Знания, загрузки и файлы](http-knowledge.md) · 117

- [knowledge-bases](http-knowledge.md#knowledge-bases) · 87
- [marginnote4](http-knowledge.md#marginnote4) · 6
- [imports](http-knowledge.md#imports) · 2
- [attachments](http-knowledge.md#attachments) · 2
- [library](http-knowledge.md#library) · 8
- [outputs](http-knowledge.md#outputs) · 2
- [file-preview](http-knowledge.md#file-preview) · 2
- [workspace-items](http-knowledge.md#workspace-items) · 8

## [Агенты, беседы и память](http-agents.md) · 142

- [partners](http-agents.md#partners) · 52
- [partner-groups](http-agents.md#partner-groups) · 21
- [sessions](http-agents.md#sessions) · 20
- [memory](http-agents.md#memory) · 27
- [personas](http-agents.md#personas) · 5
- [creations](http-agents.md#creations) · 2
- [agent-config](http-agents.md#agent-config) · 2
- [capabilities](http-agents.md#capabilities) · 3
- [tools](http-agents.md#tools) · 1
- [subagents](http-agents.md#subagents) · 9

## [Настройки и рабочие области](http-settings.md) · 125

- [settings](http-settings.md#settings) · 125

## [Платформа, учётные записи и расширения](http-platform.md) · 109

- [system](http-platform.md#system) · 11
- [auth](http-platform.md#auth) · 31
- [multi-user](http-platform.md#multi-user) · 19
- [plugins](http-platform.md#plugins) · 18
- [modules](http-platform.md#modules) · 1
- [skills](http-platform.md#skills) · 12
- [space](http-platform.md#space) · 13
- [live](http-platform.md#live) · 1
- [ready](http-platform.md#ready) · 1
- [health](http-platform.md#health) · 1
- [root](http-platform.md#root) · 1

## За пределами OpenAPI

| HTTP | Исходник |
| --- | --- |
| `GET /api/knowledge-bases/list` | [`list_knowledge_bases_proxy_alias`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/knowledge.py#L3064) |
| `GET /health` | [`health_ready`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/main.py#L546) |
| `HEAD /files/attachments/{session_id}/{attachment_id}/{filename}` | [`get_attachment`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/api/routers/attachments.py#L40) |

Наличие адреса в приложении не делает его стабильным внешним контрактом. Для интеграции сначала используйте задокументированную операцию. Девять WebSocket вынесены в [отдельную таблицу](interfaces.md).
