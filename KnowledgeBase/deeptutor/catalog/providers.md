---
type: reference
title: "DeepTutor · Зависимости, форматы и поставщики"
description: "Срез окружения и справочник реализаций. Для выбора маршрута документа см. [знания](../knowledge.md), а для голосового сценария — [медиа](../media.md)."
sources:
  - https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/provider_registry.py
---

# Зависимости, форматы и поставщики

[Справочник DeepTutor](../index.md) · [Как читать и обновлять](../evidence.md) · 1.7.7 · `37d9d984`

Срез окружения и справочник реализаций. Для выбора маршрута документа см. [знания](../knowledge.md), а для голосового сценария — [медиа](../media.md).

## Проверка модулей в изолированной среде

[module_statuses](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/modules/catalog.py) проверяет пакеты, зависимости и программы. Это диагностика отдельного окружения в дату среза. Вызов отдельных функций из исходников возможен даже при неполной готовности модуля. Доступ к облачным сервисам и их учётные данные не проверялись.

| Модуль | ready | Причины без локальных путей |
| --- | --- | --- |
| `audio-overview` | false | модуль knowledge |
| `books` | false | модуль knowledge, модуль parsing, модуль questions, модуль mastery |
| `calendar` | true | — |
| `co-writer` | false | модуль knowledge |
| `core` | true | — |
| `knowledge` | false | pageindex, llama-index, bm25s, llama-index-vector-stores-faiss, faiss-cpu, numpy, модуль parsing |
| `mastery` | false | модуль knowledge |
| `memory` | true | — |
| `notebook` | true | — |
| `parser-docling` | false | docling, docling-slim, модуль parsing |
| `parser-liteparse` | false | liteparse, модуль parsing |
| `parser-markitdown` | false | markitdown, модуль parsing |
| `parser-pymupdf4llm` | false | pymupdf4llm, модуль parsing |
| `parsing` | false | PyMuPDF, Pillow, python-pptx, pypdf, pdfplumber, reportlab |
| `partners` | false | qrcode, python-telegram-bot, wecom-aibot-sdk, lark-oapi, dingtalk-stream, slack-sdk, slackify-markdown, qq-botpy, python-socketio, msgpack, python-socks, socksio, websocket-client, zulip |
| `providers` | false | anthropic, dashscope, perplexityai, webrouter, oauth-cli-kit |
| `questions` | false | модуль parsing |
| `reading` | false | youtube-transcript-api, модуль knowledge, модуль parsing, модуль mastery |
| `renderer-manim` | false | проверка Manim |
| `research` | false | arxiv |
| `server` | true | — |
| `solve` | true | — |
| `video-lesson` | false | edge-tts |
| `visualize` | true | — |
| `web` | true | — |

## Адаптеры разбора документов

[list_engines](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/parsing/engines/factory.py) сообщает о доступности адаптера. Значение true не подтверждает наличие моделей, удалённого сервиса или корректность конкретного документа.

