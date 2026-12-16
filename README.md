# uCoz AI Readiness — аудитор и Agent Skill

Набор инструментов для подготовки сайта на uCoz к AI-поиску и AI-агентам (ChatGPT, Claude, Perplexity, Google AI и др.).

## Живое демо

Демо-сайт кофейни «Зерно» на uCoz: оценка AI Readiness выросла **26 → 95 (+69)**, закрыто 24 замечания, критичных проблем не осталось. Детали: [`demo/diff.md`](demo/diff.md) и [`demo/report.html`](demo/report.html).

- Презентация на GitHub Pages: <https://acneangelx.github.io/ucoz-ai-readiness/>
- Живой сайт: <https://zerno-coffee.usite.pro/>
- `/llms.txt`: <https://zerno-coffee.usite.pro/llms.txt>

## Как это работает

Основной сценарий: пользователь даёт ссылку и просит «исправь всё».

```
URL → plan (аудит + черновики llms.txt / JSON-LD / robots.txt только из подтверждённых фактов + список того, чего не хватает) → правки через uCoz MCP с бэкапом и проверкой карантина → Audit (after) → отчёт Before → After с diff
```

`plan` ничего не записывает на сайт и не выдумывает данные. Если на страницах нет адреса, телефона, часов работы, цен или `og:image`, эти поля не попадают в черновики и остаются в списке «чего не хватает», который получает владелец сайта.

Полный цикл с ручным контролем каждого шага:

```
URL → Audit (before) → /llms.txt + 2–3 валидных Schema.org (JSON-LD) + правка метаданных/структуры через uCoz MCP → Audit (after) → отчёт Before → After с diff
```

Всё работает на чистом Python 3 (только стандартная библиотека, без `pip install`, без API-ключей).

> **Важно:** оценка отражает **техническую и семантическую готовность** сайта. Она **не гарантирует** попадание, цитирование или ранжирование в ChatGPT, Perplexity и других AI-системах.

## Быстрый старт

Требуется Python 3.9+ (проверено на 3.14).

```bash
# 1. Оффлайн-тесты (без сети, на фикстурах)
python -m unittest discover -s tests

# 2. Сценарий «одна ссылка»: аудит + черновики llms.txt, JSON-LD и robots.txt (сайт не меняется)
python scripts/ai_readiness_audit.py plan https://example.com --max-pages 12 \
  --out reports/plan.json --md reports/plan.md --html reports/plan.html \
  --llms reports/llms.txt --jsonld reports/jsonld.json

# 3. Аудит сайта или локальной папки с фикстурой
python scripts/ai_readiness_audit.py audit https://example.com --max-pages 12 \
  --out reports/before.json --md reports/before.md --html reports/before.html

# 4. Валидация llms.txt до загрузки (файл или URL)
python scripts/ai_readiness_audit.py validate-llms path/to/llms.txt

# 5. Валидация JSON-LD (файл .json, HTML-файл или живой URL)
python scripts/ai_readiness_audit.py validate-jsonld https://example.com/

# 6. Повторный аудит после правок
python scripts/ai_readiness_audit.py audit https://example.com --max-pages 12 \
  --out reports/after.json --md reports/after.md --html reports/after.html

# 7. Сравнение «Было → Стало» и самодостаточная HTML-презентация
python scripts/ai_readiness_audit.py diff reports/before.json reports/after.json \
  --md reports/diff.md --html reports/report.html
```

Демо без сети:

```bash
python scripts/ai_readiness_audit.py audit tests/fixtures/before --out reports/before.json --html reports/before.html
python scripts/ai_readiness_audit.py audit tests/fixtures/after  --out reports/after.json  --html reports/after.html
python scripts/ai_readiness_audit.py diff reports/before.json reports/after.json --md reports/diff.md --html reports/report.html
```

`report.html` — один файл со встроенными стилями: открывается двойным кликом, без сервера и логинов. Его можно выложить на GitHub Pages или uCoz.

На Windows с классической консолью при выводе кириллицы может помочь переменная `PYTHONIOENCODING=utf-8` (скрипт также сам переключает stdout на UTF-8).

## Что проверяет аудитор

AI Readiness Score (0–100) складывается из 4 категорий:

