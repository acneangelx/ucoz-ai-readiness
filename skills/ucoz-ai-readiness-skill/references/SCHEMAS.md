# SCHEMAS — валидный JSON-LD для uCoz

Рецепты структурированных данных для поддерживаемого набора Schema.org:

`Organization`, `LocalBusiness`, `WebSite`, `WebPage`, `FAQPage`, `Article`, `Product`, `BreadcrumbList`.

Главные правила:

1. **Только подтверждённые факты.** Название, адрес, телефон, часы, цены, рейтинги, отзывы, имена авторов, даты, SKU — берутся только из видимого текста сайта или явно от владельца. Нет данных — поле не добавляется.
2. **Валидный JSON.** Двойные кавычки, никаких комментариев, никаких висячих запятых, экранирование `\"` и `\\` внутри строк.
3. **Экранирование для HTML.** Внутри `<script type="application/ld+json">` нельзя допускать последовательность `</script>` в данных: символ `<` записывается как `\u003c` (JSON-escape; браузер и парсер прочитают его как обычный `<`). Кавычки и угловые скобки в названиях вроде `Кофейня «Зерно»` безопасны, но все `<`, `>`, `&` надёжнее писать как `\u003c`, `\u003e`, `\u0026`.
4. **Макросы uCoz.** В шаблонах uCoz есть макросы вида `$PAGE_TITLE$`, `$GLOBAL_...$`, `<?...?>`. Не подставляйте их в JSON-LD-строки, если не уверены, что итоговый вывод — валидный JSON: кавычки и переводы строк из макроса сломают блок. Используйте статические подтверждённые значения или отдельные `content_get`-страницы. После публикации обязательно проверьте живой HTML через `validate-jsonld <URL>`.
5. **Идемпотентность.** Блок вставляется в шаблон между маркерами:

```html
<!-- ucoz-ai-readiness:start -->
<script type="application/ld+json">
{ ... }
</script>
<!-- ucoz-ai-readiness:end -->
```

Перед вставкой проверьте, нет ли уже такого блока; если есть — замените целиком.

6. **2–3 типа на сайт — достаточно.** Обычно: `Organization` или `LocalBusiness` + `WebSite` на главной, плюс один-два релевантных типа на внутренних страницах (`FAQPage`, `Article`, `Product`, `BreadcrumbList`).

7. **`@graph` и `@context`.** Если в одном `<script>` несколько сущностей, используйте `@graph` с одним `@context: "https://schema.org"` в корне. Связывайте сущности через `@id`, например `https://example.com/#organization`.

## Обязательные и рекомендуемые поля

| Тип | Обязательные | Рекомендуемые |
|---|---|---|
| `Organization` | `name`, `url` | `logo`, `sameAs`, `description`, `contactPoint`, `address` |
| `LocalBusiness` | `name`, `address` | `telephone`, `url`, `openingHoursSpecification`, `priceRange`, `geo`, `image`, `sameAs` |
| `WebSite` | `url`, `name` | `potentialAction`, `publisher`, `inLanguage`, `description` |
| `WebPage` | `name`, `url` | `isPartOf`, `description`, `inLanguage`, `breadcrumb` |
| `FAQPage` | `mainEntity` (массив `Question` с `acceptedAnswer`) | — |
| `Article` | `headline`, `author`, `datePublished` | `image`, `publisher`, `dateModified`, `mainEntityOfPage`, `description` |
| `Product` | `name` + хотя бы одно из `offers`, `review`, `aggregateRating` | `image`, `description`, `brand`, `sku` |
| `BreadcrumbList` | `itemListElement` (массив `ListItem` с `position`) | — |

## Пример: Organization + WebSite (главная)

```json
{
  "@context": "https://schema.org",
  "@graph": [
    {
      "@type": "Organization",
      "@id": "https://example.com/#organization",
      "name": "Название компании",
      "url": "https://example.com/",
      "logo": "https://example.com/img/logo.png",
      "description": "Описание из раздела «О нас».",
      "sameAs": ["https://vk.com/company"]
    },
    {
      "@type": "WebSite",
      "@id": "https://example.com/#website",
      "url": "https://example.com/",
      "name": "Название компании",
      "inLanguage": "ru-RU",
      "publisher": {"@id": "https://example.com/#organization"}
    }
  ]
}
```

