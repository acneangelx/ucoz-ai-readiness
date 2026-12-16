"""Офлайн-тесты CLI-аудитора uCoz AI Readiness (только unittest + stdlib)."""

from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from scripts import ai_readiness_audit as audit

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


class ParserTests(unittest.TestCase):
    def test_page_parser_extracts_metadata_and_semantics(self) -> None:
        source = '''<!doctype html><html lang="ru"><head>
        <title>Тестовая страница</title>
        <meta name="description" content="Описание страницы">
        <meta property="og:title" content="OG заголовок">
        <link rel="canonical" href="https://example.test/page">
        </head><body><h1>Заголовок</h1><p>Текст <b>на русском</b>.</p>
        <script>const hidden = "not visible";</script>
        <img src="a.png" alt="Картинка"><a href="/next">далее</a></body></html>'''
        parsed = audit.parse_page(source)
        self.assertEqual(parsed.lang, "ru")
        self.assertEqual(parsed.title.strip(), "Тестовая страница")
        self.assertEqual(parsed.meta["description"], "Описание страницы")
        self.assertEqual(parsed.meta["og:title"], "OG заголовок")
        self.assertEqual(parsed.canonical, "https://example.test/page")
        self.assertEqual(parsed.headings, [(1, "Заголовок")])
        self.assertEqual(parsed.images[0]["alt"], "Картинка")
        self.assertIn("/next", parsed.links)
        self.assertNotIn("not visible", parsed.visible_text)
        self.assertIn("Текст на русском", parsed.visible_text)

    def test_jsonld_extraction_handles_valid_and_invalid(self) -> None:
        html = '''<script type="application/ld+json">{"@context":"https://schema.org","@type":"WebSite","name":"Тест","url":"https://example.test"}</script>
        <script type="application/ld+json">{oops</script>'''
        blocks = audit.extract_jsonld(html)
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0]["data"]["@type"], "WebSite")
        self.assertIsNotNone(blocks[1]["error"])

    def test_cyrillic_roundtrip(self) -> None:
        value = "Проверка кириллицы — сайт готов к AI"
        encoded = value.encode("utf-8")
        self.assertEqual(audit.decode_text(encoded, "text/plain; charset=utf-8"), value)

    def test_duplicate_jsonld_detection(self) -> None:
        nodes = [
            {"@type": "Organization", "@id": "https://e.test/#org", "name": "A"},
            {"@type": "Organization", "@id": "https://e.test/#org", "name": "A"},
        ]
        self.assertEqual(len(audit.find_jsonld_duplicates(nodes)), 1)


class RobotsTests(unittest.TestCase):
    def test_ai_bot_blocks_and_allow_override(self) -> None:
        groups, _ = audit.parse_robots("""User-agent: GPTBot
Disallow: /

User-agent: *
Disallow: /private
Allow: /private/public
""")
        self.assertFalse(audit.robots_allows(groups, "GPTBot", "/"))
        self.assertFalse(audit.robots_allows(groups, "SomeBot", "/private/x"))
        self.assertTrue(audit.robots_allows(groups, "SomeBot", "/private/public/info"))
        self.assertTrue(audit.robots_allows(groups, "SomeBot", "/about"))

    def test_robots_sitemap_directive(self) -> None:
        groups, sitemaps = audit.parse_robots("User-agent: *\nAllow: /\nSitemap: https://e.test/sitemap.xml\n")
        self.assertEqual(sitemaps, ["https://e.test/sitemap.xml"])
        self.assertTrue(audit.robots_allows(groups, "GPTBot", "/"))

    def test_specific_group_overrides_wildcard_allow(self) -> None:
        # RFC 9309: группа конкретного бота приоритетнее группы «*», правила не смешиваются.
        groups, _ = audit.parse_robots(
            "User-agent: *\nAllow: /\n\nUser-agent: GPTBot\nDisallow: /\n"
        )
        self.assertFalse(audit.robots_allows(groups, "GPTBot", "/"))
        self.assertTrue(audit.robots_allows(groups, "ClaudeBot", "/"))

    def test_wildcard_applies_only_to_bots_without_own_group(self) -> None:
        # У GPTBot есть своя группа, поэтому запрет из «*» на него не действует.
        groups, _ = audit.parse_robots(
            "User-agent: *\nDisallow: /private\n\nUser-agent: GPTBot\nAllow: /\n"
        )
        self.assertTrue(audit.robots_allows(groups, "GPTBot", "/private/x"))
        self.assertFalse(audit.robots_allows(groups, "ClaudeBot", "/private/x"))


