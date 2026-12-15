#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
uCoz AI Readiness Auditor
=========================

Детерминированный CLI-аудитор технической и семантической готовности сайта
к AI-поиску и AI-агентам (ChatGPT, Claude, Perplexity, Google AI и т.п.).

Что делает:
  audit            — обходит сайт (или локальную папку с фикстурой), проверяет
                     /llms.txt, /robots.txt, /sitemap.xml, JSON-LD, метаданные,
                     заголовки, alt, объём текста без JS и считает AI Readiness
                     Score (0–100) по 4 категориям.
  validate-llms    — валидирует llms.txt (файл или URL) перед загрузкой.
  validate-jsonld  — валидирует JSON-LD (файл .json, HTML-файл или живой URL).
  plan             — режим «дал ссылку, покажи что делать»: аудит + черновики
                     llms.txt и JSON-LD из подтверждённого текста страниц +
                     список фактов, которых не хватает. Ничего не записывает
                     на сайт и не выдумывает данные.
  diff             — сравнивает два JSON-отчёта «Было -> Стало» и генерирует
                     Markdown и самодостаточную HTML-презентацию.

Зависимости: только стандартная библиотека Python 3 (без pip install).
Работает офлайн на локальных папках — удобно для тестов и демо.

Важно: оценка отражает ТЕХНИЧЕСКУЮ и СЕМАНТИЧЕСКУЮ готовность сайта.
Она не гарантирует попадание в ответы ChatGPT, Perplexity и других
AI-систем и не является обещанием ранжирования.
"""

from __future__ import annotations

import argparse
import html as htmllib
import json
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urldefrag, urljoin, urlparse
from urllib.request import Request, urlopen

TOOL_NAME = "uCoz AI Readiness Auditor"
TOOL_VERSION = "1.0"
USER_AGENT = "uCozAIAudit/1.0 (+https://www.ucoz.com/mcp)"
DEFAULT_TIMEOUT = 15.0
DEFAULT_MAX_PAGES = 12

# Боты, для которых проверяется явный запрет в robots.txt.
CORE_AI_BOTS: Tuple[str, ...] = (
    "GPTBot",
    "OAI-SearchBot",
    "ClaudeBot",
    "PerplexityBot",
    "Google-Extended",
)
ALL_AI_BOTS: Tuple[str, ...] = CORE_AI_BOTS + (
    "ChatGPT-User",
    "Claude-Web",
    "CCBot",
    "Applebot-Extended",
    "Bytespider",
)

ASSET_EXTENSIONS = {
    "jpg", "jpeg", "png", "gif", "svg", "webp", "ico", "bmp", "avif",
    "css", "js", "mjs", "json", "xml", "txt", "pdf", "zip", "rar", "gz",
    "mp3", "mp4", "webm", "avi", "mov", "woff", "woff2", "ttf", "otf",
    "eot", "map", "rss", "atom", "csv", "xls", "xlsx", "doc", "docx",
    "pptx", "webmanifest",
}

JSONLD_RE = re.compile(
    r"<script\b[^>]*type\s*=\s*['\"]?application/ld\+json['\"]?[^>]*>(.*?)</script\s*>",
    re.IGNORECASE | re.DOTALL,
)
MD_LINK_RE = re.compile(r"(?<!!)\[([^\]]*)\]\(([^)\s]+)\)")

# ---------------------------------------------------------------------------
# Schema.org: поддерживаемый набор типов
# ---------------------------------------------------------------------------

SCHEMA_RULES: Dict[str, Dict[str, Any]] = {
    "Organization": {
        "required": ["name", "url"],
        "recommended": ["logo", "sameAs", "description", "contactPoint", "address"],
        "url_fields": ["url", "logo"],
        "human": "организация (компания, бренд)",
    },
    "LocalBusiness": {
        "required": ["name", "address"],
        "recommended": [
            "telephone", "url", "openingHoursSpecification",
            "priceRange", "geo", "image", "sameAs",
        ],
        "url_fields": ["url", "image"],
        "human": "локальный бизнес с адресом",
    },
    "WebSite": {
        "required": ["url", "name"],
        "recommended": ["potentialAction", "publisher", "inLanguage", "description"],
        "url_fields": ["url"],
        "human": "сайт и его поиск по сайту",
    },
    "WebPage": {
        "required": ["name", "url"],
        "recommended": ["isPartOf", "description", "inLanguage", "breadcrumb"],
        "url_fields": ["url"],
        "human": "веб-страница",
    },
    "FAQPage": {
        "required": ["mainEntity"],
        "recommended": [],
        "url_fields": [],
        "human": "страница вопросов и ответов",
    },
    "Article": {
        "required": ["headline", "author", "datePublished"],
        "recommended": ["image", "publisher", "dateModified", "mainEntityOfPage", "description"],
        "url_fields": ["image", "mainEntityOfPage", "url"],
        "human": "статья или новость",
    },
    "Product": {
        "required": ["name"],
        "recommended": ["image", "description", "brand", "sku", "offers", "aggregateRating", "review"],
        "url_fields": ["image", "url"],
        "human": "товар",
    },
    "BreadcrumbList": {
        "required": ["itemListElement"],
        "recommended": [],
        "url_fields": [],
        "human": "хлебные крошки",
    },
}

SCHEMA_RULES_LOWER = {k.lower(): k for k in SCHEMA_RULES}

SCHEMA_ALIASES: Dict[str, str] = {
    "blogposting": "Article",
    "newsarticle": "Article",
    "techarticle": "Article",
    "scholarlyarticle": "Article",
    "report": "Article",
    "aboutpage": "WebPage",
    "contactpage": "WebPage",
    "collectionpage": "WebPage",
    "itempage": "WebPage",
    "profilepage": "WebPage",
    "searchresultspage": "WebPage",
    "medicalwebpage": "WebPage",
    "faqpage": "FAQPage",
    "qapage": "FAQPage",
    "website": "WebSite",
    "organization": "Organization",
    "corporation": "Organization",
    "ngo": "Organization",
    "educationalorganization": "Organization",
    "localbusiness": "LocalBusiness",
    "restaurant": "LocalBusiness",
    "cafeorcoffeeshop": "LocalBusiness",
    "barorpub": "LocalBusiness",
    "bakery": "LocalBusiness",
    "store": "LocalBusiness",
    "grocerystore": "LocalBusiness",
    "conveniencestore": "LocalBusiness",
    "clothingstore": "LocalBusiness",
    "electronicsstore": "LocalBusiness",
    "hardwarestore": "LocalBusiness",
    "bookstore": "LocalBusiness",
    "florist": "LocalBusiness",
    "pharmacy": "LocalBusiness",
    "dentist": "LocalBusiness",
    "medicalclinic": "LocalBusiness",
    "physician": "LocalBusiness",
    "veterinarycare": "LocalBusiness",
    "hairsalon": "LocalBusiness",
    "beautysalon": "LocalBusiness",
    "dayspa": "LocalBusiness",
    "autodealer": "LocalBusiness",
    "autorepair": "LocalBusiness",
    "autopartstore": "LocalBusiness",
    "hotel": "LocalBusiness",
    "lodgingbusiness": "LocalBusiness",
    "professionalService".lower(): "LocalBusiness",
    "plumber": "LocalBusiness",
    "electrician": "LocalBusiness",
    "hvacbusiness": "LocalBusiness",
    "movietheater": "LocalBusiness",
    "exerciseGym".lower(): "LocalBusiness",
    "product": "Product",
    "individualproduct": "Product",
    "productmodel": "Product",
    "breadcrumblist": "BreadcrumbList",
}

CORE_SCHEMA_TYPES = ("Organization", "LocalBusiness", "WebSite", "FAQPage", "Article", "Product", "BreadcrumbList")

# ---------------------------------------------------------------------------
# Утилиты
# ---------------------------------------------------------------------------


def now_utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_space(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def non_empty(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) > 0
    return True


def strip_fragment(url: str) -> str:
    clean, _ = urldefrag(url)
    return clean


def same_host(a: str, b: str) -> bool:
    return urlparse(a).netloc.lower() == urlparse(b).netloc.lower()


def esc(value: Any) -> str:
    return htmllib.escape("" if value is None else str(value), quote=True)


def score_class(score: int, maximum: int = 100) -> str:
    pct = (score / maximum * 100) if maximum else 0
    if pct >= 80:
        return "good"
    if pct >= 50:
        return "warn"
    return "bad"


def decode_text(data: bytes, content_type: str = "") -> str:
    """Декодирует ответ/файл, уважая charset из HTTP-заголовка или <meta charset>."""
    charset = "utf-8"
    match = re.search(r"charset\s*=\s*[\"']?([\w\-]+)", content_type or "", re.IGNORECASE)
    if match:
        charset = match.group(1)
    else:
        head = data[:8192].decode("latin-1", "ignore")
        meta = re.search(r"<meta[^>]+charset\s*=\s*[\"']?([\w\-]+)", head, re.IGNORECASE)
        if meta:
            charset = meta.group(1)
    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def write_text_file(path: str, text: str) -> None:
    target = Path(path)
    if str(target.parent) not in ("", "."):
        target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")


def write_json_file(path: str, payload: Dict[str, Any]) -> None:
    write_text_file(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def content_type_for_path(path: Path) -> str:
    suffix = path.suffix.lower()
    mapping = {
        ".html": "text/html; charset=utf-8",
        ".htm": "text/html; charset=utf-8",
        ".txt": "text/plain; charset=utf-8",
        ".md": "text/markdown; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".xml": "application/xml; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
    }
    return mapping.get(suffix, "application/octet-stream")


# ---------------------------------------------------------------------------
# Загрузка: HTTP и локальная папка (офлайн-фикстуры)
# ---------------------------------------------------------------------------


class FetchResult:
    __slots__ = ("url", "status", "content_type", "content", "error", "final_url")

    def __init__(
        self,
        url: str,
        status: int,
        content_type: str = "",
        content: bytes = b"",
        error: str = "",
        final_url: str = "",
    ):
        self.url = url
        # URL после редиректов (http -> https, www и т.п.); без редиректа совпадает с url.
        self.final_url = final_url or url
        self.status = status
        self.content_type = content_type or ""
        self.content = content or b""
        self.error = error

    def text(self) -> str:
        return decode_text(self.content, self.content_type)

    def ok(self) -> bool:
        return self.status == 200


class HttpFetcher:
    """Последовательный HTTP-загрузчик с кэшем. Без внешних зависимостей."""

    def __init__(self, timeout: float = DEFAULT_TIMEOUT, max_bytes: int = 4 * 1024 * 1024):
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.cache: Dict[str, FetchResult] = {}

    def get(self, url: str) -> FetchResult:
        if url in self.cache:
            return self.cache[url]
        request = Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/plain;q=0.8,*/*;q=0.7",
                "Accept-Language": "ru,en;q=0.8",
            },
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                body = response.read(self.max_bytes)
                final_url = response.geturl() or url
                result = FetchResult(
                    url,
                    getattr(response, "status", 200) or 200,
                    response.headers.get("Content-Type", ""),
                    body,
                    final_url=final_url,
                )
        except HTTPError as exc:
            body = b""
            try:
                body = exc.read(self.max_bytes)
            except Exception:  # noqa: BLE001 - тело ошибки не критично
                body = b""
            headers = exc.headers.get("Content-Type", "") if exc.headers else ""
            result = FetchResult(url, int(exc.code or 0), headers, body, str(exc.reason or exc))
        except (URLError, OSError, ValueError) as exc:
            result = FetchResult(url, 0, "", b"", str(exc))
        self.cache[url] = result
        return result


class LocalDirFetcher:
    """Читает «сайт» из локальной папки. Нужен для офлайн-тестов и демо."""

    def __init__(self, root: Path, base: str = "http://fixture.local/"):
        self.root = Path(root).resolve()
        self.base = base
        self.cache: Dict[str, FetchResult] = {}

    def _resolve(self, url: str) -> Optional[Path]:
        path = unquote(urlparse(url).path or "/")
        relative = path.lstrip("/")
        if relative == "":
            relative = "index.html"
        target = (self.root / relative).resolve()
        try:
            target.relative_to(self.root)
        except ValueError:
            return None
        if target.is_dir():
            target = target / "index.html"
        return target

    def get(self, url: str) -> FetchResult:
        if url in self.cache:
            return self.cache[url]
        target = self._resolve(url)
        if target is None or not target.is_file():
            result = FetchResult(url, 404, "text/plain; charset=utf-8", b"", "not found")
        else:
            try:
                data = target.read_bytes()
            except OSError as exc:
                result = FetchResult(url, 500, "text/plain; charset=utf-8", b"", str(exc))
            else:
                result = FetchResult(url, 200, content_type_for_path(target), data)
        self.cache[url] = result
        return result


def make_fetcher(target: str, timeout: float = DEFAULT_TIMEOUT) -> Tuple[Any, str]:
    """Возвращает (fetcher, стартовый URL) для URL или локальной папки."""
    if target.startswith(("http://", "https://")):
        start = target
        parsed = urlparse(start)
        if parsed.path in ("", "/"):
            start = f"{parsed.scheme}://{parsed.netloc}/"
        return HttpFetcher(timeout=timeout), start
    path = Path(target)
    if path.is_dir():
        fetcher = LocalDirFetcher(path)
        return fetcher, fetcher.base
    raise SystemExit(f"Не найдено ни URL, ни локальной папки: {target}")


# ---------------------------------------------------------------------------
# Разбор HTML
# ---------------------------------------------------------------------------

SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "iframe", "canvas", "object"}
HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
# Теги, текст которых собирается как отдельный абзац для черновиков llms.txt.
PARA_TAGS = {"p", "li", "blockquote", "dd", "figcaption"}
# Абзацы короче этого порога (подписи, «Подробнее», копирайты) в черновики не берём.
MIN_PARAGRAPH_CHARS = 40
# Блочные теги, которые по правилам HTML неявно закрывают открытый <p>.
PARAGRAPH_CLOSERS = HEADING_TAGS | {
    "address", "article", "aside", "blockquote", "details", "div", "dl",
    "fieldset", "figcaption", "figure", "footer", "form", "header", "hr",
    "li", "main", "menu", "nav", "ol", "p", "pre", "section", "table", "ul",
}


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.meta: Dict[str, str] = {}
        self.canonical = ""
        self.lang = ""
        self.headings: List[Tuple[int, str]] = []
        self.images: List[Dict[str, Optional[str]]] = []
        self.links: List[str] = []
        # Текст абзацев из HTML без JS — материал для черновиков llms.txt.
        self.paragraphs: List[str] = []
        self.robots = ""
        self._skip_depth = 0
        self._skip_stack: List[str] = []
        self._in_title = False
        self._heading_buf: Optional[List[str]] = None
        self._heading_level = 0
        self._para_buf: Optional[List[str]] = None
        self._text_parts: List[str] = []

    # -- внутреннее ------------------------------------------------------
    def _attrs(self, attrs: Sequence[Tuple[str, Optional[str]]]) -> Dict[str, str]:
        return {str(k).lower(): (v if v is not None else "") for k, v in attrs}

    def _flush_heading(self) -> None:
        if self._heading_buf is not None:
            text = normalize_space(" ".join(self._heading_buf))
            self.headings.append((self._heading_level, text))
            self._heading_buf = None

    def _flush_paragraph(self) -> None:
        if self._para_buf is not None:
            text = normalize_space(" ".join(self._para_buf))
            if len(text) >= MIN_PARAGRAPH_CHARS and text not in self.paragraphs:
                self.paragraphs.append(text)
            self._para_buf = None

    # -- HTMLParser ------------------------------------------------------
    def handle_starttag(self, tag: str, attrs: Sequence[Tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        a = self._attrs(attrs)
        if tag in SKIP_TAGS:
            self._skip_depth += 1
            self._skip_stack.append(tag)
            return
        if tag in PARA_TAGS:
            self._flush_paragraph()
            self._para_buf = []
        elif tag in PARAGRAPH_CLOSERS and self._para_buf is not None:
            self._flush_paragraph()
        if tag == "html":
            self.lang = a.get("lang", "") or self.lang
        elif tag == "title":
            self._in_title = True
        elif tag == "meta":
            key = (a.get("name") or a.get("property") or "").strip().lower()
            content = a.get("content", "")
            if key:
                self.meta[key] = content
            if key == "robots":
                self.robots = content.lower()
        elif tag == "link":
            rel = (a.get("rel") or "").lower()
            if "canonical" in rel.split() and not self.canonical:
                self.canonical = a.get("href", "")
        elif tag in HEADING_TAGS:
            self._flush_heading()
            self._heading_level = int(tag[1])
            self._heading_buf = []
        elif tag == "img":
            self.images.append({"src": a.get("src", ""), "alt": a.get("alt")})
        elif tag == "a":
            href = a.get("href", "")
            if href:
                self.links.append(href)
        elif tag == "br":
            self._text_parts.append(" ")
            if self._para_buf is not None:
                self._para_buf.append(" ")

    def handle_startendtag(self, tag: str, attrs: Sequence[Tuple[str, Optional[str]]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in SKIP_TAGS:
            if self._skip_stack and self._skip_stack[-1] == tag:
                self._skip_stack.pop()
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if tag in PARA_TAGS:
            self._flush_paragraph()
        if tag == "title":
            self._in_title = False
        elif tag in HEADING_TAGS:
            self._flush_heading()

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
            return
        if self._skip_depth > 0:
            return
        if self._heading_buf is not None:
            self._heading_buf.append(data)
        if self._para_buf is not None:
            self._para_buf.append(data)
        self._text_parts.append(data)

    def close(self) -> None:
        super().close()
        self._flush_heading()
        self._flush_paragraph()

    # -- результаты ------------------------------------------------------
    @property
    def visible_text(self) -> str:
        return normalize_space(" ".join(self._text_parts))

    def text_length(self) -> int:
        return len(self.visible_text)


def parse_page(html_text: str) -> PageParser:
    parser = PageParser()
    try:
        parser.feed(html_text or "")
        parser.close()
    except Exception:  # noqa: BLE001 - битый HTML не должен ронять аудит
        try:
            parser.close()
        except Exception:  # noqa: BLE001
            pass
    return parser


def extract_jsonld(html_text: str) -> List[Dict[str, Any]]:
    blocks: List[Dict[str, Any]] = []
    for match in JSONLD_RE.finditer(html_text or ""):
        raw = match.group(1).strip()
        block: Dict[str, Any] = {"raw": raw, "data": None, "error": None}
        try:
            block["data"] = json.loads(raw)
        except Exception as exc:  # noqa: BLE001
            block["error"] = f"{type(exc).__name__}: {exc}"
        blocks.append(block)
    return blocks


# ---------------------------------------------------------------------------
# robots.txt
# ---------------------------------------------------------------------------


def parse_robots(text: str) -> Tuple[List[Dict[str, Any]], List[str]]:
    groups: List[Dict[str, Any]] = []
    sitemaps: List[str] = []
    current: Optional[Dict[str, Any]] = None
    for raw_line in (text or "").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key == "user-agent":
            if current is None or current["rules"]:
                current = {"agents": [], "rules": []}
                groups.append(current)
            current["agents"].append(value.lower())
        elif key in ("allow", "disallow"):
            if current is None:
                current = {"agents": ["*"], "rules": []}
                groups.append(current)
            current["rules"].append((key, value))
        elif key == "sitemap" and value:
            sitemaps.append(value)
    return groups, sitemaps


def _rule_matches(path_rule: str, request_path: str) -> bool:
    if path_rule == "":
        return False
    if path_rule == "/":
        return True
    return request_path.startswith(path_rule)


def robots_allows(groups: List[Dict[str, Any]], bot: str, request_path: str = "/") -> bool:
    """Проверяет, разрешён ли путь для бота (RFC 9309: специфичные группы приоритетнее «*»).

    Правила берутся только из групп с точным совпадением user-agent; группы «*»
    учитываются только если специфичных групп для этого бота нет.
    Внутри выбранных правил действуют longest-match и Allow > Disallow.
    """
    bot = bot.lower()
    specific: List[Tuple[str, str]] = []
    wildcard: List[Tuple[str, str]] = []
    for group in groups:
        agents = [a for a in group["agents"] if a]
        if bot in agents:
            specific.extend(group["rules"])
        elif "*" in agents:
            wildcard.extend(group["rules"])
    applicable = specific if specific else wildcard
    if not applicable:
        return True
    best_len = -1
    best_allow = True
    for directive, value in applicable:
        if not _rule_matches(value, request_path):
            continue
        length = len(value)
        if length > best_len or (length == best_len and directive == "allow"):
            best_len = length
            best_allow = directive == "allow"
    if best_len < 0:
        return True
    return best_allow


def robots_report(groups: List[Dict[str, Any]], request_path: str = "/") -> Dict[str, Any]:
    blocked = []
    for bot in CORE_AI_BOTS:
        if not robots_allows(groups, bot, request_path):
            blocked.append(bot)
    wildcard_allowed = robots_allows(groups, "*", request_path)
    return {
        "blocked_ai_bots": blocked,
        "wildcard_allows_root": wildcard_allowed,
        "ai_bots_allowed": len(CORE_AI_BOTS) - len(blocked),
        "ai_bots_total": len(CORE_AI_BOTS),
    }


# ---------------------------------------------------------------------------
# llms.txt
# ---------------------------------------------------------------------------


def check_llms_text(
    text: str,
    base_url: str = "",
    fetcher: Any = None,
    verify_links: bool = False,
) -> Dict[str, Any]:
    """Валидирует llms.txt по спецификации llmstxt.org. Возвращает отчёт."""
    checks: List[Dict[str, str]] = []

    def add(cid: str, level: str, message: str) -> None:
        checks.append({"id": cid, "level": level, "message": message})

    cleaned = (text or "").lstrip("﻿")
    lines = cleaned.splitlines()
    non_empty_lines = [line.strip() for line in lines if line.strip()]

    if not cleaned.strip():
        add("llms.empty", "critical", "llms.txt пустой.")
        return {"ok": False, "checks": checks, "links": [], "stats": {"links": 0, "broken": 0, "sections": 0, "chars": 0}}

    head = cleaned[:400].lower()
    if "<!doctype" in head or "<html" in head:
        add("llms.not_html", "critical", "Файл похож на HTML-страницу, а не на Markdown llms.txt.")
    else:
        add("llms.not_html", "pass", "Файл не является HTML-страницей.")

    first = non_empty_lines[0] if non_empty_lines else ""
    if re.match(r"^#\s+\S", first) and len(first) > 2:
        add("llms.h1", "pass", f"Найден H1: «{normalize_space(first[1:])}».")
    else:
        add("llms.h1", "critical", "Первая строка должна быть H1 проекта: «# Название сайта».")

    window = non_empty_lines[1:16]
    summary = next((line for line in window if line.startswith(">") and len(line) > 1), "")
    if summary:
        add("llms.summary", "pass", "Найдено краткое описание (blockquote «> …»).")
    else:
        add("llms.summary", "critical", "После H1 нужен блок «> краткое описание сайта» (summary из спецификации).")

    sections = [line for line in lines if re.match(r"^##\s+\S", line.strip())]
    if sections:
        add("llms.sections", "pass", f"Найдено секций «##»: {len(sections)}.")
    else:
        add("llms.sections", "warning", "Нет ни одной секции «##» — агент не увидит структуру ресурсов.")

    links = MD_LINK_RE.findall(cleaned)
    link_report: List[Dict[str, Any]] = []
    broken = 0
    checked = 0
    if not links:
        add("llms.links", "warning", "В llms.txt нет ни одной ссылки формата «[название](url)».")
    else:
        add("llms.links", "pass", f"Найдено ссылок: {len(links)}.")
        if verify_links and fetcher is not None:
            seen: set = set()
            for _title, raw_url in links:
                resolved = urljoin(base_url, raw_url) if base_url else raw_url
                # Фрагмент отбрасываем всегда, а дубли ищем по очищенному URL:
                # ссылки на одну страницу с разными якорями проверяются один раз.
                target = strip_fragment(resolved)
                if target in seen:
                    continue
                seen.add(target)
                if not target.startswith(("http://", "https://")):
                    link_report.append({"url": target, "status": None, "ok": None, "note": "пропущено"})
                    continue
                if not same_host(target, base_url):
                    link_report.append({"url": target, "status": None, "ok": None, "note": "внешняя ссылка — не проверялась"})
                    continue
                response = fetcher.get(target)
                checked += 1
                ok = response.ok()
                if not ok:
                    broken += 1
                link_report.append({"url": target, "status": response.status, "ok": ok, "note": ""})
            if checked:
                if broken:
                    add(
                        "llms.links_valid",
                        "warning",
                        f"Недоступных внутренних ссылок: {broken} из {checked}.",
                    )
                else:
                    add("llms.links_valid", "pass", f"Все внутренние ссылки доступны ({checked}).")
            else:
                add("llms.links_valid", "pass", "Внутренних ссылок для проверки нет (внешние не проверяются).")

    # Ссылки на абсолютные URL — рекомендация, а не ошибка.
    relative_links = [u for _t, u in links if not u.startswith(("http://", "https://", "/", "#", "mailto:"))]
    if relative_links:
        add("llms.links_absolute", "warning", "Лучше указывать абсолютные URL в llms.txt: агент может читать файл не с корня сайта.")

    has_critical = any(c["level"] == "critical" for c in checks)
    return {
        "ok": not has_critical,
        "checks": checks,
        "links": link_report,
        "stats": {
            "links": len(links),
            "broken": broken,
            "sections": len(sections),
            "chars": len(cleaned),
        },
    }


# ---------------------------------------------------------------------------
# JSON-LD
# ---------------------------------------------------------------------------


def node_types(node: Any) -> List[str]:
    if not isinstance(node, dict):
        return []
    raw = node.get("@type")
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, (list, tuple)):
        return [str(item) for item in raw if str(item).strip()]
    return []


def canonical_type(type_name: str) -> Optional[str]:
    key = str(type_name).strip().lower()
    if key in SCHEMA_RULES_LOWER:
        return SCHEMA_RULES_LOWER[key]
    return SCHEMA_ALIASES.get(key)


def iter_jsonld_nodes(data: Any) -> Iterable[Any]:
    if isinstance(data, list):
        for item in data:
            yield from iter_jsonld_nodes(item)
    elif isinstance(data, dict):
        graph = data.get("@graph")
        if isinstance(graph, list):
            for item in graph:
                yield from iter_jsonld_nodes(item)
        else:
            yield data


def validate_jsonld_node(node: Any, inherited_context: Any = None) -> List[Dict[str, str]]:
    issues: List[Dict[str, str]] = []
    if not isinstance(node, dict):
        return [{"level": "critical", "field": "", "message": "Узел JSON-LD должен быть объектом."}]

    types = node_types(node)
    if not types:
        issues.append({"level": "critical", "field": "@type", "message": "Отсутствует обязательное поле @type."})

    context = node.get("@context", inherited_context)
    if context is None:
        issues.append({"level": "critical", "field": "@context", "message": "Отсутствует @context (ожидается https://schema.org)."})
    elif "schema.org" not in str(context).lower():
        issues.append({"level": "warning", "field": "@context", "message": "@context не указывает на schema.org."})

    for type_name in types:
        canonical = canonical_type(type_name)
        if canonical is None:
            issues.append({
                "level": "warning",
                "field": "@type",
                "message": f"Тип «{type_name}» вне поддерживаемого набора (Organization, LocalBusiness, WebSite, WebPage, FAQPage, Article, Product, BreadcrumbList).",
            })
            continue
        rule = SCHEMA_RULES[canonical]
        for field in rule["required"]:
            if not non_empty(node.get(field)):
                issues.append({
                    "level": "critical",
                    "field": field,
                    "message": f"{type_name}: отсутствует обязательное поле «{field}».",
                })
        for field in rule["recommended"]:
            if not non_empty(node.get(field)):
                issues.append({
                    "level": "warning",
                    "field": field,
                    "message": f"{type_name}: рекомендуется добавить «{field}».",
                })
        for field in rule.get("url_fields", []):
            value = node.get(field)
            if isinstance(value, str) and value and not value.startswith(("http://", "https://")):
                issues.append({
                    "level": "warning",
                    "field": field,
                    "message": f"{type_name}: поле «{field}» должно быть абсолютным URL.",
                })

        if canonical == "LocalBusiness" and non_empty(node.get("address")):
            address = node.get("address")
            if isinstance(address, dict):
                if not any(non_empty(address.get(k)) for k in ("streetAddress", "addressLocality", "postalCode")):
                    issues.append({
                        "level": "critical",
                        "field": "address",
                        "message": "LocalBusiness: в PostalAddress нужен streetAddress или addressLocality.",
                    })
            elif isinstance(address, str):
                issues.append({
                    "level": "warning",
                    "field": "address",
                    "message": "LocalBusiness: address лучше оформлять объектом PostalAddress.",
                })

        if canonical == "FAQPage" and non_empty(node.get("mainEntity")):
            questions = node["mainEntity"]
            if not isinstance(questions, list):
                questions = [questions]
            if not questions:
                issues.append({"level": "critical", "field": "mainEntity", "message": "FAQPage: mainEntity пустой."})
            for index, question in enumerate(questions, 1):
                if not isinstance(question, dict):
                    issues.append({
                        "level": "critical",
                        "field": "mainEntity",
                        "message": f"FAQPage: вопрос #{index} должен быть объектом Question.",
                    })
                    continue
                if not non_empty(question.get("name")):
                    issues.append({
                        "level": "critical",
                        "field": "name",
                        "message": f"FAQPage: у вопроса #{index} нет текста (name).",
                    })
                answer = question.get("acceptedAnswer")
                answer_text = answer.get("text") if isinstance(answer, dict) else None
                if not non_empty(answer_text):
                    issues.append({
                        "level": "critical",
                        "field": "acceptedAnswer",
                        "message": f"FAQPage: у вопроса #{index} нет acceptedAnswer.text.",
                    })
            if len(questions) < 2:
                issues.append({
                    "level": "warning",
                    "field": "mainEntity",
                    "message": "FAQPage: для пользы агенту нужно минимум 2 вопроса.",
                })

        if canonical == "BreadcrumbList" and non_empty(node.get("itemListElement")):
            items = node["itemListElement"]
            if not isinstance(items, list):
                items = [items]
            positions: List[int] = []
            for index, item in enumerate(items, 1):
                if not isinstance(item, dict):
                    issues.append({
                        "level": "critical",
                        "field": "itemListElement",
                        "message": f"BreadcrumbList: элемент #{index} должен быть объектом ListItem.",
                    })
                    continue
                position = item.get("position")
                if not isinstance(position, int):
                    issues.append({
                        "level": "warning",
                        "field": "position",
                        "message": f"BreadcrumbList: у элемента #{index} нет числового position.",
                    })
                else:
                    positions.append(position)
                if not non_empty(item.get("name")):
                    issues.append({
                        "level": "critical",
                        "field": "name",
                        "message": f"BreadcrumbList: у элемента #{index} нет name.",
                    })
            if positions and positions != list(range(1, len(positions) + 1)):
                issues.append({
                    "level": "warning",
                    "field": "position",
                    "message": "BreadcrumbList: position должен идти подряд 1..N.",
                })

        if canonical == "Article":
            author = node.get("author")
            if isinstance(author, dict) and not non_empty(author.get("name")):
                issues.append({
                    "level": "warning",
                    "field": "author",
                    "message": "Article: у объекта author нет name.",
                })
            published = node.get("datePublished")
            if isinstance(published, str) and published and not re.match(r"^\d{4}-\d{2}-\d{2}", published):
                issues.append({
                    "level": "warning",
                    "field": "datePublished",
                    "message": "Article: datePublished должен быть в формате ISO 8601 (YYYY-MM-DD).",
                })

        if canonical == "Product":
            has_offer = non_empty(node.get("offers")) or non_empty(node.get("review")) or non_empty(node.get("aggregateRating"))
            if not has_offer:
                issues.append({
                    "level": "critical",
                    "field": "offers",
                    "message": "Product: нужен offers, review или aggregateRating.",
                })
            offers = node.get("offers")
            if isinstance(offers, dict):
                if not non_empty(offers.get("price")):
                    issues.append({
                        "level": "warning",
                        "field": "price",
                        "message": "Product/Offer: нет price — агент не сможет показать цену.",
                    })
                if not non_empty(offers.get("priceCurrency")):
                    issues.append({
                        "level": "warning",
                        "field": "priceCurrency",
                        "message": "Product/Offer: нет priceCurrency.",
                    })

    return issues


def analyze_jsonld_blocks(blocks: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Разбирает блоки JSON-LD страницы. Возвращает узлы, проблемы и статистику."""
    nodes: List[Tuple[Any, Any]] = []
    issues: List[Dict[str, str]] = []
    for index, block in enumerate(blocks, 1):
        if block.get("error"):
            issues.append({
                "level": "critical",
                "field": f"block{index}",
                "message": f"Блок JSON-LD #{index} не парсится как JSON: {block['error']}",
            })
            continue
        data = block.get("data")
        container_context = data.get("@context") if isinstance(data, dict) else None
        for node in iter_jsonld_nodes(data):
            inherited = container_context
            nodes.append((node, inherited))
    for node, inherited in nodes:
        for issue in validate_jsonld_node(node, inherited):
            issues.append(issue)
    return {
        "blocks": len(blocks),
        "parse_errors": sum(1 for b in blocks if b.get("error")),
        "nodes": nodes,
        "issues": issues,
    }


