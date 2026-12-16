"""Дополнительные проверки uCoz AI Readiness по итогам ревью (версия с исправлениями).

Запуск из корня: python -m unittest discover -s tests -v
Сеть и доступ к MCP не нужны. Временные файлы удаляются автоматически.
"""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import ai_readiness_audit as audit


ROOT = Path(__file__).resolve().parents[1]
BEFORE = ROOT / "tests" / "fixtures" / "before"
AFTER = ROOT / "tests" / "fixtures" / "after"
SUPPLIER = "https://t.me/other_roaster"
CONTACTS = {
    "address": {"@type": "PostalAddress", "streetAddress": "Садовая, 1",
                "addressLocality": "Пример"},
    "telephone": "+10000000000",
    "priceRange": "150–250 ₽",
    "openingHoursSpecification": [
        {"@type": "OpeningHoursSpecification", "opens": "09:00", "closes": "22:00"}
    ],
}


def coffee_plan():
    data = {"@context": "https://schema.org", "@type": "LocalBusiness",
            "name": "Кофейня А", "url": "http://fixture.local/", **CONTACTS}
    page = (
        '<!doctype html><html lang="ru"><title>Кофейня А</title><body>'
        '<h1>Кофейня А</h1><p>г. Пример, Садовая, 1. Работаем с 09:00 до 22:00.</p>'
        '<p>Телефон <a href="tel:+10000000000">+1 000 000 0000</a>. Кофе 150–250 ₽.</p>'
        f'<a href="{SUPPLIER}">Канал поставщика зерна</a>'
        '<script type="application/ld+json">' + json.dumps(data) + '</script></body></html>'
    )
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "index.html").write_text(page, encoding="utf-8")
        return audit.build_plan(folder)


class ReadinessReview(unittest.TestCase):
    def test_demo_diff(self):
        # Защищаем уже работающий сценарий.
        def read(name):
            path = ROOT / "demo" / (name + ".json")
            return json.loads(path.read_text(encoding="utf-8"))

        result = audit.build_diff(read("before"), read("after"))
        self.assertEqual(result["delta"], 69)
        self.assertEqual([len(result[k]) for k in ("resolved", "remaining", "new")],
                         [24, 6, 1])

    def test_lost_page_not_resolved(self):
        with tempfile.TemporaryDirectory() as folder:
            site = Path(folder) / "site"
            shutil.copytree(BEFORE, site)
            first = audit.audit_site(str(site))
            (site / "about.html").rename(site / "moved.html")
            second = audit.audit_site(str(site))

        diff = audit.build_diff(first, second)
        closed = [item["id"] for item in diff["resolved"]
                  if (item.get("page") or "").endswith("/about.html")]
        self.assertFalse(closed, f"Страница недоступна, но закрыты проверки: {closed}")

    def test_plan_input(self):
        plan = audit.build_plan(str(BEFORE))
        after = audit.audit_site(str(AFTER))
        standard = audit.build_diff(plan["report"], after)
        shortcut = audit.build_diff(plan, after)

        def counts(diff):
            return tuple(len(diff[k]) for k in ("resolved", "remaining", "new"))

        self.assertEqual(counts(shortcut), counts(standard))

    def test_supplier_is_not_the_business(self):
        graph = coffee_plan()["drafts"]["jsonld"]["@graph"]
        for node in graph:
            self.assertNotIn(SUPPLIER, node.get("sameAs", []))

    def test_known_fields_not_reported_missing(self):
        missing = [row["field"] for row in coffee_plan()["missing_facts"]]
        conflicts = [field for field in missing if any(k in field for k in CONTACTS)]
        self.assertFalse(conflicts, f"Эти значения уже есть на странице: {conflicts}")

    def test_keep_training_opt_out(self):
        initial = ("User-agent: GPTBot\nDisallow: /\n\n"
                   "User-agent: OAI-SearchBot\nAllow: /\n")
        draft = audit.draft_robots_txt(initial, "https://example.org/")
        rules, _ = audit.parse_robots(draft["text"] if draft["needs_change"] else initial)
        self.assertTrue(audit.robots_allows(rules, "OAI-SearchBot", "/"))
        self.assertFalse(audit.robots_allows(rules, "GPTBot", "/"))

    def test_keep_service_path_restrictions(self):
        draft = audit.build_plan(str(BEFORE))["drafts"]["robots"]
        original = (BEFORE / "robots.txt").read_text(encoding="utf-8")
        rules, _ = audit.parse_robots(draft["text"] if draft["needs_change"] else original)
        affected = [bot for bot in ("SomeBot", "GPTBot", "PerplexityBot")
                    if audit.robots_allows(rules, bot, "/admin")]
        self.assertFalse(affected, f"Черновик разрешил обход /admin: {affected}")

    def test_timeout_does_not_suggest_upload(self):
        # Локальная подмена ответа, без HTTP-запросов.
        loader = audit.LocalDirFetcher(AFTER)
        get_local = loader.get

        def get(url):
            if url.endswith("/llms.txt"):
                return audit.FetchResult(url, 0, "", b"", "timeout")
            return get_local(url)

        with patch.object(loader, "get", side_effect=get):
            with patch.object(audit, "make_fetcher", return_value=(loader, loader.base)):
                plan = audit.build_plan(str(AFTER))

        uploads = [row["id"] for row in plan["actions"]
                   if row.get("title") == "Загрузить llms.txt" or (
                       row["id"].startswith("llms.") and "files_write" in row.get("where", "")
                   )]
        self.assertFalse(uploads, f"После тайм-аута предлагается запись: {uploads}")

    def test_export_utf8(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "report.json"
            payload = {"name": "Кофейня"}
            audit.write_json_file(str(path), payload)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), payload)


if __name__ == "__main__":
    unittest.main()