| Категория | Макс. | Что проверяется |
|---|---:|---|
| Обнаружение и индексация | 25 | `/robots.txt` (доступность, разделение поисковых AI-ботов и opt-out обучения для `GPTBot`/`Google-Extended`, признак карантина/полного `Disallow: /`), `/sitemap.xml` (валидность XML, число URL, ссылка из robots), битые внутренние ссылки (`crawl.broken_links`), `noindex` на главной |
| Структурированные данные | 30 | JSON-LD: корректность JSON, `@context`, `@type`, обязательные и рекомендуемые поля для поддерживаемых типов, абсолютные URL, дубликаты сущностей |
| Метаданные и семантика | 25 | `<title>`, `meta description`, `og:title`, `og:description`, `og:image`, `twitter:card`, `canonical`, `lang`, ровно один `<h1>`, иерархия заголовков, `alt` у изображений, объём видимого текста без JS, заглушки uCoz (`ucoz.broken_module`) и отсутствующий `<form>` (`content.missing_form`) |
| Контент для AI-агентов | 20 | `/llms.txt`: HTTP 200, UTF-8, не HTML, `# H1`, `> summary`, секции `##`, ссылки и их доступность (внутренние ссылки проверяются на 404), покрытие ссылками |

Поддерживаемые типы Schema.org: `Organization`, `LocalBusiness`, `WebSite`, `WebPage`, `FAQPage`, `Article`, `Product`, `BreadcrumbList`.

Каждая проверка получает статус `critical`, `warning` или `pass`; в JSON-отчёте есть список проблем с привязкой к странице, а в HTML/Markdown — читаемая сводка.

## Agent Skill

`skills/ucoz-ai-readiness-skill/` — навык для агентов, работающих с uCoz через MCP:

