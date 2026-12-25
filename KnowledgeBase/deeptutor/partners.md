---
type: reference
title: "DeepTutor · Собеседники, групповые занятия и подключённые агенты"
description: "Partner — постоянный собеседник со своей ролью. Канал доставляет разговор. Подключённого агента можно пригласить как консультанта или передать ему ответ."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/channels/index.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/customize/agents.md
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/handoff/capability.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/partner_groups/modes.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/subagent/registry.py
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/partner_memory.py
---

# Собеседники, групповые занятия и подключённые агенты

[Все возможности DeepTutor](index.md) · [Проверка версии](evidence.md) · 1.7.7 · `37d9d984`

Partner — постоянный собеседник со своей ролью. Канал доставляет разговор. Подключённого агента можно пригласить как консультанта или передать ему ответ.

## Один собеседник

У Partner есть идентичность, язык, описание роли и поведения (`soul`), ресурсы, рабочее окружение, разрешённые инструменты и история. Возможна подготовка нового партнёра через `propose_partner`. У управления есть черновики, подтверждение, запуск, остановка, перезагрузка, архивирование, расписание, беседы и настройка каналов.

Персона меняет манеру ответа существующего ассистента. Для отдельного характера с собственным продолжением и рабочими ресурсами исследуйте Partner. У назначенного партнёра память отношений связана с конкретным пользователем. `partner_read` читает доступные слои, `partner_memorize` пишет в память отношений, `partner_search` ищет по истории партнёра. Общий L3 пользователя в этом механизме доступен для чтения. Для администратора и внешних каналов в коде есть особенности совместимости. Не предполагайте автоматически одинаковую изоляцию всех каналов.

## Как организовать обсуждение

| Режим группы | Ход работы | Пример для занятия |
| --- | --- | --- |
| `panel_parallel` | Участники готовят мнения параллельно | Получить независимые первоначальные объяснения графика |
| `sequential` | Участники отвечают по очереди | Методист формулирует задание, затем преподаватель уточняет формулировку |
| `debate` | Позиции и возражения | Сопоставить два объяснения, почему средняя скорость вычислена по-разному |

Есть общая доска `whiteboard`, история, закрепления, сводка, вызов участника через `invoke_other` и операции согласования вызовов. Количество участников влияет на задержку и расход. Согласие нескольких персонажей не образует независимых первоисточников. Для занятия в Persea этот механизм можно рассматривать отдельно от одного ведущего учителя.

## Консультация, передача хода или импорт

- `consult_subagent` позволяет DeepTutor задать вопрос другому исполнителю и самому сформулировать итог.
- `handoff` передаёт ответ партнёру или подключённому агенту. Поддерживается продолжение связанной беседы. Это механизм маршрутизации, а не двенадцатый режим манифеста.
- В My Agents возможен импорт историй Claude Code, Codex и ChatGPT. Можно искать, продолжать и использовать выбранную историю как ссылку. Импортированные сообщения — сторонний контекст. Их права и точность требуют проверки.
- В локальном реестре найдены `claude_code`, `codex`, `grok`, `antigravity`, `kimi`, `opencode`, `mimo`, `hermes`, `hermes_remote`, `openclaw`, `deepseek_harness` и `acp`. Регистрация адаптера не устанавливает соответствующее приложение и не авторизует доступ.

## Каналы

Есть реализации для Telegram, Discord, Slack, Microsoft Teams, Matrix, Mattermost, Zulip, WhatsApp, почты, DingTalk, Feishu, WeCom, Weixin, QQ, NapCat и MoChat. Официальный QQ и NapCat представлены разными классами. Доступность зависит от библиотек и подключения. [Все 16 реализаций](catalog/providers.md#каналы-общения).

Отдельная страница [Whisper](https://github.com/HKUDS/DeepTutor/blob/37d9d984/web/app/%28workspace%29/whisper/page.tsx) проверяет доступность `whisper_visitor` и `whisper_trainee`. Это роли специальной комнаты. Их нет среди встроенных режимов этой ревизии. Совпадение названия с распознаванием речи не означает голосовой API.

[HTTP партнёров и групп](catalog/http-agents.md) · [Роли и память](memory.md) · [Подключения](extensions.md)

## Исходники и руководство

[channels/index.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/channels/index.md) · [customize/agents.md](https://github.com/HKUDS/DeepTutor/blob/37d9d984/docs/pages/en/docs/customize/agents.md) · [handoff/capability.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/capabilities/handoff/capability.py) · [partner_groups/modes.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/partner_groups/modes.py) · [subagent/registry.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/subagent/registry.py) · [tools/partner_memory.py](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/tools/partner_memory.py)
