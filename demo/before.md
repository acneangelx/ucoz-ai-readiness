# AI Readiness — https://zerno-coffee.usite.pro/

**Оценка: 26/100** · критичных: 10 · предупреждений: 20 · пройдено: 25

| Категория | Оценка | Максимум |
|---|---:|---:|
| Обнаружение и индексация | 13 | 25 |
| Структурированные данные | 0 | 30 |
| Метаданные и семантика | 13 | 25 |
| Контент для AI-агентов | 0 | 20 |

## Критичные проблемы

- **robots.ai_bots**: Для AI-ботов есть явный запрет: GPTBot, OAI-SearchBot, ClaudeBot, PerplexityBot, Google-Extended.
- **robots.allows_root**: Директива «Disallow: /» закрывает сайт целиком (признак карантина или полного запрета).
- **jsonld.present**: На страницах нет JSON-LD — AI-система не понимает сущности сайта.
- **images.alt**: alt есть у 0 из 2 изображений. — `https://zerno-coffee.usite.pro/`
- **images.alt**: alt есть у 0 из 1 изображений. — `https://zerno-coffee.usite.pro/index/0-2`
- **meta.description**: Нет <meta name="description"> — агент не получит краткое описание страницы. — `https://zerno-coffee.usite.pro/`
- **meta.description**: Нет <meta name="description"> — агент не получит краткое описание страницы. — `https://zerno-coffee.usite.pro/index/0-2`
- **meta.description**: Нет <meta name="description"> — агент не получит краткое описание страницы. — `https://zerno-coffee.usite.pro/index/0-3`
- **meta.description**: Нет <meta name="description"> — агент не получит краткое описание страницы. — `https://zerno-coffee.usite.pro/index/voprosy_i_otvety/0-4`
- **llms.present**: /llms.txt недоступен (HTTP 404) — у AI-агентов нет карты сайта.

## Предупреждения

- **robots.sitemap_ref**: В robots.txt нет директивы Sitemap:.
- **content.visible_text**: Видимого текста без JS: 414 символов. — `https://zerno-coffee.usite.pro/index/0-2`
- **content.visible_text**: Видимого текста без JS: 543 символов. — `https://zerno-coffee.usite.pro/index/voprosy_i_otvety/0-4`
- **headings.h1**: На странице 2 <h1> — нужен ровно один. — `https://zerno-coffee.usite.pro/`
- **meta.og_description**: Нет og:description. — `https://zerno-coffee.usite.pro/`
- **meta.og_description**: Нет og:description. — `https://zerno-coffee.usite.pro/index/0-2`
- **meta.og_description**: Нет og:description. — `https://zerno-coffee.usite.pro/index/0-3`
- **meta.og_description**: Нет og:description. — `https://zerno-coffee.usite.pro/index/voprosy_i_otvety/0-4`
- **meta.og_image**: Нет og:image. — `https://zerno-coffee.usite.pro/`
- **meta.og_image**: Нет og:image. — `https://zerno-coffee.usite.pro/index/0-2`
- **meta.og_image**: Нет og:image. — `https://zerno-coffee.usite.pro/index/0-3`
- **meta.og_image**: Нет og:image. — `https://zerno-coffee.usite.pro/index/voprosy_i_otvety/0-4`
- **meta.og_title**: Нет og:title — соцсети и AI-парсеры теряют заголовок. — `https://zerno-coffee.usite.pro/`
- **meta.og_title**: Нет og:title — соцсети и AI-парсеры теряют заголовок. — `https://zerno-coffee.usite.pro/index/0-2`
- **meta.og_title**: Нет og:title — соцсети и AI-парсеры теряют заголовок. — `https://zerno-coffee.usite.pro/index/0-3`
- **meta.og_title**: Нет og:title — соцсети и AI-парсеры теряют заголовок. — `https://zerno-coffee.usite.pro/index/voprosy_i_otvety/0-4`
- **meta.twitter_card**: Нет twitter:card (необязательно). — `https://zerno-coffee.usite.pro/`
- **meta.twitter_card**: Нет twitter:card (необязательно). — `https://zerno-coffee.usite.pro/index/0-2`
- **meta.twitter_card**: Нет twitter:card (необязательно). — `https://zerno-coffee.usite.pro/index/0-3`
- **meta.twitter_card**: Нет twitter:card (необязательно). — `https://zerno-coffee.usite.pro/index/voprosy_i_otvety/0-4`

## Проверенные страницы

| URL | HTTP | Текст | JSON-LD |
|---|---:|---:|---:|
| `https://zerno-coffee.usite.pro/` | 200 | 878 | 0 |
| `https://zerno-coffee.usite.pro/index/0-2` | 200 | 414 | 0 |
| `https://zerno-coffee.usite.pro/index/0-3` | 200 | 1076 | 0 |
| `https://zerno-coffee.usite.pro/index/voprosy_i_otvety/0-4` | 200 | 543 | 0 |

> Оценка отражает техническую и семантическую готовность сайта к AI-поиску. Она не гарантирует попадание в ответы ChatGPT, Perplexity или других AI-систем и не является обещанием ранжирования.