- `SKILL.md` — frontmatter в конвенции каталога навыков uCoz (`description` на английском «Use for…», `tasks`, `not_for`, `mcp_tools`), назначение, границы, подключение к `https://www.ucoz.com/mcp`, сценарий «одна ссылка» (`plan` → правки → `audit after` → `diff`), таблица реальных MCP-инструментов (`list_sites`, `select_site`, `site_info`, `templates_read/write`, `content_read/write`, `files_read/write`, `modules_read/write`, `skills_tool`) и соответствие операций инструментам (`content_read`/`content_write` — материалы модулей, `page_list`/`page_update` — через `templates_read`/`templates_write`, `patch_template`/`update_template` → `templates_write`, `quarantine_status`/`quarantine_unlock` → `modules_read`/`modules_write`), рабочий процесс и критерии приёмки;
- `references/PLAYBOOK.md` — пошаговый алгоритм с правилами безопасности: бэкап шаблонов до правки, идемпотентные маркеры `<!-- ucoz-ai-readiness:start --> ... <!-- ucoz-ai-readiness:end -->`, обязательная проверка карантина, запрет галлюцинаций, проверка живого URL после правок, откат;
- `references/SCHEMAS.md` — рецепты валидного JSON-LD для uCoz: экранирование `</script>`, работа с макросами uCoz, примеры для каждого поддерживаемого типа;
- `references/LLMS_TXT.md` — спецификация [llmstxt.org](https://llmstxt.org/), шаблон, пример, частые ошибки.

Корневой `.mcp.json` подключает MCP-сервер uCoz: `https://www.ucoz.com/mcp`.

## Структура проекта

```
.mcp.json                                  # MCP-сервер uCoz (https://www.ucoz.com/mcp)
README.md
demo/                                      # живой прогон: before/after (JSON, MD, HTML), diff и report.html, скриншоты
docs/                                      # презентация для GitHub Pages: index.html, report.html, screenshots/
scripts/
  ai_readiness_audit.py                    # CLI: audit / plan / validate-llms / validate-jsonld / diff
tests/
  test_audit.py                            # оффлайн unittest-тесты (36 тестов)
  test_readiness_review.py                 # проверки по итогам код-ревью (9 тестов)
  fixtures/
    before/                                # «плохой» сайт: нет llms.txt/sitemap, AI-боты закрыты, без JSON-LD и метаданных
    after/                                 # «хороший» сайт: llms.txt, robots, sitemap, JSON-LD, метаданные, один h1, alt
skills/
  ucoz-ai-readiness-skill/
    SKILL.md
    references/
      PLAYBOOK.md
      SCHEMAS.md
      LLMS_TXT.md
```

## Команды CLI

```
python scripts/ai_readiness_audit.py audit <url|папка> [--max-pages 12] [--out file.json] [--md file.md] [--html file.html] [--timeout 15]
python scripts/ai_readiness_audit.py plan <url|папка> [--max-pages 12] [--out plan.json] [--md plan.md] [--html plan.html] [--llms llms.txt] [--jsonld jsonld.json]
python scripts/ai_readiness_audit.py validate-llms <path|url> [--json]
python scripts/ai_readiness_audit.py validate-jsonld <path|url> [--json]
python scripts/ai_readiness_audit.py diff <before.json> <after.json> [--md diff.md] [--html report.html] [--quiet]
```

Коды возврата: `0` — успех/валидно, `1` — найдены критические проблемы (для валидаторов), `2` — ошибка чтения/формата входных файлов (в `diff` принимается JSON от `audit` или `plan`) или не пройден `--fail-under`.

## Тесты

```bash
python -m unittest discover -s tests
python -m unittest discover -s tests -v
```

Тесты (45 тестов) полностью оффлайн: используют локальные фикстуры в `tests/fixtures/` через встроенный `LocalDirFetcher`, сеть не требуется. Покрыты: парсинг HTML и метаданных, кириллица, JSON-LD (валидный, с ошибками, дубликаты, `@graph`), robots.txt (запреты AI-ботов, `Allow`/`Disallow`, longest-match, разделение AI-поиска и opt-out обучения, сохранение `/admin`), llms.txt (валидный, без H1/summary, HTML вместо Markdown, проверка битых внутренних ссылок), заглушки uCoz (`ucoz.broken_module`, `content.missing_form`), битые внутренние ссылки и разделение `resolved`/`unverified` в `diff`, сетевые ретраи и таймауты (запрет перезаписи при сбое сети), скоринг before/after, экранирование недоверенного текста в HTML-отчёте, режим `plan` (валидные черновики llms.txt/JSON-LD, проверка `sameAs` без чужих ссылок, учёт уже найденных контактов) и совместимость экспорта с Python 3.9+.

## Ограничения (честно)

- **Нет обещаний ранжирования.** Наличие `llms.txt`, JSON-LD и метаданных — это техническая и семантическая готовность. Конкретные AI-системы могут игнорировать `llms.txt` или не цитировать сайт; аудитор этого не гарантирует и не проверяет выдачу ChatGPT/Perplexity.
- **Нет рендеринга JavaScript.** Аудитор читает исходный HTML. Текст, который появляется только после выполнения JS, считается недоступным — это намеренная проверка «читаемости без JS», а не полноценный браузер.
- **Не SEO-комбайн.** Нет проверки обратных ссылок, позиций, скорости загрузки, Core Web Vitals, поведенческих факторов.
- **Ограниченный набор Schema.org.** Валидируются только 8 типов (7 из брифа + `WebPage` как базовая страница). Валидность здесь — внутренняя проверка обязательных/рекомендуемых полей, а не официальная валидация Google Rich Results.
- **robots.txt — не контроль доступа.** Это добровольная директива для краулеров; запрет или разрешение в нём не гарантирует поведение конкретного бота.
- **Внешние ссылки из llms.txt не проверяются** (только внутренние, на том же хосте).
- **Никаких выдуманных фактов.** Аудитор только читает и проверяет; данные для JSON-LD и `llms.txt` должны браться из подтверждённого контента сайта. Skill прямо запрещает придумывать адреса, телефоны, цены, рейтинги и отзывы.
- **Имена MCP-инструментов** в `SKILL.md` сверены с реальным сервером `https://www.ucoz.com/mcp`: материалы модулей — `content_read`/`content_write`, правка страниц (`page_update`) — через `templates_write`, файлы — `files_read`/`files_write`, карантин — `modules_read`/`modules_write`. Перед вызовом агент всё равно обязан сверяться с текущей схемой MCP-сервера. `skills_tool(action="register_usage")` для этого локального навыка возвращает `NOT_FOUND`, пока его нет в официальном каталоге uCoz, — это не ошибка.