class LlmsTests(unittest.TestCase):
    def test_valid_llms(self) -> None:
        text = """# Тестовый сайт

> Краткое описание проекта.

## Страницы
- [Главная](https://example.test/)
- [О нас](https://example.test/about)
"""
        report = audit.check_llms_text(text)
        self.assertTrue(report["ok"])
        self.assertEqual(report["stats"]["sections"], 1)
        self.assertEqual(report["stats"]["links"], 2)
        self.assertTrue(all(c["level"] == "pass" for c in report["checks"] if c["id"] in {
            "llms.h1", "llms.summary", "llms.sections", "llms.links"
        }))

    def test_missing_h1_and_summary(self) -> None:
        report = audit.check_llms_text("Текст без структуры")
        levels = {check["id"]: check["level"] for check in report["checks"]}
        self.assertFalse(report["ok"])
        self.assertEqual(levels["llms.h1"], "critical")
        self.assertEqual(levels["llms.summary"], "critical")
        self.assertEqual(levels["llms.sections"], "warning")

    def test_html_is_not_llms_txt(self) -> None:
        report = audit.check_llms_text("<!doctype html><html><body>Hi</body></html>")
        self.assertFalse(report["ok"])
        self.assertIn("llms.not_html", {c["id"] for c in report["checks"]})

    def test_internal_links_checked_against_local_fixture(self) -> None:
        base = "http://fixture.local/"
        fetcher = audit.LocalDirFetcher(FIXTURES / "after")
        report = audit.check_llms_text(
            "# Fixture\n\n> Summary\n\n## Pages\n- [Home](http://fixture.local/)\n- [Missing](http://fixture.local/missing.html)",
            base_url=base,
            fetcher=fetcher,
            verify_links=True,
        )
        self.assertEqual(report["stats"]["broken"], 1)
        self.assertTrue(any(c["id"] == "llms.links_valid" and c["level"] == "warning" for c in report["checks"]))