## Пример: LocalBusiness (если на сайте есть подтверждённый адрес)

```json
{
  "@context": "https://schema.org",
  "@type": "LocalBusiness",
  "name": "Кофейня «Зерно»",
  "url": "https://example.com/",
  "telephone": "+7-900-000-00-00",
  "address": {
    "@type": "PostalAddress",
    "streetAddress": "ул. Примерная, 1",
    "addressLocality": "Москва",
    "postalCode": "101000",
    "addressCountry": "RU"
  },
  "openingHoursSpecification": [
    {
      "@type": "OpeningHoursSpecification",
      "dayOfWeek": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
      "opens": "08:00",
      "closes": "21:00"
    }
  ]
}
```

Телефон, адрес, часы и цены должны дословно присутствовать на странице контактов/в меню.

## Пример: FAQPage (вопросы дословно со страницы)

```json
{
  "@context": "https://schema.org",
  "@type": "FAQPage",
  "mainEntity": [
    {
      "@type": "Question",
      "name": "Есть ли доставка?",
      "acceptedAnswer": {
        "@type": "Answer",
        "text": "Да, доставляем по городу в день заказа."
      }
    }
  ]
}
```

## Пример: Article (статья/новость)

```json
{
  "@context": "https://schema.org",
  "@type": "Article",
  "headline": "Заголовок статьи",
  "author": {"@type": "Person", "name": "Имя автора со страницы"},
  "datePublished": "2026-01-15",
  "dateModified": "2026-03-02",
  "image": "https://example.com/img/cover.jpg",
  "publisher": {"@type": "Organization", "name": "Название компании"},
  "mainEntityOfPage": "https://example.com/news/article.html"
}
```

## Пример: Product (только подтверждённые цена и рейтинг)

```json
{
  "@context": "https://schema.org",
  "@type": "Product",
  "name": "Название товара",
  "description": "Описание со страницы товара.",
  "image": "https://example.com/img/product.jpg",
  "brand": {"@type": "Brand", "name": "Бренд"},
  "sku": "SKU-123",
  "offers": {
    "@type": "Offer",
    "price": "250",
    "priceCurrency": "RUB",
    "availability": "https://schema.org/InStock"
  }
}
```

Если рейтинга или отзывов на странице нет — **не добавляйте** `aggregateRating`/`review`. Если цены нет — не добавляйте `offers`.

## Пример: BreadcrumbList

```json
{
  "@context": "https://schema.org",
  "@type": "BreadcrumbList",
  "itemListElement": [
    {"@type": "ListItem", "position": 1, "name": "Главная", "item": "https://example.com/"},
    {"@type": "ListItem", "position": 2, "name": "О нас", "item": "https://example.com/about.html"}
  ]
}
```

## Проверка перед публикацией и после

```bash
python scripts/ai_readiness_audit.py validate-jsonld path/to/file.html
python scripts/ai_readiness_audit.py validate-jsonld https://example.com/
```

Валидатор проверяет: корректность JSON, наличие `@context` (в корне или унаследованного из `@graph`), `@type`, обязательные и рекомендуемые поля, дубликаты сущностей, поддерживаемость типа.

## Типичные ошибки

- `</script>` внутри строкового значения — ломает HTML; экранируйте `<` как `\u003c` (вместе с ним безопасны и `\u003e`, `\u0026`).
- Висячая запятая или одинарные кавычки — невалидный JSON.
- Несколько `<script type="application/ld+json">` с одинаковой сущностью — дубликат.
- `@context` внутри элемента `@graph` вместо корня — валидатор считает это предупреждением.
- `aggregateRating` без реальных отзывов на странице — запрещено правилами честности.
- Подстановка макроса uCoz в JSON-строку без проверки — риск невалидного вывода.