def find_jsonld_duplicates(nodes: Sequence[Any]) -> List[str]:
    seen: Dict[Tuple[Any, ...], int] = {}
    duplicates: List[str] = []
    for node in nodes:
        if not isinstance(node, dict):
            continue
        types = tuple(sorted(t.lower() for t in node_types(node))) or ("?",)
        identity = node.get("@id") or node.get("url") or node.get("name") or ""
        if not identity:
            continue
        key = (types, str(identity).strip().lower())
        seen[key] = seen.get(key, 0) + 1
        if seen[key] == 2:
            duplicates.append(f"{'/'.join(types)}: «{identity}»")
    return duplicates


# ---------------------------------------------------------------------------
# Проверки страницы (метаданные и семантика)
# ---------------------------------------------------------------------------


def mk(
    cid: str,
    category: str,
    weight: int,
    status: str,
    message: str,
    page: Optional[str] = None,
    ratio: Optional[float] = None,
    details: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return {
        "id": cid,
        "category": category,
        "weight": weight,
        "status": status,
        "message": message,
        "page": page,
        "ratio": None if ratio is None else round(max(0.0, min(1.0, ratio)), 3),
        "details": details or {},
    }


def page_checks(url: str, parser: PageParser) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []
    title = normalize_space(parser.title)

    if not title:
        checks.append(mk("meta.title", "metadata", 12, "critical",
                         "Нет <title> — AI-системе нечем назвать страницу.", url))
    elif len(title) < 10 or len(title) > 70:
        checks.append(mk("meta.title", "metadata", 12, "warning",
                         f"Длина <title> — {len(title)} символов (рекомендуется 10–70).", url))
    else:
        checks.append(mk("meta.title", "metadata", 12, "pass",
                         f"<title> в порядке: «{title}».", url))

    description = normalize_space(parser.meta.get("description", ""))
    if not description:
        checks.append(mk("meta.description", "metadata", 12, "critical",
                         "Нет <meta name=\"description\"> — агент не получит краткое описание страницы.", url))
    elif len(description) < 50 or len(description) > 170:
        checks.append(mk("meta.description", "metadata", 12, "warning",
                         f"Длина description — {len(description)} символов (рекомендуется 50–170).", url))
    else:
        checks.append(mk("meta.description", "metadata", 12, "pass",
                         "Description в порядке.", url))

    og_title = normalize_space(parser.meta.get("og:title", ""))
    checks.append(mk(
        "meta.og_title", "metadata", 4,
        "pass" if og_title else "warning",
        "og:title задан." if og_title else "Нет og:title — соцсети и AI-парсеры теряют заголовок.",
        url,
    ))
    og_description = normalize_space(parser.meta.get("og:description", ""))
    checks.append(mk(
        "meta.og_description", "metadata", 5,
        "pass" if og_description else "warning",
        "og:description задан." if og_description else "Нет og:description.",
        url,
    ))
    og_image = normalize_space(parser.meta.get("og:image", ""))
    if og_image and not og_image.startswith(("http://", "https://", "/")):
        checks.append(mk("meta.og_image", "metadata", 6, "warning",
                         "og:image должен быть абсолютным URL.", url))
    else:
        checks.append(mk(
            "meta.og_image", "metadata", 6,
            "pass" if og_image else "warning",
            "og:image задан." if og_image else "Нет og:image.",
            url,
        ))

    twitter_card = normalize_space(parser.meta.get("twitter:card", ""))
    checks.append(mk(
        "meta.twitter_card", "metadata", 2,
        "pass" if twitter_card else "warning",
        "twitter:card задан." if twitter_card else "Нет twitter:card (необязательно).",
        url,
    ))

    canonical = normalize_space(parser.canonical)
    if not canonical:
        checks.append(mk("meta.canonical", "metadata", 8, "warning",
                         "Нет <link rel=\"canonical\"> — возможны дубли URL для краулеров.", url))
    elif not canonical.startswith(("http://", "https://")):
        checks.append(mk("meta.canonical", "metadata", 8, "warning",
                         "Canonical указан относительным URL — лучше абсолютный.", url))
    else:
        checks.append(mk("meta.canonical", "metadata", 8, "pass", "Canonical задан.", url))

    lang = normalize_space(parser.lang)
    checks.append(mk(
        "meta.lang", "metadata", 3,
        "pass" if lang else "warning",
        f"Язык страницы: {lang}." if lang else "Не указан атрибут lang у <html>.",
        url,
    ))

    h1_count = sum(1 for level, _text in parser.headings if level == 1)
    if h1_count == 0:
        checks.append(mk("headings.h1", "metadata", 10, "critical",
                         "На странице нет <h1>.", url))
    elif h1_count > 1:
        checks.append(mk("headings.h1", "metadata", 10, "warning",
                         f"На странице {h1_count} <h1> — нужен ровно один.", url, ratio=0.5))
    else:
        checks.append(mk("headings.h1", "metadata", 10, "pass", "Ровно один <h1>.", url))

    violations: List[str] = []
    previous = 0
    for level, text in parser.headings:
        if previous == 0 and level > 1:
            violations.append(f"страница начинается с h{level}")
        elif previous and level > previous + 1:
            violations.append(f"переход h{previous} → h{level}")
        previous = level
    if violations:
        checks.append(mk("headings.hierarchy", "metadata", 6, "warning",
                         "Нарушена иерархия заголовков: " + "; ".join(violations[:3]) + ".", url))
    elif parser.headings:
        checks.append(mk("headings.hierarchy", "metadata", 6, "pass",
                         "Иерархия заголовков последовательная.", url))

    if parser.images:
        total = len(parser.images)
        with_alt = sum(1 for image in parser.images if image.get("alt") is not None)
        ratio = with_alt / total
        if ratio >= 1:
            checks.append(mk("images.alt", "metadata", 8, "pass",
                             f"У всех изображений есть alt ({total}).", url, ratio=1.0))
        else:
            level = "critical" if ratio < 0.5 else "warning"
            checks.append(mk("images.alt", "metadata", 8, level,
                             f"alt есть у {with_alt} из {total} изображений.", url, ratio=ratio))

    text_length = parser.text_length()
    if text_length < 200:
        checks.append(mk("content.visible_text", "metadata", 8, "critical",
                         f"Видимого текста в HTML всего {text_length} символов — контент недоступен без рендеринга JS.",
                         url, ratio=min(text_length / 1200, 1.0)))
    else:
        ratio = min(text_length / 1200, 1.0)
        level = "pass" if ratio >= 0.7 else "warning"
        checks.append(mk("content.visible_text", "metadata", 8, level,
                         f"Видимого текста без JS: {text_length} символов.", url, ratio=ratio))

    return checks


# ---------------------------------------------------------------------------
# Обход сайта
# ---------------------------------------------------------------------------


class PageData:
    __slots__ = ("url", "result", "parser", "text")

    def __init__(self, url: str, result: FetchResult, parser: Optional[PageParser], text: str):
        self.url = url
        self.result = result
        self.parser = parser
        self.text = text


def is_html_result(result: FetchResult, url: str) -> bool:
    content_type = (result.content_type or "").lower()
    if "html" in content_type:
        return True
    if content_type and "text/plain" in content_type:
        return False
    suffix = Path(urlparse(url).path).suffix.lower().lstrip(".")
    return suffix in ("", "html", "htm", "php", "asp", "aspx", "shtml")


def is_crawlable(link: str, start_url: str) -> bool:
    parsed = urlparse(link)
    if parsed.scheme not in ("http", "https"):
        return False
    if parsed.netloc.lower() != urlparse(start_url).netloc.lower():
        return False
    if parsed.query:
        return False
    suffix = Path(parsed.path).suffix.lower().lstrip(".")
    if suffix and suffix in ASSET_EXTENSIONS:
        return False
    return True


def crawl(fetcher: Any, start_url: str, max_pages: int) -> List[PageData]:
    pages: List[PageData] = []
    seen: set = set()
    queue: List[str] = [start_url]
    while queue and len(pages) < max_pages:
        url = strip_fragment(queue.pop(0))
        if url in seen:
            continue
        seen.add(url)
        result = fetcher.get(url)
        if result.status != 200:
            if url == start_url:
                pages.append(PageData(url, result, None, ""))
            continue
        if not is_html_result(result, url):
            continue
        text = result.text()
        parser = parse_page(text)
        pages.append(PageData(url, result, parser, text))
        for href in parser.links:
            link = strip_fragment(urljoin(url, href))
            if link in seen or link in queue:
                continue
            if is_crawlable(link, start_url):
                queue.append(link)
    return pages


# ---------------------------------------------------------------------------
# Аудит
# ---------------------------------------------------------------------------


def score_checks(checks: Sequence[Dict[str, Any]], maximum: int) -> int:
    total = sum(int(c["weight"]) for c in checks)
    if total <= 0:
        return 0
    earned = 0.0
    for check in checks:
        ratio = check.get("ratio")
        if ratio is not None:
            earned += float(check["weight"]) * float(ratio)
        elif check["status"] == "pass":
            earned += float(check["weight"])
    return int(round(earned / total * maximum))


def _sitemap_info(result: FetchResult) -> Dict[str, Any]:
    info: Dict[str, Any] = {"status": result.status, "urls": 0, "valid": False, "error": ""}
    if result.status != 200:
        return info
    try:
        root = ET.fromstring(result.content.decode("utf-8", errors="replace"))
    except ET.ParseError as exc:
        info["error"] = f"XML не парсится: {exc}"
        return info
    tag = root.tag.split("}")[-1].lower()
    if tag not in ("urlset", "sitemapindex"):
        info["error"] = f"Неожиданный корневой элемент <{tag}>."
        return info
    info["valid"] = True
    locations = root.findall(".//{*}loc")
    if not locations:
        locations = [node for node in root.iter() if node.tag.split("}")[-1] == "loc"]
    info["urls"] = len(locations)
    return info


def audit_site(
    target: str,
    max_pages: int = DEFAULT_MAX_PAGES,
    timeout: float = DEFAULT_TIMEOUT,
    fetcher: Any = None,
    start_url: Optional[str] = None,
) -> Dict[str, Any]:
    if fetcher is None or start_url is None:
        fetcher, start_url = make_fetcher(target, timeout)

    # Если главная редиректит (http -> https, без www -> www), дальше работаем с финальным URL,
    # иначе обход отбросит внутренние ссылки как «чужой хост».
    start_result = fetcher.get(start_url)
    final_start = getattr(start_result, "final_url", "") or start_url
    if start_result.status == 200 and final_start != start_url:
        start_url = final_start

    pages = crawl(fetcher, start_url, max_pages)
    home = pages[0] if pages else None
    site_reachable = bool(home and home.result.ok() and home.parser is not None)

    all_checks: List[Dict[str, Any]] = []
    entities: Dict[str, Any] = {"jsonld_types": [], "llms_txt": None, "robots": None, "sitemap": None}
    page_summaries: List[Dict[str, Any]] = []

    # --- Обнаружение и индексация -------------------------------------
    discovery: List[Dict[str, Any]] = []
    if not site_reachable:
        reason = home.result.error if home else "нет ответа"
        discovery.append(mk("site.reachable", "discovery", 20, "critical",
                            f"Главная страница недоступна (HTTP {home.result.status if home else 0}: {reason})."))

    robots_url = urljoin(start_url, "/robots.txt")
    robots_result = fetcher.get(robots_url)
    robots_text = robots_result.text() if robots_result.ok() else ""
    groups, declared_sitemaps = parse_robots(robots_text)
    robots_info = robots_report(groups)
    entities["robots"] = {
        "url": robots_url,
        "http_status": robots_result.status,
        "sitemaps": declared_sitemaps,
        **robots_info,
    }

    if robots_result.ok() and robots_text.strip():
        discovery.append(mk("robots.present", "discovery", 8, "pass", "robots.txt доступен."))
    elif robots_result.ok():
        discovery.append(mk("robots.present", "discovery", 8, "warning", "robots.txt пустой."))
    else:
        discovery.append(mk("robots.present", "discovery", 8, "warning",
                            f"robots.txt недоступен (HTTP {robots_result.status})."))

    if robots_info["wildcard_allows_root"]:
        discovery.append(mk("robots.allows_root", "discovery", 10, "pass",
                            "Для всех ботов корень сайта открыт."))
    else:
        discovery.append(mk("robots.allows_root", "discovery", 10, "critical",
                            "Директива «Disallow: /» закрывает сайт целиком (признак карантина или полного запрета)."))

    blocked = robots_info["blocked_ai_bots"]
    ratio = robots_info["ai_bots_allowed"] / robots_info["ai_bots_total"]
    if blocked:
        discovery.append(mk(
            "robots.ai_bots", "discovery", 10, "critical",
            "Для AI-ботов есть явный запрет: " + ", ".join(blocked) + ".",
            ratio=ratio,
        ))
    else:
        discovery.append(mk("robots.ai_bots", "discovery", 10, "pass",
                            "AI-боты (GPTBot, OAI-SearchBot, ClaudeBot, PerplexityBot, Google-Extended) не заблокированы.",
                            ratio=1.0))

    sitemap_url = declared_sitemaps[0] if declared_sitemaps else urljoin(start_url, "/sitemap.xml")
    sitemap_result = fetcher.get(sitemap_url)
    sitemap_info = _sitemap_info(sitemap_result)
    entities["sitemap"] = {"url": sitemap_url, **sitemap_info}
    if sitemap_result.ok() and sitemap_info["valid"]:
        discovery.append(mk("sitemap.present", "discovery", 8, "pass", "sitemap.xml найден и является XML-картой."))
        if sitemap_info["urls"] > 0:
            discovery.append(mk("sitemap.urls", "discovery", 4, "pass",
                                f"URL в карте сайта: {sitemap_info['urls']}."))
        else:
            discovery.append(mk("sitemap.urls", "discovery", 4, "warning",
                                "В sitemap.xml нет ни одного <loc>."))
    else:
        detail = sitemap_info["error"] or f"HTTP {sitemap_result.status}"
        discovery.append(mk("sitemap.present", "discovery", 8, "warning",
                            f"sitemap.xml недоступен или невалиден: {detail}."))
        discovery.append(mk("sitemap.urls", "discovery", 4, "warning",
                            "Без sitemap.xml AI-краулерам сложнее найти страницы."))

    if declared_sitemaps:
        discovery.append(mk("robots.sitemap_ref", "discovery", 3, "pass",
                            "robots.txt ссылается на sitemap."))
    else:
        discovery.append(mk("robots.sitemap_ref", "discovery", 3, "warning",
                            "В robots.txt нет директивы Sitemap:."))

    if home and home.parser is not None:
        if "noindex" in home.parser.robots or "none" in home.parser.robots.split(","):
            discovery.append(mk("homepage.indexable", "discovery", 6, "critical",
                                "На главной стоит meta robots noindex/none — страница закрыта от индексации."))
        else:
            discovery.append(mk("homepage.indexable", "discovery", 6, "pass",
                                "На главной нет noindex."))

    # --- llms.txt -------------------------------------------------------
    llms_url = urljoin(start_url, "/llms.txt")
    llms_result = fetcher.get(llms_url)
    agent_content: List[Dict[str, Any]] = []
    llms_report: Optional[Dict[str, Any]] = None
    # HTML-заглушка или пустой llms.txt: категория получает 0 баллов.
    llms_blocking = False
    if llms_result.status == 200:
        raw = llms_result.content
        try:
            raw.decode("utf-8")
            utf8_ok = True
        except UnicodeDecodeError:
            utf8_ok = False
        llms_report = check_llms_text(
            llms_result.text(),
            base_url=start_url,
            fetcher=fetcher,
            verify_links=True,
        )
        llms_report["http_status"] = llms_result.status
        llms_report["utf8"] = utf8_ok
        entities["llms_txt"] = {
            "url": llms_url,
            "http_status": 200,
            "utf8": utf8_ok,
            "stats": llms_report["stats"],
        }
        agent_content.append(mk("llms.present", "agent_content", 12, "pass",
                                "/llms.txt доступен (HTTP 200)."))
        agent_content.append(mk(
            "llms.utf8", "agent_content", 4,
            "pass" if utf8_ok else "warning",
            "llms.txt валидный UTF-8." if utf8_ok else "llms.txt не является валидным UTF-8.",
        ))
        weights = {
            "llms.empty": 6,
            "llms.not_html": 6,
            "llms.h1": 7,
            "llms.summary": 7,
            "llms.sections": 6,
            "llms.links": 4,
            "llms.links_valid": 8,
        }
        for check in llms_report["checks"]:
            weight = weights.get(check["id"])
            if weight is None:
                continue
            status = check["level"]
            ratio = 1.0 if status == "pass" else 0.0
            if check["id"] == "llms.links_valid" and llms_report["stats"]["links"]:
                checked = sum(1 for link in llms_report["links"] if link.get("status") is not None)
                if checked:
                    ratio = (checked - llms_report["stats"]["broken"]) / checked
            if check["id"] in ("llms.not_html", "llms.empty") and status == "critical":
                llms_blocking = True
            agent_content.append(mk(check["id"], "agent_content", weight, status, check["message"], ratio=ratio))
        if llms_report["stats"]["links"] >= 3:
            agent_content.append(mk("llms.links_coverage", "agent_content", 4, "pass",
                                    f"В llms.txt {llms_report['stats']['links']} ссылок на ключевые ресурсы."))
        else:
            agent_content.append(mk("llms.links_coverage", "agent_content", 4, "warning",
                                    "В llms.txt меньше 3 ссылок — агенту мало что посмотреть."))
    else:
        entities["llms_txt"] = {"url": llms_url, "http_status": llms_result.status}
        agent_content.append(mk("llms.present", "agent_content", 12, "critical",
                                f"/llms.txt недоступен (HTTP {llms_result.status}) — у AI-агентов нет карты сайта."))

    # --- Структурированные данные ---------------------------------------
    structured: List[Dict[str, Any]] = []
    all_nodes: List[Any] = []
    node_issues: List[Dict[str, Any]] = []
    total_blocks = 0
    parse_errors = 0
    for page in pages:
        if page.parser is None:
            continue
        blocks = extract_jsonld(page.text)
        analysis = analyze_jsonld_blocks(blocks)
        total_blocks += analysis["blocks"]
        parse_errors += analysis["parse_errors"]
        for node, _inherited in analysis["nodes"]:
            all_nodes.append(node)
        for issue in analysis["issues"]:
            node_issues.append({**issue, "page": page.url})
        page_summaries.append({
            "url": page.url,
            "status": page.result.status,
            "title": normalize_space(page.parser.title),
            "text_chars": page.parser.text_length(),
            "jsonld_blocks": analysis["blocks"],
        })

    if not site_reachable:
        structured.append(mk("jsonld.present", "structured_data", 10, "critical",
                             "Страница недоступна — структурированные данные проверить нельзя."))
    elif total_blocks == 0:
        structured.append(mk("jsonld.present", "structured_data", 10, "critical",
                             "На страницах нет JSON-LD — AI-система не понимает сущности сайта."))
    else:
        structured.append(mk("jsonld.present", "structured_data", 10, "pass",
                             f"Блоков JSON-LD найдено: {total_blocks}."))

    if total_blocks:
        structured.append(mk(
            "jsonld.valid_json", "structured_data", 10,
            "pass" if parse_errors == 0 else "critical",
            f"Ошибок парсинга JSON-LD: {parse_errors}.",
            ratio=(total_blocks - parse_errors) / total_blocks,
        ))

        supported = [node for node in all_nodes if any(canonical_type(t) for t in node_types(node))]
        structured.append(mk(
            "jsonld.supported_types", "structured_data", 10,
            "pass" if supported else "warning",
            f"Узлов поддерживаемых типов: {len(supported)} из {len(all_nodes)}.",
            ratio=(len(supported) / len(all_nodes)) if all_nodes else 0.0,
        ))

        critical_nodes = [item for item in node_issues if item["level"] == "critical"]
        affected = len({item["page"] for item in critical_nodes})
        required_ratio = 1.0 - (len(critical_nodes) / max(len(all_nodes), 1))
        structured.append(mk(
            "jsonld.required_fields", "structured_data", 18,
            "pass" if not critical_nodes else "critical",
            "Обязательные поля JSON-LD заполнены."
            if not critical_nodes
            else f"Проблем с обязательными полями JSON-LD: {len(critical_nodes)} (на страницах: {affected}).",
            ratio=required_ratio,
            details={"messages": [item["message"] for item in critical_nodes[:10]]},
        ))

        warnings = [item for item in node_issues if item["level"] == "warning"]
        # Общее число рекомендуемых полей по всем проверенным узлам (по одному разу на тип).
        total_recommended = sum(
            len(SCHEMA_RULES[name]["recommended"])
            for node in all_nodes
            for name in (canonical_type(t) for t in node_types(node))
            if name
        )
        structured.append(mk(
            "jsonld.recommended_fields", "structured_data", 8,
            "pass" if not warnings else "warning",
            "Рекомендуемые поля JSON-LD заполнены."
            if not warnings
            else f"Рекомендуемых полей не хватает: {len(warnings)}.",
            ratio=1.0 - (len(warnings) / max(total_recommended, 1)),
            details={"messages": [item["message"] for item in warnings[:10]]},
        ))

        duplicates = find_jsonld_duplicates(all_nodes)
        structured.append(mk(
            "jsonld.duplicates", "structured_data", 5,
            "pass" if not duplicates else "warning",
            "Дубликатов JSON-LD нет." if not duplicates else "Дубликаты JSON-LD: " + "; ".join(duplicates[:5]) + ".",
        ))

        resolved_types = sorted({canonical_type(t) for node in all_nodes for t in node_types(node) if canonical_type(t)})
        entities["jsonld_types"] = resolved_types

        home_identity = False
        if home and home.parser is not None:
            home_blocks = extract_jsonld(home.text)
            home_nodes = [node for block in home_blocks if block.get("data") is not None
                          for node in iter_jsonld_nodes(block["data"])]
            home_identity = any(
                canonical_type(t) in ("Organization", "LocalBusiness", "WebSite")
                for node in home_nodes for t in node_types(node)
            )
        structured.append(mk(
            "jsonld.identity", "structured_data", 8,
            "pass" if home_identity else "critical",
            "На главной есть сущность организации/сайта."
            if home_identity
            else "На главной нет Organization / LocalBusiness / WebSite — AI не понимает, что это за сайт.",
        ))

        core_present = [t for t in resolved_types if t in CORE_SCHEMA_TYPES]
        if len(core_present) >= 2:
            structured.append(mk("jsonld.coverage", "structured_data", 5, "pass",
                                 "Покрытие типов: " + ", ".join(core_present) + "."))
        else:
            structured.append(mk("jsonld.coverage", "structured_data", 5, "warning",
                                 "Покрыт только один ключевой тип. Добавьте, например, WebSite, FAQPage или BreadcrumbList."))
    else:
        entities["jsonld_types"] = []

    # --- Метаданные: по каждой странице ---------------------------------
    metadata: List[Dict[str, Any]] = []
    per_page_scores: List[int] = []
    if pages and site_reachable:
        for page in pages:
            if page.parser is None:
                continue
            checks = page_checks(page.url, page.parser)
            metadata.extend(checks)
            per_page_scores.append(score_checks(checks, 25))

    categories: Dict[str, Dict[str, Any]] = {
        "discovery": {
            "label": "Обнаружение и индексация",
            "score": score_checks(discovery, 25),
            "max": 25,
        },
        "structured_data": {
            "label": "Структурированные данные",
            "score": score_checks(structured, 30),
            "max": 30,
        },
        "metadata": {
            "label": "Метаданные и семантика",
            "score": int(round(sum(per_page_scores) / len(per_page_scores))) if per_page_scores else 0,
            "max": 25,
        },
        "agent_content": {
            "label": "Контент для AI-агентов",
            "score": 0 if llms_blocking else score_checks(agent_content, 20),
            "max": 20,
        },
    }

    if not site_reachable:
        for key in ("discovery", "structured_data", "metadata", "agent_content"):
            categories[key]["score"] = 0

    all_checks = discovery + structured + metadata + agent_content
    severity_rank = {"critical": 0, "warning": 1, "pass": 2}
    category_rank = {"discovery": 0, "structured_data": 1, "metadata": 2, "agent_content": 3}
    all_checks.sort(key=lambda c: (
        severity_rank.get(c["status"], 3),
        category_rank.get(c["category"], 9),
        c["id"],
        c.get("page") or "",
    ))
    for check in all_checks:
        check["key"] = f'{check["category"]}|{check["id"]}|{check.get("page") or "-"}'

    summary = {
        "critical": sum(1 for c in all_checks if c["status"] == "critical"),
        "warning": sum(1 for c in all_checks if c["status"] == "warning"),
        "pass": sum(1 for c in all_checks if c["status"] == "pass"),
    }

    total_score = sum(cat["score"] for cat in categories.values())

    report: Dict[str, Any] = {
        "tool": TOOL_NAME,
        "version": TOOL_VERSION,
        "generated_at": now_utc_iso(),
        "url": target,
        "site_url": start_url,
        "score": total_score,
        "categories": categories,
        "summary": summary,
        "issues": all_checks,
        "pages": page_summaries,
        "entities": entities,
        "limits": {
            "max_pages": max_pages,
            "pages_audited": len(page_summaries),
        },
        "disclaimer": (
            "Оценка отражает техническую и семантическую готовность сайта к AI-поиску. "
            "Она не гарантирует попадание в ответы ChatGPT, Perplexity или других AI-систем "
            "и не является обещанием ранжирования."
        ),
    }
    return report


# ---------------------------------------------------------------------------
# Отрисовка: Markdown и HTML
# ---------------------------------------------------------------------------

CSS = """
*,*::before,*::after{box-sizing:border-box}
:root{
  --bg:#f5f7fb;--panel:#ffffff;--fg:#0f172a;--muted:#5c6779;--line:#e3e7ef;
  --accent:#2f5cff;--good:#0e9f6e;--warn:#b54708;--bad:#d92d20;
  --good-bg:#e6f7f0;--warn-bg:#fff3e2;--bad-bg:#fdeceb;--accent-bg:#edf1ff;
  --shadow:0 1px 2px rgba(16,24,40,.06),0 8px 24px rgba(16,24,40,.05);
}
@media (prefers-color-scheme: dark){
  :root{--bg:#0a1020;--panel:#121a2b;--fg:#e6ebf5;--muted:#96a3ba;--line:#22304a;
  --accent:#8aa8ff;--good:#3ddc97;--warn:#fbbf24;--bad:#ff7a70;
  --good-bg:#0f2b22;--warn-bg:#2a2110;--bad-bg:#2c1514;--accent-bg:#18213a;
  --shadow:0 1px 2px rgba(0,0,0,.4),0 8px 24px rgba(0,0,0,.35);}
}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,"Noto Sans",sans-serif;-webkit-font-smoothing:antialiased}
.wrap{max-width:1040px;margin:0 auto;padding:36px 20px 72px}
.eyebrow{font-size:12px;letter-spacing:.14em;text-transform:uppercase;color:var(--accent);font-weight:700;margin-bottom:8px}
h1{font-size:clamp(24px,3.2vw,32px);line-height:1.2;letter-spacing:-.02em;margin:0 0 6px}
h2{font-size:18px;letter-spacing:-.01em;margin:0 0 14px}
h3{font-size:15px;margin:0 0 10px}
.sub{color:var(--muted);margin:0;word-break:break-all}
.top{display:flex;justify-content:space-between;gap:20px;align-items:flex-start;flex-wrap:wrap;margin-bottom:26px}
.stamp{color:var(--muted);font-size:12.5px;padding-top:6px;white-space:nowrap}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:22px;box-shadow:var(--shadow);margin-bottom:18px}
.hero{display:flex;gap:28px;align-items:center;flex-wrap:wrap}
.ring{--pct:0;--rc:var(--accent);width:136px;height:136px;border-radius:50%;background:conic-gradient(var(--rc) calc(var(--pct)*1%),var(--line) 0);display:grid;place-items:center;flex:none}
.ring.good{--rc:var(--good)}.ring.warn{--rc:var(--warn)}.ring.bad{--rc:var(--bad)}
.ring-in{width:106px;height:106px;border-radius:50%;background:var(--panel);display:flex;flex-direction:column;align-items:center;justify-content:center;gap:1px}
.ring-in b{font-size:32px;line-height:1;letter-spacing:-.02em}
.ring-in small{font-size:11.5px;color:var(--muted)}
.hero-facts{display:flex;gap:28px;flex-wrap:wrap;flex:1 1 320px}
.fact{min-width:96px}
.fact b{display:block;font-size:26px;line-height:1.1;letter-spacing:-.02em}
.fact span{font-size:12.5px;color:var(--muted)}
.crit b{color:var(--bad)}.warnc b{color:var(--warn)}.okc b{color:var(--good)}
.cats{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px}
.cat{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:14px 16px}
.cat-top{display:flex;justify-content:space-between;align-items:baseline;gap:10px;margin-bottom:8px;font-size:13.5px}
.cat-top b{font-size:16px}
.cat-top small{color:var(--muted);font-weight:500}
.bar{height:8px;border-radius:999px;background:var(--line);overflow:hidden}
.bar i{display:block;height:100%;border-radius:999px;background:var(--accent);transition:none}
.bar i.good{background:var(--good)}.bar i.warn{background:var(--warn)}.bar i.bad{background:var(--bad)}
table{width:100%;border-collapse:collapse}
th,td{text-align:left;padding:11px 12px;border-bottom:1px solid var(--line);vertical-align:top;font-size:14px}
th{font-size:11.5px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);font-weight:700}
tr:last-child td{border-bottom:none}
td.url{color:var(--muted);font-size:12.5px;word-break:break-all;max-width:260px}
.pill{display:inline-block;padding:2px 9px;border-radius:999px;font-size:11.5px;font-weight:700;white-space:nowrap;letter-spacing:.01em}
.pill.pass{background:var(--good-bg);color:var(--good)}
.pill.warning{background:var(--warn-bg);color:var(--warn)}
.pill.critical{background:var(--bad-bg);color:var(--bad)}
.notes{margin:8px 0 0;padding-left:18px;color:var(--muted);font-size:13px}
.notes li{margin:2px 0}
.chips{display:flex;gap:8px;flex-wrap:wrap}
.chip{background:var(--accent-bg);color:var(--accent);border-radius:999px;padding:4px 11px;font-size:12.5px;font-weight:600}
.muted{color:var(--muted)}
.small{font-size:13px}
.footer{color:var(--muted);font-size:12.5px;margin-top:26px;line-height:1.55}
details{border-top:1px solid var(--line);padding-top:12px}
details summary{cursor:pointer;color:var(--muted);font-size:13.5px;font-weight:600}
.scoreline{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.delta{font-weight:700;border-radius:999px;padding:3px 10px;font-size:13px}
.delta.up{background:var(--good-bg);color:var(--good)}
.delta.down{background:var(--bad-bg);color:var(--bad)}
.delta.flat{background:var(--accent-bg);color:var(--accent)}
.arrow{font-size:22px;color:var(--muted)}
.compare{width:100%;border-collapse:collapse}
.compare td,.compare th{padding:9px 12px}
.nowrap{white-space:nowrap}
.tag{display:inline-block;font-size:12px;color:var(--muted);font-weight:500;margin-left:8px}
.actions{margin:0;padding-left:20px;display:grid;gap:14px}
.actions li h3{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:0 0 4px;font-size:15px}
.actions li p{margin:4px 0}
pre{background:#0b1220;color:#e6ebf5;border-radius:12px;padding:14px;overflow-x:auto;font:13px/1.5 ui-monospace,Consolas,monospace;margin:0;white-space:pre-wrap;word-break:break-word}
@media (max-width:560px){.wrap{padding:24px 16px 56px}.panel{padding:18px}td.url{display:none}}
"""

DISCLAIMER = (
    "Оценка отражает техническую и семантическую готовность сайта к AI-поиску. "
    "Она не гарантирует попадание в ответы ChatGPT, Perplexity или других AI-систем "
    "и не является обещанием ранжирования."
)


def page_shell(title: str, body: str) -> str:
    return (
        "<!doctype html>\n<html lang=\"ru\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        f"<title>{esc(title)}</title>\n<style>{CSS}</style>\n</head>\n<body>\n"
        f"<div class=\"wrap\">\n{body}\n</div>\n</body>\n</html>\n"
    )


def _status_pill(status: str) -> str:
    return f'<span class="pill {esc(status)}">{esc(status)}</span>'


def _category_cards(categories: Dict[str, Dict[str, Any]]) -> str:
    cards = []
    for category in categories.values():
        maximum = int(category["max"]) or 1
        score = int(category["score"])
        pct = int(round(score / maximum * 100))
        klass = score_class(score, maximum)
        cards.append(
            f'<div class="cat"><div class="cat-top"><span>{esc(category["label"])}</span>'
            f'<b>{score}<small>/{maximum}</small></b></div>'
            f'<div class="bar"><i class="{klass}" style="width:{pct}%"></i></div></div>'
        )
    return '<div class="cats">' + "".join(cards) + "</div>"


def _issues_table(items: Sequence[Dict[str, Any]], with_category: bool = False) -> str:
    head = "<tr><th>Уровень</th>"
    if with_category:
        head += "<th>Категория</th>"
    head += "<th>Проблема</th><th>Страница</th></tr>"
    rows = []
    for issue in items:
        notes = ""
        messages = (issue.get("details") or {}).get("messages") or []
        if messages:
            notes = '<ul class="notes">' + "".join(f"<li>{esc(m)}</li>" for m in messages[:10]) + "</ul>"
        category = ""
        if with_category:
            category = f'<td>{esc(issue["category"])}</td>'
        rows.append(
            f'<tr><td>{_status_pill(issue["status"])}</td>{category}'
            f'<td>{esc(issue["message"])}{notes}</td>'
            f'<td class="url">{esc(issue.get("page") or "—")}</td></tr>'
        )
    return f'<table>{head}{"".join(rows)}</table>'


def render_audit_html(report: Dict[str, Any]) -> str:
    score = int(report["score"])
    issues = report.get("issues") or []
    critical = [i for i in issues if i["status"] == "critical"]
    warnings = [i for i in issues if i["status"] == "warning"]
    passes = [i for i in issues if i["status"] == "pass"]
    summary = report.get("summary", {})

    top = critical[:10]
    top_block = (
        '<section class="panel"><h2>Приоритетные исправления</h2>'
        + (_issues_table(top, with_category=True) if top
           else '<p class="muted">Критичных проблем нет.</p>')
        + "</section>"
    )

    warning_block = (
        '<section class="panel"><h2>Предупреждения</h2>'
        + (_issues_table(warnings, with_category=True)
           if warnings else '<p class="muted">Предупреждений нет.</p>')
        + "</section>"
    )

    pass_block = ""
    if passes:
        pass_block = (
            '<section class="panel"><details><summary>Пройденные проверки · '
            f'{len(passes)}</summary><div style="margin-top:12px">'
            + _issues_table(passes, with_category=True)
            + "</div></details></section>"
        )

    pages = report.get("pages") or []
    pages_rows = "".join(
        f'<tr><td class="url">{esc(p["url"])}</td><td>{p.get("status")}</td>'
        f'<td>{p.get("text_chars", 0)}</td><td>{p.get("jsonld_blocks", 0)}</td></tr>'
        for p in pages
    )
    pages_block = (
        '<section class="panel"><h2>Проверенные страницы</h2>'
        '<table><tr><th>URL</th><th>HTTP</th><th>Текст, симв.</th><th>JSON-LD блоков</th></tr>'
        f'{pages_rows}</table>'
        '<p class="small muted" style="margin-bottom:0">Текст считается без рендеринга JS — '
        'именно столько видит AI-краулер.</p></section>'
    )

    body = f"""
<header class="top">
  <div>
    <div class="eyebrow">uCoz · AI Readiness</div>
    <h1>Готовность сайта к AI-поиску</h1>
    <p class="sub">{esc(report.get("site_url", ""))}</p>
  </div>
  <div class="stamp">{esc(str(report.get("generated_at", ""))[:19].replace("T", " "))} UTC</div>
</header>

<section class="panel hero">
  <div class="ring {score_class(score)}" style="--pct:{score}">
    <div class="ring-in"><b>{score}</b><small>из 100</small></div>
  </div>
  <div class="hero-facts">
    <div class="fact crit"><b>{summary.get("critical", len(critical))}</b><span>критичных</span></div>
    <div class="fact warnc"><b>{summary.get("warning", len(warnings))}</b><span>предупреждений</span></div>
    <div class="fact okc"><b>{summary.get("pass", len(passes))}</b><span>пройдено</span></div>
    <div class="fact"><b>{len(pages)}</b><span>страниц проверено</span></div>
  </div>
</section>

{_category_cards(report.get("categories", {}))}
{top_block}
{warning_block}
{pages_block}
{pass_block}

<p class="footer">{esc(DISCLAIMER)}</p>
"""
    return page_shell("AI Readiness Report", body)


def render_audit_md(report: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append(f"# AI Readiness — {report.get('site_url', '')}")
    lines.append("")
    lines.append(f"**Оценка: {report['score']}/100** · критичных: {report['summary']['critical']} · "
                 f"предупреждений: {report['summary']['warning']} · пройдено: {report['summary']['pass']}")
    lines.append("")
    lines.append("| Категория | Оценка | Максимум |")
    lines.append("|---|---:|---:|")
    for category in report.get("categories", {}).values():
        lines.append(f"| {category['label']} | {category['score']} | {category['max']} |")
    lines.append("")
    for status, title in (("critical", "Критичные проблемы"), ("warning", "Предупреждения")):
        items = [i for i in report.get("issues", []) if i["status"] == status]
        lines.append(f"## {title}")
        lines.append("")
        if not items:
            lines.append("Нет.")
        else:
            for issue in items:
                page = f" — `{issue['page']}`" if issue.get("page") else ""
                lines.append(f"- **{issue['id']}**: {issue['message']}{page}")
        lines.append("")
    pages = report.get("pages") or []
    if pages:
        lines.append("## Проверенные страницы")
        lines.append("")
        lines.append("| URL | HTTP | Текст | JSON-LD |")
        lines.append("|---|---:|---:|---:|")
        for page in pages:
            lines.append(f"| `{page['url']}` | {page.get('status')} | {page.get('text_chars', 0)} | {page.get('jsonld_blocks', 0)} |")
        lines.append("")
    lines.append(f"> {DISCLAIMER}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Diff
# ---------------------------------------------------------------------------


def _issue_map(report: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    mapping: Dict[str, Dict[str, Any]] = {}
    for issue in report.get("issues", []):
        key = issue.get("key") or f'{issue.get("category")}|{issue.get("id")}|{issue.get("page") or "-"}'
        mapping[key] = issue
    return mapping


def build_diff(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    before_map = _issue_map(before)
    after_map = _issue_map(after)

    resolved = [
        issue for key, issue in before_map.items()
        if issue["status"] != "pass" and (key not in after_map or after_map[key]["status"] == "pass")
    ]
    remaining = [
        issue for key, issue in after_map.items()
        if issue["status"] != "pass" and key in before_map and before_map[key]["status"] != "pass"
    ]
    new = [
        issue for key, issue in after_map.items()
        if issue["status"] != "pass" and (key not in before_map or before_map[key]["status"] == "pass")
    ]

    before_types = set((before.get("entities") or {}).get("jsonld_types") or [])
    after_types = set((after.get("entities") or {}).get("jsonld_types") or [])
    added_types = sorted(after_types - before_types)
    removed_types = sorted(before_types - after_types)

    before_cats = before.get("categories", {})
    after_cats = after.get("categories", {})
    category_rows = []
    for key in after_cats:
        b = before_cats.get(key, {"score": 0, "max": after_cats[key]["max"], "label": after_cats[key]["label"]})
        category_rows.append({
            "key": key,
            "label": after_cats[key]["label"],
            "before": int(b.get("score", 0)),
            "after": int(after_cats[key]["score"]),
            "max": int(after_cats[key]["max"]),
        })

    return {
        "url": after.get("site_url", before.get("site_url", "")),
        "target": after.get("url", before.get("url", "")),
        "generated_at": now_utc_iso(),
        "before": {
            "score": int(before.get("score", 0)),
            "categories": before_cats,
            "summary": before.get("summary", {}),
            "generated_at": before.get("generated_at", ""),
        },
        "after": {
            "score": int(after.get("score", 0)),
            "categories": after_cats,
            "summary": after.get("summary", {}),
            "generated_at": after.get("generated_at", ""),
        },
        "delta": int(after.get("score", 0)) - int(before.get("score", 0)),
        "categories": category_rows,
        "resolved": sorted(resolved, key=lambda i: i["id"]),
        "remaining": sorted(remaining, key=lambda i: i["id"]),
        "new": sorted(new, key=lambda i: i["id"]),
        "added_types": added_types,
        "removed_types": removed_types,
        "llms_before": ((before.get("entities") or {}).get("llms_txt") or {}).get("http_status") == 200,
        "llms_after": ((after.get("entities") or {}).get("llms_txt") or {}).get("http_status") == 200,
    }


def _delta_badge(delta: int) -> str:
    klass = "up" if delta > 0 else ("down" if delta < 0 else "flat")
    sign = f"+{delta}" if delta > 0 else str(delta)
    return f'<span class="delta {klass}">{sign}</span>'


def render_diff_html(diff: Dict[str, Any]) -> str:
    before_score = diff["before"]["score"]
    after_score = diff["after"]["score"]
    rows = "".join(
        f'<tr><td>{esc(row["label"])}</td><td class="nowrap">{row["before"]} / {row["max"]}</td>'
        f'<td class="nowrap">{row["after"]} / {row["max"]}</td>'
        f'<td class="nowrap">{_delta_badge(row["after"] - row["before"])}</td></tr>'
        for row in diff["categories"]
    )
    resolved = diff["resolved"]
    remaining = diff["remaining"]
    new = diff["new"]

    types_block = ""
    if diff["added_types"] or diff["removed_types"]:
        chips = "".join(f'<span class="chip">+ {esc(t)}</span>' for t in diff["added_types"])
        chips += "".join(f'<span class="chip">− {esc(t)}</span>' for t in diff["removed_types"])
        types_block = f'<section class="panel"><h2>Сущности Schema.org</h2><div class="chips">{chips}</div></section>'

    llms_note = ""
    if diff["llms_after"] and not diff["llms_before"]:
        llms_note = '<p class="small muted" style="margin:12px 0 0">llms.txt появился: карта сайта для AI-агентов теперь доступна.</p>'

    body = f"""
<header class="top">
  <div>
    <div class="eyebrow">uCoz · AI Readiness</div>
    <h1>Было → Стало</h1>
    <p class="sub">{esc(diff.get("url", ""))}</p>
  </div>
  <div class="stamp">{esc(str(diff.get("generated_at", ""))[:19].replace("T", " "))} UTC</div>
</header>

<section class="panel">
  <div class="scoreline">
    <div class="ring {score_class(before_score)}" style="--pct:{before_score};width:112px;height:112px">
      <div class="ring-in" style="width:88px;height:88px"><b style="font-size:26px">{before_score}</b><small>было</small></div>
    </div>
    <span class="arrow">→</span>
    <div class="ring {score_class(after_score)}" style="--pct:{after_score};width:136px;height:136px">
      <div class="ring-in" style="width:106px;height:106px"><b style="font-size:32px">{after_score}</b><small>стало</small></div>
    </div>
    <div style="flex:1 1 240px">
      <div style="font-size:34px;letter-spacing:-.02em;line-height:1.1">{_delta_badge(diff["delta"])}</div>
      <p class="muted" style="margin:8px 0 0">Закрыто проблем: <b>{len(resolved)}</b> · осталось: <b>{len(remaining)}</b> ·
      новых: <b>{len(new)}</b></p>
    </div>
  </div>
</section>

<section class="panel">
  <h2>Категории</h2>
  <table class="compare">
    <tr><th>Категория</th><th>Было</th><th>Стало</th><th>Δ</th></tr>
    {rows}
  </table>
  {llms_note}
</section>

{types_block}

<section class="panel">
  <h2>Закрытые проблемы · {len(resolved)}</h2>
  {_issues_table(resolved, with_category=True) if resolved else '<p class="muted">Нет — сравнение не нашло закрытых пунктов.</p>'}
</section>

<section class="panel">
  <h2>Осталось исправить · {len(remaining)}</h2>
  {_issues_table(remaining, with_category=True) if remaining else '<p class="muted">Блокирующих проблем не осталось.</p>'}
</section>

<section class="panel">
  <h2>Новые замечания · {len(new)}</h2>
  {_issues_table(new, with_category=True) if new else '<p class="muted">Новых проблем не появилось.</p>'}
</section>

<p class="footer">{esc(DISCLAIMER)} Показатели «было» и «стало» получены одним и тем же аудитором.</p>
"""
    return page_shell("AI Readiness Before After", body)


def render_diff_md(diff: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append(f"# Отчёт Было → Стало — {diff.get('url', '')}")
    lines.append("")
    lines.append(f"**Оценка: {diff['before']['score']} → {diff['after']['score']} "
                 f"({'+' if diff['delta'] > 0 else ''}{diff['delta']})**")
    lines.append("")
    lines.append("| Категория | Было | Стало | Δ |")
    lines.append("|---|---:|---:|---:|")
    for row in diff["categories"]:
        delta = row["after"] - row["before"]
        lines.append(f"| {row['label']} | {row['before']}/{row['max']} | {row['after']}/{row['max']} | "
                     f"{'+' if delta > 0 else ''}{delta} |")
    lines.append("")
    if diff["added_types"]:
        lines.append("Добавленные типы Schema.org: " + ", ".join(diff["added_types"]))
        lines.append("")
    for key, title in (("resolved", "Закрытые проблемы"), ("remaining", "Осталось исправить"), ("new", "Новые замечания")):
        lines.append(f"## {title} · {len(diff[key])}")
        lines.append("")
        if not diff[key]:
            lines.append("Нет.")
        else:
            for issue in diff[key]:
                page = f" — `{issue['page']}`" if issue.get("page") else ""
                lines.append(f"- **{issue['id']}**: {issue['message']}{page}")
        lines.append("")
    lines.append(f"> {DISCLAIMER}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Валидаторы для CLI
# ---------------------------------------------------------------------------


def load_source(source: str, timeout: float = DEFAULT_TIMEOUT) -> Tuple[str, Optional[FetchResult]]:
    if source.startswith(("http://", "https://")):
        fetcher = HttpFetcher(timeout=timeout)
        return source, fetcher.get(source)
    path = Path(source)
    if not path.is_file():
        return source, None
    return source, FetchResult(source, 200, content_type_for_path(path), path.read_bytes())


def validate_llms_source(
    source: str,
    duration: float = DEFAULT_TIMEOUT,
    site_dir: Optional[str] = None,
) -> Dict[str, Any]:
    label, result = load_source(source, duration)
    if result is None:
        return {"source": source, "ok": False, "error": "Файл не найден.", "checks": [], "links": [], "stats": {}}
    if result.status != 200:
        return {
            "source": source,
            "ok": False,
            "error": f"HTTP {result.status} {result.error}".strip(),
            "checks": [{"id": "llms.http", "level": "critical", "message": f"Не удалось получить llms.txt (HTTP {result.status})."}],
            "links": [],
            "stats": {},
        }
    if source.startswith(("http://", "https://")):
        base_url = source
        fetcher: Any = HttpFetcher(timeout=duration)
        verify = True
    elif site_dir:
        fetcher = LocalDirFetcher(Path(site_dir))
        base_url = fetcher.base
        verify = True
    else:
        fetcher = None
        base_url = ""
        verify = False
    raw = result.content
    try:
        raw.decode("utf-8")
        utf8_ok = True
    except UnicodeDecodeError:
        utf8_ok = False
    report = check_llms_text(result.text(), base_url=base_url, fetcher=fetcher, verify_links=verify)
    report["source"] = source
    report["utf8"] = utf8_ok
    if not utf8_ok:
        report["checks"].insert(0, {"id": "llms.utf8", "level": "critical", "message": "Файл не является валидным UTF-8."})
        report["ok"] = False
    else:
        report["checks"].insert(0, {"id": "llms.utf8", "level": "pass", "message": "Кодировка UTF-8 корректна."})
    return report


def validate_jsonld_source(source: str, duration: float = DEFAULT_TIMEOUT) -> Dict[str, Any]:
    label, result = load_source(source, duration)
    if result is None:
        return {"source": source, "ok": False, "error": "Файл не найден.", "blocks": 0, "nodes": 0, "issues": []}
    if result.status != 200:
        return {
            "source": source,
            "ok": False,
            "error": f"HTTP {result.status}",
            "blocks": 0,
            "nodes": 0,
            "issues": [{"level": "critical", "field": "", "message": f"Не удалось получить источник (HTTP {result.status})."}],
        }
    text = result.text()
    suffix = Path(urlparse(source).path).suffix.lower()
    is_html = suffix in (".html", ".htm", ".php", ".asp", ".aspx", ".shtml") or "<script" in text.lower()
    if is_html:
        blocks = extract_jsonld(text)
    else:
        blocks = [{"raw": text, "data": None, "error": None}]
        try:
            blocks[0]["data"] = json.loads(text)
        except Exception as exc:  # noqa: BLE001
            blocks[0]["error"] = f"{type(exc).__name__}: {exc}"
    analysis = analyze_jsonld_blocks(blocks)
    issues = list(analysis["issues"])
    if analysis["blocks"] == 0:
        issues.append({
            "level": "critical",
            "field": "",
            "message": "На странице не найдено ни одного блока JSON-LD.",
        })
    critical = [i for i in issues if i["level"] == "critical"]
    return {
        "source": source,
        "ok": not critical,
        "blocks": analysis["blocks"],
        "nodes": len(analysis["nodes"]),
        "parse_errors": analysis["parse_errors"],
        "issues": issues,
        "types": sorted({t for node, _ctx in analysis["nodes"] for t in node_types(node)}),
    }


# ---------------------------------------------------------------------------
# plan: «дай ссылку — покажи, что делать»
# ---------------------------------------------------------------------------

SOCIAL_HOSTS = (
    "vk.com", "t.me", "telegram.me", "ok.ru", "youtube.com", "youtu.be",
    "dzen.ru", "zen.yandex.ru", "rutube.ru", "instagram.com", "facebook.com",
    "twitter.com", "x.com", "github.com", "linkedin.com",
)
TITLE_SEPARATORS = (" — ", " – ", " | ", " · ", " :: ", " - ")

# Краткие инструкции «что делать» для каждого кода проверки.
# where — где именно применять правку, чтобы агент не гадал.
ACTION_HINTS: Dict[str, Dict[str, str]] = {
    "site.reachable": {
        "title": "Вернуть доступность главной страницы",
        "how": "Главная отвечает ошибкой: AI-краулер и аудитор видят пустую страницу. Проверьте карантин, DNS и редиректы.",
        "where": "uCoz control panel · modules_read (quarantine_status)",
    },
    "robots.present": {
        "title": "Отдать robots.txt",
        "how": "Сейчас файла нет или он пустой. Черновик robots.txt в этом плане можно взять за основу.",
        "where": "robots.txt в корне сайта (files_write)",
    },
    "robots.allows_root": {
        "title": "Открыть корень сайта в robots.txt",
        "how": "Директива «Disallow: /» закрывает сайт целиком. Если сайт публичный — уберите её, закрыв только служебные пути вроде /admin.",
        "where": "robots.txt в корне сайта",
    },
    "robots.ai_bots": {
        "title": "Убрать запрет для AI-ботов",
        "how": "GPTBot, OAI-SearchBot, ClaudeBot, PerplexityBot и Google-Extended заблокированы. Снимите «Disallow: /» в их группах: черновик robots.txt уже это делает.",
        "where": "robots.txt в корне сайта",
    },
    "sitemap.present": {
        "title": "Включить sitemap.xml",
        "how": "Карта сайта недоступна или не парсится как XML. Включите её штатными средствами uCoz, а не собирайте URL вручную.",
        "where": "uCoz control panel · модуль карты сайта",
    },
    "sitemap.urls": {
        "title": "Наполнить sitemap.xml страницами",
        "how": "В карте нет ни одного <loc>. Пересоберите sitemap после добавления страниц.",
        "where": "uCoz control panel · модуль карты сайта",
    },
    "robots.sitemap_ref": {
        "title": "Сослаться на sitemap из robots.txt",
        "how": "Добавьте строку «Sitemap: https://сайт/sitemap.xml» в конец robots.txt.",
        "where": "robots.txt в корне сайта",
    },
    "homepage.indexable": {
        "title": "Снять noindex с главной",
        "how": "meta robots noindex/none закрывает главную от индексации. Уберите тег из шаблона главной страницы.",
        "where": "uCoz: шаблон главной (templates_write)",
    },
    "llms.present": {
        "title": "Загрузить llms.txt",
        "how": "Черновик llms.txt из этого плана собран только из подтверждённого текста страниц. Провалидируйте его и загрузите в корень.",
        "where": "uCoz: файлы сайта (files_write, path=llms.txt)",
    },
    "llms.utf8": {
        "title": "Сохранить llms.txt в UTF-8",
        "how": "Файл отдан в другой кодировке — агент увидит «кракозябры». Пересохраните в UTF-8 без BOM.",
        "where": "uCoz: файлы сайта (files_write, path=llms.txt)",
    },
    "llms.empty": {
        "title": "Заполнить llms.txt",
        "how": "Файл пустой — по спецификации llmstxt.org нужны H1, описание и ссылки.",
        "where": "uCoz: файлы сайта (files_write, path=llms.txt)",
    },
    "llms.not_html": {
        "title": "Заменить HTML-заглушку на Markdown",
        "how": "По адресу /llms.txt отдаётся HTML-страница. Нужен именно Markdown-файл.",
        "where": "uCoz: файлы сайта (files_write, path=llms.txt)",
    },
    "llms.h1": {
        "title": "Добавить H1 в llms.txt",
        "how": "Первая строка файла — «# Название сайта».",
        "where": "uCoz: файлы сайта (files_write, path=llms.txt)",
    },
    "llms.summary": {
        "title": "Добавить описание в llms.txt",
        "how": "Сразу после H1 нужна строка «> чем занимается сайт».",
        "where": "uCoz: файлы сайта (files_write, path=llms.txt)",
    },
    "llms.sections": {
        "title": "Сгруппировать ссылки в llms.txt",
        "how": "Разделите ссылки секциями «## Основное», «## Дополнительно» и т.п.",
        "where": "uCoz: файлы сайта (files_write, path=llms.txt)",
    },
    "llms.links": {
        "title": "Добавить ссылки в llms.txt",
        "how": "Агенту нужны ссылки формата «- [Название](https://сайт/страница)».",
        "where": "uCoz: файлы сайта (files_write, path=llms.txt)",
    },
    "llms.links_valid": {
        "title": "Убрать битые ссылки из llms.txt",
        "how": "Часть ссылок отвечает ошибкой — агент потратит шаги впустую.",
        "where": "uCoz: файлы сайта (files_write, path=llms.txt)",
    },
    "llms.links_coverage": {
        "title": "Расширить карту сайта для агентов",
        "how": "В llms.txt меньше трёх ссылок: добавьте ключевые страницы (главная, о компании, услуги, контакты).",
        "where": "uCoz: файлы сайта (files_write, path=llms.txt)",
    },
    "jsonld.present": {
        "title": "Добавить JSON-LD",
        "how": "Черновик JSON-LD из этого плана содержит только подтверждённые поля. Вставьте его между маркерами ucoz-ai-readiness.",
        "where": "uCoz: шаблон <head> (templates_write, patch_template)",
    },
    "jsonld.valid_json": {
        "title": "Починить невалидный JSON-LD",
        "how": "Один из блоков не парсится как JSON — обычно из-за макросов uCoz внутри разметки.",
        "where": "uCoz: шаблон <head> (templates_write, patch_template)",
    },
    "jsonld.supported_types": {
        "title": "Использовать поддерживаемые типы Schema.org",
        "how": "Оставьте 7–8 ходовых типов: Organization, LocalBusiness, WebSite, WebPage, FAQPage, Article, Product, BreadcrumbList.",
        "where": "uCoz: шаблон <head> (templates_write, patch_template)",
    },
    "jsonld.required_fields": {
        "title": "Заполнить обязательные поля JSON-LD",
        "how": "У сущности не хватает обязательных свойств (name, url, mainEntity и т.п.). Дополните разметку данными со страницы.",
        "where": "uCoz: шаблон <head> (templates_write, patch_template)",
    },
    "jsonld.recommended_fields": {
        "title": "Дополнить JSON-LD рекомендуемыми полями",
        "how": "Добавьте то, что реально есть на сайте: логотип, sameAs, контакты. Чего нет — не выдумывать.",
        "where": "uCoz: шаблон <head> (templates_write, patch_template)",
    },
    "jsonld.duplicates": {
        "title": "Убрать дубли JSON-LD",
        "how": "Одна и та же сущность размечена дважды — оставьте один блок.",
        "where": "uCoz: шаблон <head> (templates_write, patch_template)",
    },
    "jsonld.identity": {
        "title": "Добавить Organization или WebSite на главную",
        "how": "Без сущности организации/сайта AI не понимает, что за сайт перед ним.",
        "where": "uCoz: шаблон <head> (templates_write, patch_template)",
    },
    "jsonld.coverage": {
        "title": "Расширить покрытие типов",
        "how": "Один ключевой тип — мало. Добавьте WebSite, FAQPage (если есть вопросы-ответы) или BreadcrumbList.",
        "where": "uCoz: шаблон <head> (templates_write, patch_template)",
    },
    "meta.title": {
        "title": "Поправить <title>",
        "how": "Нужен уникальный заголовок 10–70 символов на каждую страницу.",
        "where": "uCoz: метаданные страницы (content_write / templates_write)",
    },
    "meta.description": {
        "title": "Добавить meta description",
        "how": "Краткое описание 50–170 символов: именно его часто берут AI-системы.",
        "where": "uCoz: метаданные страницы (content_write / templates_write)",
    },
    "meta.og_title": {
        "title": "Добавить og:title",
        "how": "Open Graph-заголовок помогает соцсетям и AI-парсерам.",
        "where": "uCoz: шаблон <head> (templates_write)",
    },
    "meta.og_description": {
        "title": "Добавить og:description",
        "how": "Короткое описание для карточек ссылок.",
        "where": "uCoz: шаблон <head> (templates_write)",
    },
    "meta.og_image": {
        "title": "Добавить og:image",
        "how": "Только реальное изображение сайта с абсолютным URL — не придумывать картинку.",
        "where": "uCoz: шаблон <head> (templates_write)",
    },
    "meta.twitter_card": {
        "title": "Добавить twitter:card",
        "how": "Необязательно, но дёшево: одна строка в шаблоне.",
        "where": "uCoz: шаблон <head> (templates_write)",
    },
    "meta.canonical": {
        "title": "Указать canonical",
        "how": "Абсолютный URL страницы защищает от дублей для краулеров.",
        "where": "uCoz: шаблон <head> (templates_write)",
    },
    "meta.lang": {
        "title": "Указать язык страницы",
        "how": "Атрибут lang у <html> — например, lang=\"ru\".",
        "where": "uCoz: шаблон (templates_write)",
    },
    "headings.h1": {
        "title": "Оставить ровно один <h1>",
        "how": "Главный заголовок страницы должен быть один и совпадать со смыслом страницы.",
        "where": "uCoz: контент страницы (content_write)",
    },
    "headings.hierarchy": {
        "title": "Выстроить иерархию заголовков",
        "how": "Заголовки должны идти h1 → h2 → h3 без пропусков уровней.",
        "where": "uCoz: контент страницы (content_write)",
    },
    "images.alt": {
        "title": "Заполнить alt у изображений",
        "how": "Alt описывает картинку словами — это единственный способ понять её без рендеринга.",
        "where": "uCoz: контент страницы (content_write)",
    },
    "content.visible_text": {
        "title": "Отдать ключевой текст без JavaScript",
        "how": "AI-краулер не выполняет JS: если текст приходит скриптом, его для агента нет. Выведите текст серверным шаблоном.",
        "where": "uCoz: шаблон страницы (templates_write)",
    },
}

CATEGORY_ORDER = {"discovery": 0, "structured_data": 1, "metadata": 2, "agent_content": 3}
CATEGORY_TITLES = {
    "discovery": "Обнаружение и индексация",
    "structured_data": "Структурированные данные",
    "metadata": "Метаданные и семантика",
    "agent_content": "Контент для AI-агентов",
}

PLAN_MCP_STEPS = (
    "Проверить карантин: modules_read(action=\"quarantine_status\"). Сайт на карантине — предупредить владельца, карантин не снимать без согласия.",
    "Снять аудит before и прочитать шаблон <head>: templates_read — сохранить исходник как бэкап до любых правок.",
    "Провалидировать черновик llms.txt: validate-llms, затем загрузить: files_write(action=\"content_put\", path=\"llms.txt\").",
    "Вставить JSON-LD между маркерами <!-- ucoz-ai-readiness:start/end -->: templates_write(action=\"patch_template\"), затем validate-jsonld на живом URL.",
    "Повторить аудит after тем же --max-pages и собрать diff: audit → diff.",
    "Отчитаться ссылками на артефакты и явно назвать ограничения: техническая готовность не гарантирует попадание в ответы AI.",
)


def _first_sentence(text: str, limit: int = 200) -> str:
    clean = normalize_space(text)
    if not clean:
        return ""
    match = re.search(r"(.+?[.!?])(\s|$)", clean)
    sentence = (match.group(1) if match else clean).strip()
    if len(sentence) > limit:
        sentence = sentence[: limit - 1].rstrip(" ,;:-") + "…"
    return sentence


def _short_label(value: str, limit: int = 60) -> str:
    clean = normalize_space(value)
    if len(clean) <= limit:
        return clean
    cut = clean[: limit - 1].rsplit(" ", 1)[0]
    return (cut or clean[: limit - 1]) + "…"


def _normalized_host(link: str) -> str:
    host = urlparse(link).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _social_links(links: Iterable[str], start_url: str) -> List[str]:
    found: List[str] = []
    for link in links:
        resolved = urljoin(start_url, link)
        if not resolved.startswith(("http://", "https://")):
            continue
        if _normalized_host(resolved) in SOCIAL_HOSTS:
            clean = strip_fragment(resolved)
            if clean not in found:
                found.append(clean)
    return found[:6]


def collect_site_facts(pages: Sequence[PageData], start_url: str) -> Dict[str, Any]:
    """Собирает только те факты о сайте, которые подтверждены его же страницами."""
    facts: Dict[str, Any] = {
        "site_name": "",
        "site_name_source": "",
        "description": "",
        "description_source": "",
        "language": "",
        "pages": [],
        "same_as": [],
        "summary_fallback": "",
    }
    html_pages = [page for page in pages if page.parser is not None]
    if not html_pages:
        return facts
    home = html_pages[0]
    facts["language"] = normalize_space(home.parser.lang)

    for block in extract_jsonld(home.text):
        if block.get("data") is None:
            continue
        for node in iter_jsonld_nodes(block["data"]):
            if not isinstance(node, dict):
                continue
            kinds = {canonical_type(t) for t in node_types(node)}
            if not kinds & {"Organization", "LocalBusiness", "WebSite"}:
                continue
            if not facts["site_name"] and non_empty(node.get("name")):
                facts["site_name"] = normalize_space(node["name"])
                facts["site_name_source"] = "JSON-LD на главной"
            if not facts["description"] and non_empty(node.get("description")):
                facts["description"] = normalize_space(node["description"])
                facts["description_source"] = "JSON-LD на главной"
            if not facts["same_as"] and non_empty(node.get("sameAs")):
                same_as = node["sameAs"]
                values = same_as if isinstance(same_as, list) else [same_as]
                facts["same_as"] = [str(v) for v in values if non_empty(v)][:6]

    if not facts["site_name"]:
        h1 = next((text for level, text in home.parser.headings if level == 1 and text), "")
        if h1:
            facts["site_name"] = normalize_space(h1)
            facts["site_name_source"] = "<h1> главной страницы"
    if not facts["site_name"]:
        title = normalize_space(home.parser.title)
        for separator in TITLE_SEPARATORS:
            if separator in title:
                title = title.split(separator)[0]
                break
        if title:
            facts["site_name"] = title
            facts["site_name_source"] = "<title> главной страницы"

    if not facts["description"]:
        description = normalize_space(home.parser.meta.get("description", "")) or normalize_space(
            home.parser.meta.get("og:description", "")
        )
        if description:
            facts["description"] = description
            facts["description_source"] = "meta description главной"
    if not facts["description"]:
        paragraphs = home.parser.paragraphs
        facts["summary_fallback"] = _first_sentence(paragraphs[0]) if paragraphs else _first_sentence(home.parser.visible_text)

    if not facts["same_as"]:
        facts["same_as"] = _social_links((link for page in html_pages for link in page.parser.links), start_url)

    for page in html_pages:
        parser = page.parser
        h1 = next((text for level, text in parser.headings if level == 1 and text), "")
        facts["pages"].append({
            "url": page.url,
            "title": normalize_space(parser.title),
            "h1": normalize_space(h1),
            "description": normalize_space(parser.meta.get("description", ""))
            or normalize_space(parser.meta.get("og:description", "")),
        })
    return facts


def _page_label(page: Dict[str, Any]) -> str:
    label = _short_label(page.get("h1") or page.get("title") or "", 60)
    return label or (urlparse(page["url"]).path or "/")


def draft_llms_txt(facts: Dict[str, Any], start_url: str) -> str:
    """Черновик llms.txt из подтверждённых данных. Ничего не придумывает."""
    name = facts.get("site_name") or urlparse(start_url).netloc or start_url
    summary = facts.get("description") or facts.get("summary_fallback") or ""
    lines: List[str] = [f"# {_short_label(name, 90)}", ""]
    lines.append(f"> {_short_label(summary, 220)}" if summary else f"> {_short_label(name, 90)}")
    lines.append("")
    pages = facts.get("pages") or []
    if pages:
        lines.append("## Основное")
        lines.append("")
        seen: set = set()
        for page in pages:
            url = page["url"]
            if url in seen:
                continue
            seen.add(url)
            description = _short_label(page.get("description", ""), 100)
            suffix = f": {description}" if description else ""
            lines.append(f"- [{_page_label(page)}]({url}){suffix}")
        lines.append("")
    return "\n".join(lines)


def draft_jsonld(facts: Dict[str, Any], start_url: str) -> Dict[str, Any]:
    """Черновик JSON-LD только из подтверждённых полей (Organization + WebSite)."""
    base = start_url
    name = facts.get("site_name") or urlparse(start_url).netloc or start_url
    org: Dict[str, Any] = {
        "@type": "Organization",
        "@id": urljoin(base, "/#organization"),
        "name": name,
        "url": base,
    }
    description = facts.get("description") or facts.get("summary_fallback")
    if description:
        org["description"] = _short_label(description, 220)
    if facts.get("same_as"):
        org["sameAs"] = list(facts["same_as"])
    site: Dict[str, Any] = {
        "@type": "WebSite",
        "@id": urljoin(base, "/#website"),
        "name": name,
        "url": base,
        "publisher": {"@id": org["@id"]},
    }
    if facts.get("language"):
        site["inLanguage"] = facts["language"]
    return {"@context": "https://schema.org", "@graph": [org, site]}


def draft_jsonld_html(payload: Dict[str, Any]) -> str:
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    return (
        "<!-- ucoz-ai-readiness:start -->\n"
        "<script type=\"application/ld+json\">\n"
        f"{body}\n"
        "</script>\n"
        "<!-- ucoz-ai-readiness:end -->\n"
    )


def _robots_blocks(text: str) -> List[Tuple[str, Any]]:
    items: List[Tuple[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    for raw in (text or "").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        key, value = stripped.split(":", 1)
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if current is None or current["rules"]:
                current = {"agents": [], "rules": []}
                items.append(("group", current))
            current["agents"].append(value)
        elif key in ("allow", "disallow", "crawl-delay"):
            if current is None:
                current = {"agents": ["*"], "rules": []}
                items.append(("group", current))
            current["rules"].append((key, value))
        else:
            items.append(("extra", stripped))
    return items


def _render_robots(items: Sequence[Tuple[str, Any]]) -> str:
    chunks: List[str] = []
    for kind, value in items:
        if kind == "extra":
            chunks.append(str(value))
            continue
        lines = [f"User-agent: {agent}" for agent in value["agents"]]
        for directive, rule in value["rules"]:
            label = {"allow": "Allow", "disallow": "Disallow", "crawl-delay": "Crawl-delay"}.get(directive, directive)
            lines.append(f"{label}: {rule}")
        chunks.append("\n".join(lines))
    return "\n\n".join(chunks) + "\n"


def draft_robots_txt(current: str, start_url: str, sitemap_url: str = "") -> Dict[str, Any]:
    """Черновик robots.txt: снимает запрет корня для AI-ботов, сохраняя остальные правила."""
    items = _robots_blocks(current)
    ai_bots = {bot.lower() for bot in ALL_AI_BOTS}
    notes: List[str] = []
    changed = False

    for kind, block in items:
        if kind != "group":
            continue
        agents = block["agents"]
        is_wild = any(agent.strip() == "*" for agent in agents)
        has_ai = any(agent.lower() in ai_bots for agent in agents)
        if not (is_wild or has_ai):
            continue
        kept: List[Tuple[str, str]] = []
        for directive, rule in block["rules"]:
            if directive == "disallow" and rule == "/":
                notes.append("Снят запрет «Disallow: /» для группы «" + ", ".join(agents) + "».")
                changed = True
                continue
            kept.append((directive, rule))
        if has_ai and not any(d == "allow" and r == "/" for d, r in kept):
            kept.insert(0, ("allow", "/"))
            changed = True
        block["rules"] = kept

    if not any(kind == "extra" and str(value).lower().startswith("sitemap:") for kind, value in items):
        target = sitemap_url or urljoin(start_url, "/sitemap.xml")
        if target:
            items.append(("extra", f"Sitemap: {target}"))
            notes.append("Добавлена директива Sitemap.")
            changed = True

    return {
        "needs_change": changed,
        "text": _render_robots(items) if items else "",
        "notes": notes,
    }


def _missing_facts(facts: Dict[str, Any]) -> List[Dict[str, str]]:
    """Поля, которых нет в подтверждённых данных. Их нельзя выдумывать."""
    missing: List[Dict[str, str]] = []
    if not facts.get("description"):
        missing.append({
            "field": "Краткое описание сайта",
            "why": "Нужно для строки «> …» в llms.txt и поля description в JSON-LD.",
            "how": "Одно предложение о том, чем занимается сайт: возьмите из текста главной или спросите владельца.",
        })
    if not facts.get("same_as"):
        missing.append({
            "field": "Ссылки на соцсети (sameAs)",
            "why": "Помогают AI-системам связать сайт с реальными профилями.",
            "how": "Добавьте ссылки на подтверждённые профили компании на сайте — в черновик они попадут сами.",
        })
    for field, why, how in (
        ("Адрес (address)", "Нужен для типа LocalBusiness; без него честнее Organization.", "Страница контактов с физическим адресом — тогда LocalBusiness станет корректным."),
        ("Телефон (telephone)", "Контакт для карточек LocalBusiness/Organization.", "Только номер со страницы контактов — не из головы."),
        ("Часы работы (openingHoursSpecification)", "Агент сможет ответить «открыто ли сейчас».", "Добавьте на сайт страницу контактов с часами работы."),
        ("Диапазон цен (priceRange)", "Помогает в ответах о стоимости.", "Укажите цены или диапазон на сайте, если это уместно."),
    ):
        missing.append({"field": field, "why": why, "how": how})
    return missing


def _plan_actions(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    grouped: Dict[str, Dict[str, Any]] = {}
    for issue in report.get("issues", []):
        if issue["status"] == "pass":
            continue
        cid = issue["id"]
        entry = grouped.get(cid)
        if entry is None:
            entry = {
                "id": cid,
                "category": issue["category"],
                "category_label": CATEGORY_TITLES.get(issue["category"], issue["category"]),
                "priority": 1 if issue["status"] == "critical" else 2,
                "message": issue["message"],
                "pages": [],
                "details": [],
            }
            grouped[cid] = entry
        if issue["status"] == "critical":
            entry["priority"] = 1
        page = issue.get("page")
        if page and page not in entry["pages"]:
            entry["pages"].append(page)
        for message in (issue.get("details") or {}).get("messages") or []:
            if message not in entry["details"]:
                entry["details"].append(message)

    actions: List[Dict[str, Any]] = []
    for cid, entry in grouped.items():
        hint = ACTION_HINTS.get(cid)
        actions.append({
            **entry,
            "title": hint["title"] if hint else cid,
            "how": hint["how"] if hint else entry["message"],
            "where": hint["where"] if hint else "",
            "details": entry["details"][:5],
            "pages": entry["pages"][:8],
        })
    actions.sort(key=lambda a: (a["priority"], CATEGORY_ORDER.get(a["category"], 9), a["id"]))
    return actions


def build_plan(
    target: str,
    max_pages: int = DEFAULT_MAX_PAGES,
    timeout: float = DEFAULT_TIMEOUT,
) -> Dict[str, Any]:
    """Аудит + черновики llms.txt/JSON-LD/robots.txt из подтверждённых данных сайта."""
    fetcher, start_url = make_fetcher(target, timeout)
    report = audit_site(target, max_pages=max_pages, timeout=timeout, fetcher=fetcher, start_url=start_url)
    live_start = report.get("site_url") or start_url
    pages = crawl(fetcher, live_start, max_pages)
    facts = collect_site_facts(pages, live_start)

    llms_txt = draft_llms_txt(facts, live_start) if facts.get("pages") else ""
    llms_check = (
        check_llms_text(llms_txt, base_url=live_start, fetcher=fetcher, verify_links=True)
        if llms_txt else {"ok": False, "checks": [], "stats": {}, "links": []}
    )

    jsonld = draft_jsonld(facts, live_start)
    jsonld_html = draft_jsonld_html(jsonld)

    robots_result = fetcher.get(urljoin(live_start, "/robots.txt"))
    robots_current = robots_result.text() if robots_result.ok() else ""
    sitemap_url = ((report.get("entities") or {}).get("sitemap") or {}).get("url", "")
    robots = draft_robots_txt(robots_current, live_start, sitemap_url)

    return {
        "tool": TOOL_NAME,
        "version": TOOL_VERSION,
        "generated_at": now_utc_iso(),
        "url": target,
        "site_url": live_start,
        "score": int(report.get("score", 0)),
        "categories": report.get("categories", {}),
        "summary": report.get("summary", {}),
        "facts": facts,
        "drafts": {
            "llms_txt": llms_txt,
            "jsonld": jsonld,
            "jsonld_html": jsonld_html,
            "robots": robots,
        },
        "llms_check": {
            "ok": bool(llms_check.get("ok")),
            "stats": llms_check.get("stats") or {},
            "checks": llms_check.get("checks") or [],
        },
        "missing_facts": _missing_facts(facts),
        "actions": _plan_actions(report),
        "mcp_steps": list(PLAN_MCP_STEPS),
        "report": report,
        "disclaimer": DISCLAIMER,
    }


def render_plan_md(plan: Dict[str, Any]) -> str:
    facts = plan.get("facts", {})
    drafts = plan.get("drafts", {})
    lines: List[str] = [f"# План для {plan.get('site_url', '')}", ""]
    lines.append(f"**Оценка сейчас: {plan.get('score', 0)}/100** · критичных: "
                 f"{plan.get('summary', {}).get('critical', 0)} · предупреждений: "
                 f"{plan.get('summary', {}).get('warning', 0)}")
    lines.append("")
    actions = plan.get("actions") or []
    lines.append(f"## Что сделать ({len(actions)})")
    lines.append("")
    if not actions:
        lines.append("Блокирующих проблем нет — остаётся поддерживать состояние.")
    for index, action in enumerate(actions, 1):
        lines.append(f"{index}. **{action['title']}** ({action['category_label']}, "
                     f"{'критично' if action['priority'] == 1 else 'желательно'})")
        lines.append(f"   - {action['how']}")
        if action.get("where"):
            lines.append(f"   - Где: {action['where']}")
        for page in action.get("pages") or []:
            lines.append(f"   - Страница: `{page}`")
        lines.append(f"   - Найдено: {action['message']}")
    lines.append("")

    lines.append("## Черновик llms.txt")
    lines.append("")
    lines.append("```markdown")
    lines.append(drafts.get("llms_txt", "") or "— нет подтверждённых страниц —")
    lines.append("```")
    lines.append("")
    check = plan.get("llms_check") or {}
    lines.append("Валидация черновика (`validate-llms`): " + ("проходит." if check.get("ok") else "не проходит — см. шаги ниже."))
    lines.append("")

    lines.append("## Черновик JSON-LD")
    lines.append("")
    lines.append("```html")
    lines.append(drafts.get("jsonld_html", "").rstrip())
    lines.append("```")
    lines.append("")

    robots = drafts.get("robots") or {}
    lines.append("## robots.txt")
    lines.append("")
    if robots.get("needs_change"):
        lines.append("```text")
        lines.append((robots.get("text") or "").rstrip())
        lines.append("```")
        for note in robots.get("notes") or []:
            lines.append(f"- {note}")
    else:
        lines.append("Менять не нужно: AI-боты не заблокированы, sitemap указан.")
    lines.append("")

    missing = plan.get("missing_facts") or []
    lines.append("## Чего не хватает (не выдумываем)")
    lines.append("")
    if missing:
        lines.append("| Поле | Зачем | Как получить |")
        lines.append("|---|---|---|")
        for item in missing:
            lines.append(f"| {item['field']} | {item['why']} | {item['how']} |")
    else:
        lines.append("Все нужные поля подтверждены страницами сайта.")
    lines.append("")

    lines.append("## Шаги в uCoz MCP")
    lines.append("")
    for step in plan.get("mcp_steps") or []:
        lines.append(f"- {step}")
    lines.append("")
    lines.append(f"> {DISCLAIMER}")
    lines.append("")
    return "\n".join(lines)


def render_plan_html(plan: Dict[str, Any]) -> str:
    score = int(plan.get("score", 0))
    summary = plan.get("summary", {})
    facts = plan.get("facts", {})
    drafts = plan.get("drafts", {})
    actions = plan.get("actions") or []

    items_html: List[str] = []
    for index, action in enumerate(actions, 1):
        pages = ""
        shown = action.get("pages") or []
        if shown:
            rows = "".join(f"<li><code>{esc(page)}</code></li>" for page in shown[:3])
            if len(shown) > 3:
                rows += f'<li class="tag">и ещё {len(shown) - 3}</li>'
            pages = f'<ul class="notes">{rows}</ul>'
        details = ""
        if action.get("details"):
            details = '<ul class="notes">' + "".join(f"<li>{esc(m)}</li>" for m in action["details"]) + "</ul>"
        items_html.append(
            '<li><h3>'
            f'<span>{index}. {esc(action["title"])}</span>'
            f'{_status_pill("critical" if action["priority"] == 1 else "warning")}'
            f'<span class="tag">{esc(action["category_label"])}</span>'
            "</h3>"
            f'<p class="small">{esc(action["how"])}</p>'
            + (f'<p class="small muted">Где: {esc(action["where"])}</p>' if action.get("where") else "")
            + (f'<p class="small muted">Найдено: {esc(action["message"])}</p>')
            + details + pages
            + "</li>"
        )
    actions_block = (
        f'<section class="panel"><h2>Что сделать · {len(actions)}</h2>'
        + ('<ol class="actions">' + "".join(items_html) + "</ol>" if items_html
           else '<p class="muted">Блокирующих проблем нет.</p>')
        + "</section>"
    )

    check = plan.get("llms_check") or {}
    llms_block = (
        '<section class="panel"><h2>Черновик llms.txt</h2>'
        f'<pre>{esc(drafts.get("llms_txt") or "— нет подтверждённых страниц —")}</pre>'
        f'<p class="small muted" style="margin:12px 0 0">Валидация черновика: '
        f'{"проходит validate-llms." if check.get("ok") else "требует правки (см. шаги ниже)."}</p></section>'
    )

    jsonld_block = (
        '<section class="panel"><h2>Черновик JSON-LD</h2>'
        f'<pre>{esc((drafts.get("jsonld_html") or "").rstrip())}</pre>'
        '<p class="small muted" style="margin:12px 0 0">Только подтверждённые поля: '
        'адрес, телефон, цены и рейтинги не выдумывались.</p></section>'
    )

    robots = drafts.get("robots") or {}
    if robots.get("needs_change"):
        notes = "".join(f"<li>{esc(n)}</li>" for n in robots.get("notes") or [])
        robots_block = (
            '<section class="panel"><h2>Черновик robots.txt</h2>'
            f'<pre>{esc((robots.get("text") or "").rstrip())}</pre>'
            + (f'<ul class="notes">{notes}</ul>' if notes else "")
            + "</section>"
        )
    else:
        robots_block = (
            '<section class="panel"><h2>robots.txt</h2>'
            '<p class="muted" style="margin:0">Менять не нужно: AI-боты не заблокированы, sitemap указан.</p></section>'
        )

    missing = plan.get("missing_facts") or []
    missing_block = (
        '<section class="panel"><h2>Чего не хватает (не выдумываем)</h2>'
        + (('<table><tr><th>Поле</th><th>Зачем</th><th>Как получить</th></tr>'
            + "".join(f'<tr><td>{esc(m["field"])}</td><td>{esc(m["why"])}</td><td>{esc(m["how"])}</td></tr>'
                      for m in missing)
            + "</table>") if missing else '<p class="muted">Все нужные поля подтверждены страницами сайта.</p>')
        + "</section>"
    )

    steps_block = (
        '<section class="panel"><h2>Шаги в uCoz MCP</h2><ol class="notes" style="font-size:13.5px">'
        + "".join(f"<li>{esc(step)}</li>" for step in plan.get("mcp_steps") or [])
        + "</ol></section>"
    )

    body = f"""
<header class="top">
  <div>
    <div class="eyebrow">uCoz · AI Readiness</div>
    <h1>План исправлений</h1>
    <p class="sub">{esc(plan.get("site_url", ""))}</p>
  </div>
  <div class="stamp">{esc(str(plan.get("generated_at", ""))[:19].replace("T", " "))} UTC</div>
</header>

<section class="panel hero">
  <div class="ring {score_class(score)}" style="--pct:{score}">
    <div class="ring-in"><b>{score}</b><small>сейчас</small></div>
  </div>
  <div class="hero-facts">
    <div class="fact crit"><b>{summary.get("critical", 0)}</b><span>критичных</span></div>
    <div class="fact warnc"><b>{summary.get("warning", 0)}</b><span>предупреждений</span></div>
    <div class="fact okc"><b>{len(plan.get("facts", {}).get("pages") or [])}</b><span>страниц изучено</span></div>
    <div class="fact"><b>{len(actions)}</b><span>шагов в плане</span></div>
  </div>
</section>

{_category_cards(plan.get("categories", {}))}
{actions_block}
{llms_block}
{jsonld_block}
{robots_block}
{missing_block}
{steps_block}

<p class="footer">{esc(DISCLAIMER)} Черновики собраны только из текста страниц {esc(facts.get("site_name") or plan.get("site_url", ""))} — данные, которых нет на сайте, в них не попадают.</p>
"""
    return page_shell("AI Readiness Plan", body)


def print_plan(plan: Dict[str, Any]) -> None:
    print(f"План для: {plan.get('site_url')}")
    print(f"Оценка сейчас: {plan['score']}/100 · критичных: {plan['summary'].get('critical', 0)} · "
          f"предупреждений: {plan['summary'].get('warning', 0)}")
    facts = plan.get("facts") or {}
    if facts.get("site_name"):
        print(f"Название: {facts['site_name']} (источник: {facts['site_name_source']})")
    check = plan.get("llms_check") or {}
    print(f"llms.txt: черновик {check.get('stats', {}).get('links', 0)} ссылок, "
          f"{'валиден' if check.get('ok') else 'требует правки'}")
    robots = (plan.get("drafts") or {}).get("robots") or {}
    print(f"robots.txt: {'нужны правки' if robots.get('needs_change') else 'менять не нужно'}")
    actions = plan.get("actions") or []
    print(f"Шагов в плане: {len(actions)}")
    for index, action in enumerate(actions[:6], 1):
        mark = "!" if action["priority"] == 1 else "·"
        print(f"  {mark} {index}. {action['title']} — {action['where']}")
    if len(actions) > 6:
        print(f"  … и ещё {len(actions) - 6} в отчёте.")


# ---------------------------------------------------------------------------
# Консольный вывод
# ---------------------------------------------------------------------------


def print_audit_summary(report: Dict[str, Any]) -> None:
    print(f"Аудит: {report.get('site_url') or report.get('url')}")
    print(f"AI Readiness Score: {report['score']}/100")
    for category in report["categories"].values():
        print(f"  {category['label']:<28} {category['score']:>3}/{category['max']}")
    summary = report["summary"]
    print(f"Критичных: {summary['critical']} · предупреждений: {summary['warning']} · пройдено: {summary['pass']}")
    critical = [i for i in report["issues"] if i["status"] == "critical"][:5]
    if critical:
        print("Главное:")
        for issue in critical:
            print(f"  - [{issue['id']}] {issue['message']}")


def print_llms_report(report: Dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    print(f"llms.txt — {'OK' if report.get('ok') else 'НУЖНО ИСПРАВИТЬ'}")
    print(f"Источник: {report.get('source')}")
    if report.get("error"):
        print(f"Ошибка: {report['error']}")
    for check in report.get("checks", []):
        mark = {"pass": "[ok]  ", "warning": "[warn]", "critical": "[fail]"}.get(check["level"], "[?]   ")
        print(f"  {mark} {check['message']}")
    stats = report.get("stats") or {}
    if stats:
        print(f"Ссылок: {stats.get('links', 0)} · секций: {stats.get('sections', 0)} · символов: {stats.get('chars', 0)}")
    for link in report.get("links", []):
        if link.get("ok") is False:
            print(f"  битая ссылка: {link.get('url')} (HTTP {link.get('status')})")


def print_jsonld_report(report: Dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    print(f"JSON-LD — {'OK' if report.get('ok') else 'НУЖНО ИСПРАВИТЬ'}")
    print(f"Источник: {report.get('source')}")
    if report.get("error"):
        print(f"Ошибка: {report['error']}")
    print(f"Блоков: {report.get('blocks', 0)} · узлов: {report.get('nodes', 0)} · типы: "
          f"{', '.join(report.get('types') or []) or '—'}")
    for issue in report.get("issues", []):
        mark = {"warning": "[warn]", "critical": "[fail]"}.get(issue["level"], "[?]   ")
        field = f" ({issue['field']})" if issue.get("field") else ""
        print(f"  {mark} {issue['message']}{field}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def cmd_audit(args: argparse.Namespace) -> int:
    fetcher, start_url = make_fetcher(args.url, args.timeout)
    report = audit_site(
        args.url,
        max_pages=max(1, args.max_pages),
        timeout=args.timeout,
        fetcher=fetcher,
        start_url=start_url,
    )
    if args.out:
        write_json_file(args.out, report)
    if args.md:
        write_text_file(args.md, render_audit_md(report))
    if args.html:
        write_text_file(args.html, render_audit_html(report))
    if not args.quiet:
        print_audit_summary(report)
        if args.out:
            print(f"JSON: {args.out}")
        if args.md:
            print(f"Markdown: {args.md}")
        if args.html:
            print(f"HTML: {args.html}")
    if args.fail_under is not None and report["score"] < args.fail_under:
        return 2
    return 0


def cmd_validate_llms(args: argparse.Namespace) -> int:
    report = validate_llms_source(args.source, args.timeout, site_dir=args.site_dir)
    print_llms_report(report, args.json)
    return 0 if report.get("ok") else 1


def cmd_validate_jsonld(args: argparse.Namespace) -> int:
    report = validate_jsonld_source(args.source, args.timeout)
    print_jsonld_report(report, args.json)
    return 0 if report.get("ok") else 1


def cmd_plan(args: argparse.Namespace) -> int:
    plan = build_plan(args.url, max_pages=max(1, args.max_pages), timeout=args.timeout)
    drafts = plan["drafts"]
    if args.out:
        write_json_file(args.out, plan)
    if args.md:
        write_text_file(args.md, render_plan_md(plan))
    if args.html:
        write_text_file(args.html, render_plan_html(plan))
    if args.llms and drafts["llms_txt"]:
        write_text_file(args.llms, drafts["llms_txt"])
    if args.jsonld and drafts["jsonld"] is not None:
        write_json_file(args.jsonld, drafts["jsonld"])
    if not args.quiet:
        print_plan(plan)
        if args.out:
            print(f"JSON: {args.out}")
        if args.md:
            print(f"Markdown: {args.md}")
        if args.html:
            print(f"HTML: {args.html}")
        if args.llms:
            print(f"Черновик llms.txt: {args.llms}" if drafts["llms_txt"] else "Черновик llms.txt не построен.")
        if args.jsonld:
            print(f"Черновик JSON-LD: {args.jsonld}" if drafts["jsonld"] is not None else "Черновик JSON-LD не построен: нет названия сайта.")
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    try:
        before = json.loads(Path(args.before).read_text(encoding="utf-8"))
        after = json.loads(Path(args.after).read_text(encoding="utf-8"))
    except OSError as exc:
        print(f"Не удалось прочитать отчёт: {exc}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as exc:
        print(f"Отчёт не является корректным JSON: {exc}", file=sys.stderr)
        return 2
    diff = build_diff(before, after)
    if args.md:
        write_text_file(args.md, render_diff_md(diff))
    if args.html:
        write_text_file(args.html, render_diff_html(diff))
    if not args.quiet:
        print(f"Before → After: {diff['before']['score']} → {diff['after']['score']} "
              f"({'+' if diff['delta'] > 0 else ''}{diff['delta']})")
        print(f"Закрыто: {len(diff['resolved'])} · осталось: {len(diff['remaining'])} · новых: {len(diff['new'])}")
        if args.md:
            print(f"Markdown: {args.md}")
        if args.html:
            print(f"HTML: {args.html}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ai_readiness_audit.py",
        description="Аудитор готовности сайта к AI-поиску (uCoz AI Readiness). Только stdlib Python 3.",
    )
    parser.add_argument("--version", action="version", version=f"{TOOL_NAME} {TOOL_VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    audit = sub.add_parser("audit", help="Полный аудит сайта или локальной папки")
    audit.add_argument("url", help="URL сайта (http/https) или локальная папка с фикстурой")
    audit.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES, help="Сколько страниц обходить (по умолчанию 12)")
    audit.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="Таймаут запроса, секунды")
    audit.add_argument("--out", help="Куда сохранить JSON-отчёт")
    audit.add_argument("--md", help="Куда сохранить Markdown-отчёт")
    audit.add_argument("--html", help="Куда сохранить HTML-отчёт")
    audit.add_argument("--fail-under", type=int, default=None, help="Код возврата 2, если скор ниже порога")
    audit.add_argument("--quiet", action="store_true", help="Не печатать сводку в консоль")
    audit.set_defaults(func=cmd_audit)

    llms = sub.add_parser("validate-llms", help="Валидация llms.txt перед загрузкой")
    llms.add_argument("source", help="Путь к файлу или URL llms.txt")
    llms.add_argument("--site-dir", default=None, help="Локальная папка сайта, чтобы проверять ссылки")
    llms.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    llms.add_argument("--json", action="store_true", help="Печать отчёта в JSON")
    llms.set_defaults(func=cmd_validate_llms)

    jsonld = sub.add_parser("validate-jsonld", help="Валидация JSON-LD (файл .json, HTML или URL)")
    jsonld.add_argument("source", help="Путь к .json/.html или URL страницы")
    jsonld.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    jsonld.add_argument("--json", action="store_true", help="Печать отчёта в JSON")
    jsonld.set_defaults(func=cmd_validate_jsonld)

    plan = sub.add_parser("plan", help="План исправлений и черновики llms.txt/JSON-LD по ссылке (сайт не меняется)")
    plan.add_argument("url", help="URL сайта (http/https) или локальная папка с фикстурой")
    plan.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES, help="Сколько страниц обходить (по умолчанию 12)")
    plan.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="Таймаут запроса, секунды")
    plan.add_argument("--out", help="Куда сохранить план в JSON")
    plan.add_argument("--md", help="Куда сохранить план в Markdown")
    plan.add_argument("--html", help="Куда сохранить план в HTML")
    plan.add_argument("--llms", help="Куда сохранить черновик llms.txt (локальный файл)")
    plan.add_argument("--jsonld", help="Куда сохранить черновик JSON-LD (локальный .json)")
    plan.add_argument("--quiet", action="store_true", help="Не печатать сводку в консоль")
    plan.set_defaults(func=cmd_plan)

    diff = sub.add_parser("diff", help="Сравнение двух JSON-отчётов «Было → Стало»")
    diff.add_argument("before", help="JSON-отчёт «до»")
    diff.add_argument("after", help="JSON-отчёт «после»")
    diff.add_argument("--md", help="Куда сохранить Markdown-diff")
    diff.add_argument("--html", help="Куда сохранить HTML-презентацию")
    diff.add_argument("--quiet", action="store_true")
    diff.set_defaults(func=cmd_diff)

    return parser


def _configure_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    _configure_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