class JsonLdTests(unittest.TestCase):
    def test_valid_faqpage(self) -> None:
        node = {
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {"@type": "Question", "name": "Q1?", "acceptedAnswer": {"@type": "Answer", "text": "A1"}},
                {"@type": "Question", "name": "Q2?", "acceptedAnswer": {"@type": "Answer", "text": "A2"}},
            ],
        }
        self.assertEqual(audit.validate_jsonld_node(node), [])

    def test_missing_required_fields(self) -> None:
        issues = audit.validate_jsonld_node({"@context": "https://schema.org", "@type": "Article"})
        messages = " ".join(issue["message"] for issue in issues)
        self.assertIn("headline", messages)
        self.assertIn("author", messages)
        self.assertIn("datePublished", messages)

    def test_product_needs_offer_review_or_rating(self) -> None:
        issues = audit.validate_jsonld_node({
            "@context": "https://schema.org", "@type": "Product", "name": "Товар"
        })
        self.assertTrue(any("offers, review или aggregateRating" in i["message"] for i in issues))

    def test_graph_inherits_context(self) -> None:
        data = {"@context": "https://schema.org", "@graph": [{"@type": "WebSite", "name": "Тест", "url": "https://e.test"}]}
        blocks = [{"data": data, "error": None}]
        analysis = audit.analyze_jsonld_blocks(blocks)
        self.assertEqual(analysis["nodes"], [(data["@graph"][0], "https://schema.org")])
        self.assertFalse(any(i["field"] == "@context" for i in analysis["issues"]))

    def test_validate_jsonld_source_without_blocks_is_not_ok(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            page = Path(temp) / "page.html"
            page.write_text(
                "<!doctype html><html lang=\"ru\"><head><title>Без разметки</title></head>"
                "<body><h1>Заголовок</h1><p>Текст без JSON-LD.</p></body></html>",
                encoding="utf-8",
            )
            result = audit.validate_jsonld_source(str(page))
        self.assertFalse(result["ok"])
        self.assertEqual(result["blocks"], 0)
        # Уровень проблемы может лежать в ключе «level» или «status» - проверяем оба.
        self.assertTrue(any(
            (issue.get("level") or issue.get("status")) == "critical"
            and "не найдено ни одного блока JSON-LD" in issue["message"]
            for issue in result["issues"]
        ))

    def test_html_stub_llms_txt_zeroes_agent_content(self) -> None:
        # Сайт отдаёт HTML-заглушку вместо Markdown по адресу /llms.txt.
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "index.html").write_text(
                "<!doctype html><html lang=\"ru\"><head><title>Заглушка</title></head>"
                "<body><h1>Заголовок</h1><p>Текст страницы.</p></body></html>",
                encoding="utf-8",
            )
            (root / "llms.txt").write_text(
                "<!doctype html><html><body><h1>Not markdown</h1></body></html>",
                encoding="utf-8",
            )
            report = audit.audit_site(str(root), max_pages=3)
        # Файл существует (200), но это не llms.txt: категория обнуляется.
        self.assertEqual(report["entities"]["llms_txt"]["http_status"], 200)
        self.assertEqual(report["categories"]["agent_content"]["score"], 0)
        critical_ids = {i["id"] for i in report["issues"] if i["status"] == "critical"}
        self.assertIn("llms.not_html", critical_ids)

    def test_fixture_after_has_valid_jsonld_and_supported_types(self) -> None:
        report = audit.audit_site(str(FIXTURES / "after"), max_pages=12)
        self.assertGreater(report["score"], 0)
        self.assertTrue(report["entities"]["jsonld_types"])
        critical_jsonld = [
            issue for issue in report["issues"]
            if issue["category"] == "structured_data" and issue["status"] == "critical"
        ]
        self.assertEqual(critical_jsonld, [])


class AuditTests(unittest.TestCase):
    def test_before_and_after_scores(self) -> None:
        before = audit.audit_site(str(FIXTURES / "before"), max_pages=12)
        after = audit.audit_site(str(FIXTURES / "after"), max_pages=12)
        self.assertEqual(before["score"], sum(c["score"] for c in before["categories"].values()))
        self.assertEqual(after["score"], sum(c["score"] for c in after["categories"].values()))
        self.assertLess(before["score"], after["score"])
        self.assertEqual(before["entities"]["llms_txt"]["http_status"], 404)
        self.assertEqual(after["entities"]["llms_txt"]["http_status"], 200)
        self.assertTrue(before["entities"]["robots"]["blocked_ai_bots"])
        self.assertEqual(after["entities"]["robots"]["blocked_ai_bots"], [])

    def test_report_contains_four_categories_and_issue_levels(self) -> None:
        report = audit.audit_site(str(FIXTURES / "after"), max_pages=12)
        self.assertEqual(set(report["categories"]), {"discovery", "structured_data", "metadata", "agent_content"})
        self.assertTrue(all(0 <= c["score"] <= c["max"] for c in report["categories"].values()))
        self.assertTrue(all(i["status"] in {"critical", "warning", "pass"} for i in report["issues"]))

    def test_missing_site_is_reported_not_crashed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            report = audit.audit_site(temp)
        self.assertEqual(report["score"], 0)
        self.assertGreater(report["summary"]["critical"], 0)