| ID | available |
| --- | --- |
| [`text_only`](https://github.com/HKUDS/DeepTutor/tree/37d9d984/deeptutor/services/parsing/engines/text_only) | true |
| [`mineru`](https://github.com/HKUDS/DeepTutor/tree/37d9d984/deeptutor/services/parsing/engines/mineru) | true |
| [`docling`](https://github.com/HKUDS/DeepTutor/tree/37d9d984/deeptutor/services/parsing/engines/docling) | false |
| [`markitdown`](https://github.com/HKUDS/DeepTutor/tree/37d9d984/deeptutor/services/parsing/engines/markitdown) | false |
| [`pymupdf4llm`](https://github.com/HKUDS/DeepTutor/tree/37d9d984/deeptutor/services/parsing/engines/pymupdf4llm) | false |
| [`liteparse`](https://github.com/HKUDS/DeepTutor/tree/37d9d984/deeptutor/services/parsing/engines/liteparse) | false |
| [`tika`](https://github.com/HKUDS/DeepTutor/tree/37d9d984/deeptutor/services/parsing/engines/tika) | true |
| [`paddle`](https://github.com/HKUDS/DeepTutor/tree/37d9d984/deeptutor/services/parsing/engines/paddle) | true |

### Расширения файлов

[known_parser_formats](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/parsing/engines/formats.py) вернул 218 значений. Объединение встроенных перечней используется для распознавания, а реальная поддержка зависит от выбранного парсера.

`.3g2`, `.3gp`, `.7z`, `.aac`, `.accdb`, `.adoc`, `.afm`, `.afp`, `.aif`, `.aiff`, `.ar`, `.arj`, `.asc`, `.asciidoc`, `.atom`, `.au`

`.avi`, `.bmp`, `.boxnote`, `.bpg`, `.bz`, `.bz2`, `.cbz`, `.chm`, `.class`, `.cpio`, `.csv`, `.dbf`, `.dclg`, `.dclg.xml`, `.dclx`, `.dgn`

`.dif`, `.dll`, `.doc`, `.docm`, `.docx`, `.dot`, `.dotm`, `.dotx`, `.dwfx`, `.dwg`, `.dylib`, `.ear`, `.ebc`, `.ebcdic`, `.emf`, `.eml`

`.epub`, `.exe`, `.fb2`, `.flac`, `.flv`, `.fodp`, `.fods`, `.fodt`, `.gif`, `.grb`, `.grib`, `.gz`, `.h5`, `.hdf`, `.heic`, `.heif`

`.htm`, `.html`, `.hwp`, `.hwpx`, `.ibooks`, `.ical`, `.icalendar`, `.icns`, `.ico`, `.ics`, `.idml`, `.ifb`, `.ipynb`, `.jar`, `.jbig2`, `.jp2`

`.jpeg`, `.jpg`, `.jpx`, `.json`, `.jsonl`, `.jxl`, `.jxr`, `.key`, `.latex`, `.lzma`, `.m4a`, `.m4v`, `.markdown`, `.mat`, `.mbox`, `.md`

`.mdb`, `.mht`, `.mhtml`, `.mid`, `.midi`, `.mif`, `.mkv`, `.mobi`, `.mov`, `.mp3`, `.mp4`, `.mpeg`, `.mpg`, `.mpp`, `.msg`, `.nc`

`.numbers`, `.nxml`, `.odf`, `.odg`, `.odm`, `.odp`, `.ods`, `.odt`, `.oga`, `.ogg`, `.ogv`, `.one`, `.opus`, `.otf`, `.otg`, `.oth`

`.otp`, `.ots`, `.ott`, `.oxps`, `.p12`, `.p7m`, `.p7s`, `.pages`, `.pam`, `.pbm`, `.pdf`, `.pfx`, `.pgm`, `.plist`, `.png`, `.pnm`

`.pot`, `.potm`, `.potx`, `.ppam`, `.ppm`, `.pps`, `.ppsm`, `.ppsx`, `.ppt`, `.pptm`, `.pptx`, `.psd`, `.pst`, `.pub`, `.qmd`, `.qpw`

`.rar`, `.rmd`, `.rss`, `.rtf`, `.sas7bdat`, `.sldm`, `.sldx`, `.so`, `.spx`, `.sqlite`, `.sqlite3`, `.svg`, `.tar`, `.tar.gz`, `.tex`, `.text`

`.tgz`, `.tif`, `.tiff`, `.tmx`, `.tnef`, `.tsd`, `.tsv`, `.ttf`, `.txt`, `.vsd`, `.vsdm`, `.vsdx`, `.vssm`, `.vssx`, `.vstm`, `.vstx`

`.vtt`, `.wacz`, `.war`, `.warc`, `.wav`, `.webm`, `.webp`, `.wmf`, `.wpd`, `.xbrl`, `.xcf`, `.xhtml`, `.xlf`, `.xliff`, `.xls`, `.xlsb`

`.xlsm`, `.xlsx`, `.xlt`, `.xltm`, `.xltx`, `.xml`, `.xps`, `.xz`, `.z`, `.zip`

## Модели

[PROVIDERS](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/provider_registry.py) содержит 53 имени, в том числе совместимые шлюзы и локальные подключения. Это перечень конфигураций, без гарантии определённой модели, функции или тарифа.

`custom`, `custom_anthropic`, `azure_openai`, `openrouter`, `edenai`, `aihubmix`, `siliconflow`, `modelgo`, `novita`

`atlascloud`, `unifically`, `cheaperinference`, `api_route`, `requesty`, `futureinfra`, `opper`, `y_api`, `onomeo`

`runcrate`, `llmtr`, `cloudgpu`, `standardcompute`, `volcengine`, `volcengine_coding_plan`, `byteplus`, `byteplus_coding_plan`, `anthropic`

`openai`, `openai_codex`, `github_copilot`, `codebuddy`, `claude_code`, `deepseek`, `gemini`, `zhipu`, `dashscope`

`moonshot`, `minimax`, `minimax_anthropic`, `mistral`, `xai`, `stepfun`, `xiaomi_mimo`, `vllm`, `ollama`

`lm_studio`, `litellm`, `llama_cpp`, `lemonade`, `ovms`, `nvidia_nim`, `groq`, `qianfan`

## Интернет-поиск

[list_providers](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/search/providers/__init__.py) возвращает 21 имя. Работоспособность зависит от настроек, сети и доступа.

`aliyun_iqs`, `bocha`, `brave`, `deepseek`, `doubao`, `doubao_custom`, `duckduckgo`, `firecrawl`, `google_browser_scraper`, `jina`, `perplexity`, `qianfan`, `searchapi`, `searxng`, `serper`, `serply`, `specstream`, `tavily`, `webrouter`, `you`, `zhipu`

## Адаптеры генерации и речи

Имя файла ведёт к реализации. Для речи разделены два направления по классам адаптеров.

| Вид | Адаптер | Классы файла |
| --- | --- | --- |
| `embedding` | [`cohere`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/embedding/adapters/cohere.py) | `CohereEmbeddingAdapter` |
| `embedding` | [`dashscope_native`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/embedding/adapters/dashscope_native.py) | `DashScopeMultiModalEmbeddingAdapter` |
| `embedding` | [`gemini`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/embedding/adapters/gemini.py) | `GeminiEmbeddingAdapter` |
| `embedding` | [`jina`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/embedding/adapters/jina.py) | `JinaEmbeddingAdapter` |
| `embedding` | [`nvidia_nim`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/embedding/adapters/nvidia_nim.py) | `NvidiaNIMEmbeddingAdapter` |
| `embedding` | [`ollama`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/embedding/adapters/ollama.py) | `OllamaEmbeddingAdapter` |
| `embedding` | [`openai_compatible`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/embedding/adapters/openai_compatible.py) | `OpenAICompatibleEmbeddingAdapter` |
| `embedding` | [`openai_sdk`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/embedding/adapters/openai_sdk.py) | `OpenAISDKEmbeddingAdapter` |
| `embedding` | [`volcengine`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/embedding/adapters/volcengine.py) | `VolcengineEmbeddingAdapter` |
| `imagegen` | [`atlascloud`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/imagegen/adapters/atlascloud.py) | `AtlasCloudImagegenAdapter` |
| `imagegen` | [`chat_completions`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/imagegen/adapters/chat_completions.py) | `ChatCompletionsImagegenAdapter` |
| `imagegen` | [`dashscope`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/imagegen/adapters/dashscope.py) | `DashScopeImagegenAdapter` |
| `imagegen` | [`openai_compat`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/imagegen/adapters/openai_compat.py) | `OpenAICompatImagegenAdapter` |
| `videogen` | [`async_task`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/videogen/adapters/async_task.py) | `AsyncTaskVideogenAdapter` |
| `videogen` | [`atlascloud`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/videogen/adapters/atlascloud.py) | `AtlasCloudVideogenAdapter` |
| `videogen` | [`dashscope`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/videogen/adapters/dashscope.py) | `DashScopeVideogenAdapter` |
| `videogen` | [`xai`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/videogen/adapters/xai.py) | `XaiVideogenAdapter` |
| `voice` | [`dashscope`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/voice/adapters/dashscope.py) | `DashScopeTTSAdapter`, `DashScopeSTTAdapter` |
| `voice` | [`deepseek`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/voice/adapters/deepseek.py) | `DeepSeekTTSAdapter` |
| `voice` | [`edge`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/voice/adapters/edge.py) | `EdgeTTSAdapter` |
| `voice` | [`gemini`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/voice/adapters/gemini.py) | `GeminiTTSAdapter` |
| `voice` | [`mimo`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/voice/adapters/mimo.py) | `MiMoTTSAdapter` |
| `voice` | [`minimax`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/voice/adapters/minimax.py) | `MiniMaxTTSAdapter` |
| `voice` | [`mistral`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/voice/adapters/mistral.py) | `MistralTTSAdapter`, `MistralSTTAdapter` |
| `voice` | [`openai_compat`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/voice/adapters/openai_compat.py) | `OpenAICompatTTSAdapter`, `OpenRouterTTSAdapter`, `OpenAICompatSTTAdapter` |
| `voice` | [`volcengine`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/voice/adapters/volcengine.py) | `VolcengineTTSAdapter`, `VolcengineSTTAdapter` |
| `voice` | [`xai`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/services/voice/adapters/xai.py) | `XaiTTSAdapter`, `XaiSTTAdapter` |

## Каналы общения

[`dingtalk`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/partners/channels/dingtalk.py), [`discord`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/partners/channels/discord.py), [`email`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/partners/channels/email.py), [`feishu`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/partners/channels/feishu.py), [`matrix`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/partners/channels/matrix.py), [`mattermost`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/partners/channels/mattermost.py), [`mochat`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/partners/channels/mochat.py), [`msteams`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/partners/channels/msteams.py), [`napcat`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/partners/channels/napcat.py), [`qq`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/partners/channels/qq.py), [`slack`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/partners/channels/slack.py), [`telegram`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/partners/channels/telegram.py), [`wecom`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/partners/channels/wecom.py), [`weixin`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/partners/channels/weixin.py), [`whatsapp`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/partners/channels/whatsapp.py), [`zulip`](https://github.com/HKUDS/DeepTutor/blob/37d9d984/deeptutor/partners/channels/zulip.py).

Конфигурацию, пакеты и привязку к партнёру нужно проверять по каждому каналу.