class DiffAndRenderTests(unittest.TestCase):
    def test_diff_finds_closed_and_new_problems_and_schema_types(self) -> None:
        before = audit.audit_site(str(FIXTURES / "before"), max_pages=12)
        after = audit.audit_site(str(FIXTURES / "after"), max_pages=12)
        result = audit.build_diff(before, after)
        self.assertGreater(result["delta"], 0)
        self.assertTrue(result["resolved"])
        self.assertIn("Organization", result["added_types"])
        self.assertFalse(result["llms_before"])
        self.assertTrue(result["llms_after"])

    def test_audit_html_is_standalone_and_escapes_untrusted_text(self) -> None:
        report = audit.audit_site(str(FIXTURES / "after"), max_pages=3)
        report["site_url"] = "https://example.test/<script>alert(1)</script>"
        output = audit.render_audit_html(report)
        self.assertIn("<!doctype html>", output.lower())
        self.assertIn("<meta charset=\"utf-8\">", output)
        self.assertIn("@media (prefers-color-scheme: dark)", output)
        self.assertIn("AI-поиску", output)
        self.assertNotIn("<script>alert(1)</script>", output)
        self.assertIn("&lt;script&gt;", output)

    def test_diff_html_and_markdown_include_before_after(self) -> None:
        before = audit.audit_site(str(FIXTURES / "before"), max_pages=12)
        after = audit.audit_site(str(FIXTURES / "after"), max_pages=12)
        diff = audit.build_diff(before, after)
        html = audit.render_diff_html(diff)
        markdown = audit.render_diff_md(diff)
        self.assertIn("Было → Стало", html)
        self.assertIn("Было → Стало", markdown)
        self.assertIn("Закрытые проблемы", html)
        self.assertIn("Schema.org", html)
        self.assertTrue(markdown.startswith("# Отчёт"))

    def test_file_writers_emit_utf8_json_and_html(self) -> None:
        report = audit.audit_site(str(FIXTURES / "after"), max_pages=2)
        with tempfile.TemporaryDirectory() as temp:
            json_path = Path(temp) / "report.json"
            html_path = Path(temp) / "report.html"
            audit.write_json_file(str(json_path), report)
            audit.write_text_file(str(html_path), audit.render_audit_html(report))
            loaded = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["score"], report["score"])
            self.assertIn("<!doctype html>", html_path.read_text(encoding="utf-8").lower())


class PlanTests(unittest.TestCase):
    def test_plan_drafts_are_valid_and_do_not_invent_facts(self) -> None:
        plan = audit.build_plan(str(FIXTURES / "before"), max_pages=12)
        drafts = plan["drafts"]

        # Черновик llms.txt проходит валидатор и ссылается только на реальные страницы.
        self.assertTrue(plan["llms_check"]["ok"])
        self.assertTrue(audit.check_llms_text(drafts["llms_txt"])["ok"])
        self.assertIn("http://fixture.local/", drafts["llms_txt"])
        self.assertIn("# Кофейня «Зерно»", drafts["llms_txt"])

        # Черновик JSON-LD валиден: Organization + WebSite, без критичных ошибок.
        self.assertEqual(
            [node["@type"] for node in drafts["jsonld"]["@graph"]],
            ["Organization", "WebSite"],
        )
        analysis = audit.analyze_jsonld_blocks([{"data": drafts["jsonld"], "error": None}])
        critical = [issue for issue in analysis["issues"] if issue["level"] == "critical"]
        self.assertEqual(critical, [])

        # Ничего не выдумано: нет телефонов, адресов, цен и рейтингов.
        serialized = json.dumps(drafts, ensure_ascii=False)
        for forbidden in (
            "telephone",
            "streetAddress",
            "PostalAddress",
            "priceRange",
            "aggregateRating",
            "+7",
        ):
            self.assertNotIn(forbidden, serialized)

        # Недостающие факты перечислены для владельца сайта, а не придуманы.
        fields = [item["field"] for item in plan["missing_facts"]]
        self.assertTrue(any("Адрес" in field for field in fields))
        self.assertTrue(any("Телефон" in field for field in fields))

    def test_plan_robots_draft_unblocks_ai_bots_and_keeps_admin_closed(self) -> None:
        plan = audit.build_plan(str(FIXTURES / "before"), max_pages=12)

        # В фикстуре «до» GPTBot и PerplexityBot закрыты, значит правка нужна.
        self.assertTrue(plan["drafts"]["robots"]["needs_change"])

        groups, sitemaps = audit.parse_robots(plan["drafts"]["robots"]["text"])
        # Поисковые AI-боты открываются на /, но явный opt-out обучения (GPTBot) по умолчанию сохраняется.
        for bot in audit.AI_SEARCH_BOTS:
            self.assertTrue(audit.robots_allows(groups, bot, "/"), bot)
        self.assertFalse(audit.robots_allows(groups, "GPTBot", "/"))

        # Служебные разделы остаются закрытыми для всех (включая удалённую группу PerplexityBot).
        for bot in ("SomeBot", "GPTBot", "PerplexityBot", "OAI-SearchBot"):
            self.assertFalse(audit.robots_allows(groups, bot, "/admin"), bot)
        self.assertEqual(sitemaps, ["http://fixture.local/sitemap.xml"])

        # При явном allow_training_bots=True открывается и GPTBot, но /admin всё равно закрыт.
        original = (FIXTURES / "before" / "robots.txt").read_text(encoding="utf-8")
        opened = audit.draft_robots_txt(original, "http://fixture.local/", allow_training_bots=True)
        opened_groups, _ = audit.parse_robots(opened["text"])
        self.assertTrue(audit.robots_allows(opened_groups, "GPTBot", "/"))
        self.assertFalse(audit.robots_allows(opened_groups, "GPTBot", "/admin"))

    def test_plan_for_ready_site_does_not_touch_robots(self) -> None:
        plan = audit.build_plan(str(FIXTURES / "after"), max_pages=12)
        self.assertFalse(plan["drafts"]["robots"]["needs_change"])

    def test_plan_validates_jsonld_draft(self) -> None:
        plan = audit.build_plan(str(FIXTURES / "before"), max_pages=12)
        self.assertTrue(plan["jsonld_check"]["ok"])
        self.assertEqual(plan["jsonld_check"]["nodes"], 2)


class ReviewRegressionTests(unittest.TestCase):
    def test_ucoz_broken_module_and_raw_macro_detected(self) -> None:
        source = (
            '<!doctype html><html lang="ru"><head><title>Контакты кофейни</title>'
            '<meta name="description" content="Контакты кофейни и форма обратной связи для гостей."></head>'
            '<body><h1>Контакты</h1>'
            '<p>Напишите нам через форму обратной связи ниже, чтобы уточнить детали заказа и время работы.</p>'
            'Модуль не активирован (module is not installed)</body></html>'
        )
        parsed = audit.parse_page(source)
        checks = audit.page_checks("https://example.test/index/0-3", parsed)
        by_id = {c["id"]: c for c in checks}
        self.assertIn("ucoz.broken_module", by_id)
        self.assertEqual(by_id["ucoz.broken_module"]["status"], "critical")

        macro_source = '<!doctype html><html lang="ru"><head><title>Тест макроса</title></head><body><h1>Тест</h1><p>Текст $MFORM_1$ конец</p></body></html>'
        macro_checks = audit.page_checks("https://example.test/m", audit.parse_page(macro_source))
        self.assertTrue(any(c["id"] == "ucoz.broken_module" and c["status"] == "critical" for c in macro_checks))

    def test_missing_form_warning_when_promised_without_form_tag(self) -> None:
        source = (
            '<!doctype html><html lang="ru"><head><title>Запись</title></head><body>'
            '<h1>Запись</h1><p>Оставьте заявку через форму обратной связи на этой странице.</p></body></html>'
        )
        checks = audit.page_checks("https://example.test/form", audit.parse_page(source))
        self.assertTrue(any(c["id"] == "content.missing_form" and c["status"] == "warning" for c in checks))

    def test_broken_link_penalizes_score_and_marks_unverified(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            site = Path(folder) / "site"
            shutil.copytree(FIXTURES / "before", site)
            first = audit.audit_site(str(site))
            (site / "about.html").rename(site / "moved.html")
            second = audit.audit_site(str(site))
        self.assertTrue(second["entities"]["broken_links"])
        self.assertTrue(any(i["id"] == "crawl.broken_links" and i["status"] == "critical" for i in second["issues"]))
        self.assertLessEqual(second["score"], first["score"])
        diff = audit.build_diff(first, second)
        self.assertTrue(diff["pages_changed"])
        self.assertTrue(any((i.get("page") or "").endswith("/about.html") for i in diff["unverified"]))
        self.assertIn("Не удалось проверить", audit.render_diff_md(diff))
        self.assertIn("Не удалось проверить", audit.render_diff_html(diff))

    def test_invalid_diff_input_raises_and_cli_exits_2(self) -> None:
        with self.assertRaises(ValueError):
            audit.build_diff({"oops": 1}, {"issues": [], "categories": {}})
        with tempfile.TemporaryDirectory() as folder:
            bad = Path(folder) / "bad.json"
            after = Path(folder) / "after.json"
            bad.write_text('{"oops": 1}', encoding="utf-8")
            after.write_text(json.dumps(audit.audit_site(str(FIXTURES / "after"))), encoding="utf-8")
            err = io.StringIO()
            with redirect_stderr(err):
                code = audit.main(["diff", str(bad), str(after), "--quiet"])
            self.assertEqual(code, 2)
            self.assertIn("Неверный формат отчёта", err.getvalue())

    def test_rel_me_goes_to_sameas_while_other_link_to_candidates_and_removed_phone_asks(self) -> None:
        page = (
            '<!doctype html><html lang="ru"><title>Кофейня</title><body>'
            '<h1>Кофейня</h1><p>г. Москва, ул. Садовая, 1. Работаем с 09:00 до 22:00.</p>'
            '<footer><a rel="me" href="https://t.me/zerno_official">Наш Telegram</a></footer>'
            '<p><a href="https://t.me/other_roaster">Канал поставщика</a></p>'
            '</body></html>'
        )
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "index.html").write_text(page, encoding="utf-8")
            plan = audit.build_plan(folder)
        facts = plan["facts"]
        self.assertEqual(facts["same_as"], ["https://t.me/zerno_official"])
        self.assertEqual([c["url"] for c in facts["same_as_candidates"]], ["https://t.me/other_roaster"])
        missing_fields = [m["field"] for m in plan["missing_facts"]]
        self.assertTrue(any("telephone" in f for f in missing_fields))
        self.assertFalse(any("address" in f for f in missing_fields))
        self.assertFalse(any("openingHoursSpecification" in f for f in missing_fields))

    def test_robots_timeout_does_not_suggest_change_and_fetcher_retries(self) -> None:
        loader = audit.LocalDirFetcher(FIXTURES / "after")
        get_local = loader.get

        def get(url):
            if url.endswith("/robots.txt"):
                return audit.FetchResult(url, 0, "", b"", "timeout")
            return get_local(url)

        with patch.object(loader, "get", side_effect=get):
            with patch.object(audit, "make_fetcher", return_value=(loader, loader.base)):
                plan = audit.build_plan(str(FIXTURES / "after"))
        self.assertFalse(plan["drafts"]["robots"]["needs_change"])
        self.assertTrue(plan["drafts"]["robots"]["incomplete"])
        self.assertTrue(any(i["id"] == "robots.fetch_error" for i in plan["report"]["issues"]))

        # HttpFetcher ретраит сбой и не кэширует status == 0.
        fetcher = audit.HttpFetcher(retries=1, retry_backoff=0.0)
        with patch.object(audit, "urlopen", side_effect=URLError("temp timeout")) as mocked:
            res = fetcher.get("https://example.test/llms.txt")
        self.assertEqual(res.status, 0)
        self.assertEqual(mocked.call_count, 2)
        self.assertNotIn("https://example.test/llms.txt", fetcher.cache)


if __name__ == "__main__":
    unittest.main()
