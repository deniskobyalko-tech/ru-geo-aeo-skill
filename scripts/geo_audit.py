#!/usr/bin/env python3
"""Live-URL and static-HTML AEO/GEO readiness auditor (Python 3.10+ stdlib-only).

Audits automated on-site readiness across three blocks (75 points max) and prepares
the handoff for Block 4 (External GEO & ORM, 25 points, manual/agent protocol):

  1. Access, AI Crawlers & SSR (25 pts)
  2. AEO Extractability & Content Structure (25 pts)
  3. Entity Clarity, Schema C.L.E.A.N. & E-E-A-T (25 pts)
  4. External GEO, Citations & ORM (25 pts — MANUAL_REQUIRED)

Usage:
    python scripts/geo_audit.py https://example.ru
    python scripts/geo_audit.py https://example.ru --pages /pricing /faq /about --json
    python scripts/geo_audit.py --urls-file urls.txt --json-out report.json
    python scripts/geo_audit.py ./out --thin-words 250

Exit codes:
    0 = no CRITICAL or HIGH findings
    1 = CRITICAL or HIGH findings detected
    2 = invalid arguments or target completely unreachable
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import html
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

# Bot groups strictly separated by operational role (discovery != user fetch != training).
BOT_CLASSES: dict[str, dict[str, str]] = {
    "search_classic": {
        "Googlebot": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
        "YandexBot": "Mozilla/5.0 (compatible; YandexBot/3.0; +http://yandex.com/bots)",
        "Bingbot": "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
    },
    "ai_search": {
        "OAI-SearchBot": "Mozilla/5.0 (compatible; OAI-SearchBot/1.0; +https://openai.com/searchbot)",
        "PerplexityBot": "Mozilla/5.0 (compatible; PerplexityBot/1.0; +https://perplexity.ai/perplexitybot)",
        "Claude-SearchBot": "Mozilla/5.0 (compatible; Claude-SearchBot/1.0; +https://www.anthropic.com/)",
        "YandexAdditional": "Mozilla/5.0 (compatible; YandexAdditional/1.0; +http://yandex.com/bots)",
    },
    "ai_user": {
        "ChatGPT-User": "Mozilla/5.0 (compatible; ChatGPT-User/1.0; +https://openai.com/bot)",
        "Perplexity-User": "Mozilla/5.0 (compatible; Perplexity-User/1.0; +https://perplexity.ai/perplexity-user)",
        "Claude-User": "Mozilla/5.0 (compatible; Claude-User/1.0; +https://www.anthropic.com/)",
    },
    "ai_training": {
        "GPTBot": "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; GPTBot/1.2; +https://openai.com/gptbot",
        "ClaudeBot": "Mozilla/5.0 (compatible; ClaudeBot/1.0; +claudebot@anthropic.com)",
        "Google-Extended": "Google-Extended",
    },
}

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

PROBE_BOTS: tuple[tuple[str, str, str], ...] = (
    ("Browser", "browser", BROWSER_UA),
    ("Googlebot", "search_classic", BOT_CLASSES["search_classic"]["Googlebot"]),
    ("YandexBot", "search_classic", BOT_CLASSES["search_classic"]["YandexBot"]),
    ("OAI-SearchBot", "ai_search", BOT_CLASSES["ai_search"]["OAI-SearchBot"]),
    ("ChatGPT-User", "ai_user", BOT_CLASSES["ai_user"]["ChatGPT-User"]),
    ("PerplexityBot", "ai_search", BOT_CLASSES["ai_search"]["PerplexityBot"]),
    ("Claude-SearchBot", "ai_search", BOT_CLASSES["ai_search"]["Claude-SearchBot"]),
    ("YandexAdditional", "ai_search", BOT_CLASSES["ai_search"]["YandexAdditional"]),
    ("GPTBot", "ai_training", BOT_CLASSES["ai_training"]["GPTBot"]),
    ("ClaudeBot", "ai_training", BOT_CLASSES["ai_training"]["ClaudeBot"]),
)

WORD_RE = re.compile(r"[А-Яа-яЁёA-Za-z0-9]{2,}")
NUMBER_FACT_RE = re.compile(
    r"(?i)(?:\b\d[\d\s.,]{0,12}\s*(?:₽|руб\.?|р\.|%|дн(?:я|ей)?|час(?:а|ов)?|мин(?:ут)?|мес(?:яц[а-я]*)?|год(?:а|ов)?|лет|шт\.?|кг|м2|м²|млн|тыс\.?|ms|мс|с\b|SLA|USD|\$|€))"
)
CAVEAT_RE = re.compile(
    r"(?i)(?:ограничени[яей]|оговорк[аи]|исключени[яей]|не подходит|зависит от|"
    r"условия актуальны|актуально на|при условии|кроме|за исключением|не включает|лимит[а-я]*)"
)
AUTHOR_RE = re.compile(
    r"(?i)(?:автор|эксперт|редактор|проверил|обновил|руководитель|врач|юрист|аналитик|стаж|опыт\s+\d)"
)
PRICE_RE = re.compile(
    r"(?i)(?:\d[\d\s.,]{1,10}\s*(?:₽|руб|р\.|RUB)|тариф[а-я]*|стоимость|прайс|цена\s+от)"
)
LEGAL_RE = re.compile(
    r"(?i)(?:\bИНН\s*:?\s*\d{10,12}\b|\bОГРН(?:ИП)?\s*:?\s*\d{13,15}\b|"
    r"\b(?:ООО|АО|ПАО|ЗАО)\s*[«\"„]|(?:\bИП\s+[А-ЯЁ][а-яё]+\s+[А-ЯЁ]))"
)
CONTACT_RE = re.compile(
    r"(?i)(?:\+7[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}|8[\s(-]*800|[\w.+-]+@[\w-]+\.[\w.-]+)"
)
PRIVACY_RE = re.compile(
    r"(?i)(?:privacy|politika|конфиденциальност|персональных данных|152-фз)"
)
DATE_ISO_RE = re.compile(r"\b(20\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b")
DATE_RU_RE = re.compile(r"\b(0?[1-9]|[12]\d|3[01])\.(0?[1-9]|1[0-2])\.(20\d{2})\b")
DATE_YEAR_CTX_RE = re.compile(
    r"(?i)(?:обновлено|опубликовано|актуально на|редакция от|updated|published)[^.\n]{0,30}\b(20\d{2})\b"
)
SPA_SHELL_RE = re.compile(
    r'(?i)<div[^>]+id=["\'](?:root|app|__next|__nuxt)["\'][^>]*>\s*</div>'
)
JS_REQUIRED_RE = re.compile(
    r"(?i)(?:enable javascript|включите javascript|you need to enable javascript|requires javascript)"
)

EXTERNAL_PLATFORMS = (
    "yandex.ru/maps",
    "yandex.ru/sprav",
    "2gis.ru",
    "vc.ru",
    "dzen.ru",
    "habr.com",
    "youtube.com",
    "youtu.be",
    "vk.com",
    "t.me",
    "telegram.me",
    "dtf.ru",
    "t-j.ru",
    "zoon.ru",
    "otzovik.com",
    "irecommend.ru",
    "prodoctorov.ru",
    "flamp.ru",
    "wikipedia.org",
    "wikidata.org",
    "g2.com",
    "capterra.com",
    "trustpilot.com",
    "reddit.com",
    "linkedin.com",
    "github.com",
    "tadviser.ru",
)


def _strip_tags_text(raw: str) -> str:
    cleaned = re.sub(r"(?is)<(script|style|noscript|svg|template)[^>]*>.*?</\1>", " ", raw)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    return " ".join(html.unescape(cleaned).split())


def _extract_year_from_str(val: str) -> int | None:
    m_iso = DATE_ISO_RE.search(val)
    if m_iso:
        return int(m_iso.group(1))
    m_ru = DATE_RU_RE.search(val)
    if m_ru:
        return int(m_ru.group(3))
    m_y = re.search(r"\b(20\d{2})\b", val)
    if m_y:
        return int(m_y.group(1))
    return None


class _PageDOMParser(HTMLParser):
    """Single-pass HTML parser extracting AEO, SSR, FAQ, Schema, and semantic metrics."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.in_title = False
        self.meta_description: str | None = None
        self.meta_robots: list[str] = []
        self.canonical: str | None = None
        self.jsonld_blocks: list[str] = []
        self.in_jsonld = False
        self._jsonld_buf: list[str] = []

        self.skip_depth = 0
        self.script_count = 0
        self.landmarks: set[str] = set()
        self.time_datetimes: list[str] = []

        self.headings: list[tuple[str, str]] = []
        self._cur_heading_tag: str | None = None
        self._cur_heading_buf: list[str] = []

        self.paragraphs: list[str] = []
        self._in_p = False
        self._p_buf: list[str] = []
        self._seen_h1 = False
        self.lead_paragraphs_after_h1: list[str] = []

        # Section tracking by H2 for Scissor Test
        self.h2_sections: list[dict[str, Any]] = []
        self._cur_h2_words = 0
        self._in_h2_section = False

        self.table_count = 0
        self.list_count = 0
        self.details_count = 0
        self.accordion_attr_count = 0
        self.summary_texts: list[str] = []
        self._in_summary = False
        self._summary_buf: list[str] = []

        # FAQ container tracking
        self._faq_depth = 0
        self._in_faq_h2 = False
        self.faq_headings: list[str] = []
        self.faq_links: list[str] = []

        self.links: list[str] = []
        self.img_total = 0
        self.img_missing_alt = 0
        self.img_nonempty_alt = 0
        self.visible_chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attrs = {k.lower(): (v or "") for k, v in attrs_list}

        if t == "script":
            self.script_count += 1
            if attrs.get("type", "").lower().startswith("application/ld+json"):
                self.in_jsonld = True
                self._jsonld_buf = []
            self.skip_depth += 1
            return

        if t in ("style", "noscript", "svg", "template"):
            self.skip_depth += 1
            return

        if self.skip_depth > 0:
            return

        if t == "title":
            self.in_title = True
        elif t == "meta":
            name = attrs.get("name", "").lower()
            content = attrs.get("content", "").strip()
            if name == "description" and content and self.meta_description is None:
                self.meta_description = content
            elif name in ("robots", "googlebot", "yandex", "bingbot", "gptbot", "oai-searchbot"):
                if content:
                    self.meta_robots.append(f"{name}:{content.lower()}")
        elif t == "link":
            rels = {r.lower() for r in attrs.get("rel", "").split()}
            if "canonical" in rels and attrs.get("href"):
                self.canonical = attrs["href"].strip()
        elif t in ("main", "article", "nav", "header", "footer", "time"):
            self.landmarks.add(t)
            if t == "time" and attrs.get("datetime"):
                self.time_datetimes.append(attrs["datetime"].strip())
        elif t == "table":
            self.table_count += 1
        elif t in ("ul", "ol"):
            self.list_count += 1
        elif t == "details":
            self.details_count += 1
        elif t == "summary":
            self._in_summary = True
            self._summary_buf = []
        elif t == "img":
            self.img_total += 1
            if "alt" not in attrs:
                self.img_missing_alt += 1
            elif attrs["alt"].strip():
                self.img_nonempty_alt += 1
        elif t == "a":
            href = attrs.get("href", "").strip()
            if href:
                self.links.append(href)
                if (self._faq_depth > 0 or self._in_faq_h2) and not href.startswith(
                    ("#", "mailto:", "tel:", "javascript:")
                ):
                    self.faq_links.append(href)

        # Detect accordion JS attributes outside native details
        cls_id = f"{attrs.get('class', '')} {attrs.get('id', '')}".lower()
        if "aria-expanded" in attrs or "accordion" in cls_id or "spoiler" in cls_id:
            if t in ("button", "div", "section", "li", "dt"):
                self.accordion_attr_count += 1

        # Track FAQ containers by class/id
        if t in ("section", "div", "dl") and ("faq" in cls_id or "question" in cls_id):
            self._faq_depth += 1
        elif self._faq_depth > 0 and t in ("section", "div", "dl"):
            self._faq_depth += 1

        if t in ("h1", "h2", "h3", "h4"):
            if t == "h2":
                if self._in_h2_section and self.h2_sections:
                    self.h2_sections[-1]["words"] = self._cur_h2_words
                self._in_h2_section = True
                self._cur_h2_words = 0
                self._in_faq_h2 = False
            self._cur_heading_tag = t
            self._cur_heading_buf = []
        elif t == "p":
            self._in_p = True
            self._p_buf = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "script":
            if self.in_jsonld:
                self.jsonld_blocks.append("".join(self._jsonld_buf))
                self.in_jsonld = False
                self._jsonld_buf = []
            if self.skip_depth > 0:
                self.skip_depth -= 1
            return

        if t in ("style", "noscript", "svg", "template"):
            if self.skip_depth > 0:
                self.skip_depth -= 1
            return

        if self.skip_depth > 0:
            return

        if t == "title":
            self.in_title = False
        elif t == "summary" and self._in_summary:
            text = " ".join("".join(self._summary_buf).split())
            if text:
                self.summary_texts.append(text)
            self._in_summary = False
        elif t in ("section", "div", "dl") and self._faq_depth > 0:
            self._faq_depth -= 1
        elif t == self._cur_heading_tag:
            text = " ".join("".join(self._cur_heading_buf).split())
            if text:
                self.headings.append((t, text))
                if t == "h1":
                    self._seen_h1 = True
                elif t == "h2":
                    self.h2_sections.append({"heading": text, "words": 0})
                    if re.search(r"(?i)(faq|частые вопросы|вопросы и ответы|вопрос)", text):
                        self._in_faq_h2 = True
                if (self._faq_depth > 0 or self._in_faq_h2) and t in ("h3", "h4"):
                    self.faq_headings.append(text)
            self._cur_heading_tag = None
            self._cur_heading_buf = []
        elif t == "p" and self._in_p:
            text = " ".join("".join(self._p_buf).split())
            if text:
                self.paragraphs.append(text)
                if self._seen_h1 and len(self.lead_paragraphs_after_h1) < 2 and len(WORD_RE.findall(text)) >= 12:
                    self.lead_paragraphs_after_h1.append(text)
            self._in_p = False
            self._p_buf = []

    def handle_data(self, data: str) -> None:
        if self.in_jsonld:
            self._jsonld_buf.append(data)
            return
        if self.skip_depth > 0:
            return
        if self.in_title:
            self.title_parts.append(data)
            return
        if self._in_summary:
            self._summary_buf.append(data)
        if self._cur_heading_tag:
            self._cur_heading_buf.append(data)
        if self._in_p:
            self._p_buf.append(data)
        self.visible_chunks.append(data)
        if self._in_h2_section and not self._cur_heading_tag:
            self._cur_h2_words += len(WORD_RE.findall(data))

    def finalize(self) -> None:
        if self._in_h2_section and self.h2_sections:
            self.h2_sections[-1]["words"] = self._cur_h2_words


def analyze_robots_txt(robots_text: str, path: str = "/") -> dict[str, Any]:
    """RFC 9309-aware robots.txt evaluation split by the 4 crawler classes."""
    groups: list[tuple[list[str], list[tuple[str, str]]]] = []
    current_agents: list[str] = []
    current_rules: list[tuple[str, str]] = []
    sitemaps: list[str] = []
    saw_rule = False

    for raw_line in robots_text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key == "sitemap" and value:
            sitemaps.append(value)
        elif key == "user-agent":
            if saw_rule and current_agents:
                groups.append((current_agents, current_rules))
                current_agents = []
                current_rules = []
                saw_rule = False
            current_agents.append(value.lower())
        elif key in ("allow", "disallow"):
            saw_rule = True
            current_rules.append((key, value))

    if current_agents:
        groups.append((current_agents, current_rules))

    def is_allowed(bot_name: str) -> bool:
        target = bot_name.lower()
        exact_rules: list[tuple[str, str]] = []
        wild_rules: list[tuple[str, str]] = []
        for agents, rules in groups:
            if target in agents:
                exact_rules.extend(rules)
            elif "*" in agents:
                wild_rules.extend(rules)

        active = exact_rules if exact_rules else wild_rules
        if not active:
            return True

        best_len = -1
        best_allow = True
        for directive, pattern in active:
            if pattern == "":
                # Empty Disallow means allow all; empty Allow is ignored.
                if directive == "disallow" and best_len < 0:
                    best_len = 0
                    best_allow = True
                continue
            regex = re.escape(pattern).replace(r"\*", ".*")
            if regex.endswith(r"\$"):
                regex = regex[:-2] + "$"
            if re.match(regex, path):
                plen = len(pattern)
                if plen > best_len or (plen == best_len and directive == "allow"):
                    best_len = plen
                    best_allow = directive == "allow"
        return best_allow

    result: dict[str, Any] = {"sitemaps": sitemaps}
    for cls_name, bots in BOT_CLASSES.items():
        result[cls_name] = {bot: is_allowed(bot) for bot in bots}
    return result


def _walk_jsonld(node: Any, types: list[str], ids: set[str], id_refs: set[str],
                 same_as: list[str], dates: dict[str, list[str]], faq_questions: list[str]) -> None:
    if isinstance(node, list):
        for item in node:
            _walk_jsonld(item, types, ids, id_refs, same_as, dates, faq_questions)
        return
    if not isinstance(node, dict):
        return

    raw_type = node.get("@type")
    if isinstance(raw_type, list):
        for t in raw_type:
            types.append(str(t))
    elif isinstance(raw_type, str):
        types.append(raw_type)

    node_id = node.get("@id")
    if isinstance(node_id, str) and node_id.strip():
        if len(node.keys()) == 1:
            id_refs.add(node_id.strip())
        else:
            ids.add(node_id.strip())

    raw_same = node.get("sameAs")
    if isinstance(raw_same, str) and raw_same.strip():
        same_as.append(raw_same.strip())
    elif isinstance(raw_same, list):
        for s in raw_same:
            if isinstance(s, str) and s.strip():
                same_as.append(s.strip())

    for df in ("datePublished", "dateModified"):
        dv = node.get(df)
        if isinstance(dv, str) and dv.strip():
            dates[df].append(dv.strip())

    if (isinstance(raw_type, str) and raw_type == "Question") or (
        isinstance(raw_type, list) and "Question" in raw_type
    ):
        qname = node.get("name")
        if isinstance(qname, str) and qname.strip():
            faq_questions.append(qname.strip())

    for key, value in node.items():
        if key in ("@type", "@id", "sameAs", "datePublished", "dateModified"):
            continue
        _walk_jsonld(value, types, ids, id_refs, same_as, dates, faq_questions)


def _make_finding(
    code: str,
    severity: str,
    block: str,
    url: str,
    summary: str,
    impact: str,
    fix: str,
    acceptance_check: str,
) -> dict[str, str]:
    return {
        "code": code,
        "severity": severity,
        "block": block,
        "url": url,
        "summary": summary,
        "impact": impact,
        "fix": fix,
        "acceptance_check": acceptance_check,
    }


def analyze_html(
    source: str,
    url: str,
    headers: dict[str, str] | None = None,
    reference_year: int | None = None,
    thin_words: int = 250,
) -> dict[str, Any]:
    """Analyze a single HTML page for SSR, AEO extractability, and Entity/E-E-A-T."""
    ref_year = reference_year or dt.datetime.now().year
    hdrs = {k.lower(): v for k, v in (headers or {}).items()}

    parser = _PageDOMParser()
    parser.feed(source)
    parser.finalize()

    title = " ".join("".join(parser.title_parts).split()).strip() or None
    visible_text = " ".join(" ".join(parser.visible_chunks).split())
    words = len(WORD_RE.findall(visible_text))
    html_bytes = len(source.encode("utf-8", errors="ignore"))

    # Directives
    x_robots = hdrs.get("x-robots-tag", "").lower()
    robots_combined = " ".join(parser.meta_robots + ([x_robots] if x_robots else []))
    has_noindex = "noindex" in robots_combined
    has_nosnippet = "nosnippet" in robots_combined or "max-snippet:0" in robots_combined
    has_noai = "noai" in robots_combined or "noimageai" in robots_combined

    # SSR check
    spa_shell_tag = bool(SPA_SHELL_RE.search(source))
    js_notice = bool(JS_REQUIRED_RE.search(source))
    is_empty_shell = (words < 50 and (spa_shell_tag or js_notice or parser.script_count >= 2))

    # Headings & lead
    h1_list = [text for tag, text in parser.headings if tag == "h1"]
    h2_list = [text for tag, text in parser.headings if tag == "h2"]
    h1_count = len(h1_list)

    lead_text = parser.lead_paragraphs_after_h1[0] if parser.lead_paragraphs_after_h1 else (
        parser.paragraphs[0] if parser.paragraphs else ""
    )
    lead_words = len(WORD_RE.findall(lead_text))
    has_direct_lead = 25 <= lead_words <= 95 and not is_empty_shell

    # H2 Scissor Test stats
    h2_word_counts = [s["words"] for s in parser.h2_sections]
    h2_question_count = sum(1 for h in h2_list if "?" in h or re.match(r"(?i)^(как|что|почему|сколько|где|когда|какой|какие|зачем)\b", h))
    autonomous_h2 = sum(1 for w in h2_word_counts if 60 <= w <= 500)

    # Factual density & caveats
    numeric_facts = len(NUMBER_FACT_RE.findall(visible_text))
    has_caveats = bool(CAVEAT_RE.search(visible_text))

    # Schema / JSON-LD parsing
    ld_types: list[str] = []
    ld_ids: set[str] = set()
    ld_id_refs: set[str] = set()
    same_as: list[str] = []
    ld_dates: dict[str, list[str]] = {"datePublished": [], "dateModified": []}
    ld_faq_questions: list[str] = []
    parse_errors = 0

    for blob in parser.jsonld_blocks:
        try:
            data = json.loads(html.unescape(blob))
        except (json.JSONDecodeError, ValueError):
            parse_errors += 1
            continue
        _walk_jsonld(data, ld_types, ld_ids, ld_id_refs, same_as, ld_dates, ld_faq_questions)

    # FAQ detection
    question_headings = [
        text for tag, text in parser.headings
        if tag in ("h2", "h3", "h4") and "?" in text
    ]
    faq_count = max(len(parser.faq_headings), len(ld_faq_questions), len(parser.summary_texts), len(question_headings))
    accordion_count = parser.details_count + parser.accordion_attr_count
    faq_internal_links = len(set(parser.faq_links))

    # Dates & freshness
    detected_years: list[int] = []
    for d in ld_dates["dateModified"] + ld_dates["datePublished"] + parser.time_datetimes:
        yr = _extract_year_from_str(d)
        if yr:
            detected_years.append(yr)
    for m in DATE_RU_RE.findall(visible_text):
        detected_years.append(int(m[2]))
    for m in DATE_YEAR_CTX_RE.findall(visible_text):
        detected_years.append(int(m))

    newest_year = max(detected_years) if detected_years else None
    has_visible_date = bool(parser.time_datetimes or DATE_RU_RE.search(visible_text) or DATE_YEAR_CTX_RE.search(visible_text))
    has_jsonld_date = bool(ld_dates["dateModified"] or ld_dates["datePublished"])
    has_fresh_date = newest_year is not None and (ref_year - newest_year) <= 1
    is_stale_date = newest_year is not None and (ref_year - newest_year) >= 2

    # Entity / E-E-A-T / RU Commercial signals
    ld_type_set = set(ld_types)
    has_org_schema = bool(ld_type_set & {"Organization", "LocalBusiness", "Corporation", "MedicalOrganization", "OnlineStore"})
    has_content_schema = bool(
        ld_type_set & {"Article", "BlogPosting", "NewsArticle", "Product", "Service", "SoftwareApplication", "Offer", "FAQPage"}
    )
    has_breadcrumb_schema = "BreadcrumbList" in ld_type_set
    has_id_graph = len(ld_ids) >= 2 and len(ld_id_refs) >= 1

    has_author = ("Person" in ld_type_set) or bool(AUTHOR_RE.search(visible_text))
    has_prices = bool(PRICE_RE.search(visible_text)) or ("Offer" in ld_type_set)
    has_legal = bool(LEGAL_RE.search(visible_text))
    has_contacts = bool(CONTACT_RE.search(visible_text))
    has_privacy = any(PRIVACY_RE.search(link) for link in parser.links) or bool(PRIVACY_RE.search(visible_text))
    commercial_hits = sum([has_prices, has_legal, has_contacts, has_privacy])
    has_ru_commercial = commercial_hits >= 3

    # External entity links detected on-page (handoff for Block 4)
    external_profiles: set[str] = set()
    for link in list(same_as) + parser.links:
        low = link.lower()
        for plat in EXTERNAL_PLATFORMS:
            if plat in low:
                external_profiles.add(link)
                break

    # Findings list
    findings: list[dict[str, str]] = []

    if is_empty_shell:
        findings.append(_make_finding(
            code="SSR_EMPTY_SHELL",
            severity="CRITICAL",
            block="access",
            url=url,
            summary=f"В исходном HTML всего {words} слов — страница похожа на пустую JS-оболочку (CSR).",
            impact="Большинство AI-краулеров и RAG-ботов не выполняют JavaScript и видят пустую страницу.",
            fix="Перевести страницу на SSR/SSG или серверный пререндеринг: H1, текст, цены, таблицы и FAQ должны быть в исходном HTML.",
            acceptance_check="curl -s <URL> без JS содержит полный H1, основной текст (>200 слов), цены и FAQ.",
        ))

    if has_noindex:
        findings.append(_make_finding(
            code="NOINDEX_DIRECTIVE",
            severity="CRITICAL",
            block="access",
            url=url,
            summary="На странице обнаружена директива noindex (meta robots или X-Robots-Tag).",
            impact="Страница исключена из поискового индекса и не попадёт в RAG-выдачу Алисы AI, Google AIO и ChatGPT.",
            fix="Убрать noindex с целевой страницы, если она должна участвовать в поиске и ответах ИИ.",
            acceptance_check="В HTML и HTTP-заголовках целевой страницы отсутствует директива noindex.",
        ))

    if has_nosnippet or has_noai:
        findings.append(_make_finding(
            code="NOSNIPPET_BLOCK",
            severity="CRITICAL",
            block="access",
            url=url,
            summary="Обнаружен запрет сниппетов/ИИ (nosnippet / max-snippet:0 / noai).",
            impact="Блокирует извлечение фрагментов в Google AI Overviews и других AI-ответах даже при открытом robots.txt.",
            fix="Удалить nosnippet / max-snippet:0 / noai с публичных коммерческих и информационных страниц.",
            acceptance_check="В meta robots и X-Robots-Tag отсутствуют nosnippet, max-snippet:0 и noai.",
        ))

    if html_bytes > 2 * 1024 * 1024:
        findings.append(_make_finding(
            code="HTML_OVER_2MB",
            severity="HIGH",
            block="access",
            url=url,
            summary=f"Размер исходного HTML составляет {html_bytes / (1024 * 1024):.2f} МБ (превышает лимит 2 МБ).",
            impact="Краулеры обрезают документ после 2 МБ — нижние блоки, FAQ и JSON-LD в конце страницы не читаются.",
            fix="Вынести встроенные base64/JSON-стейты и лишний DOM, сократить initial HTML ниже 2 МБ.",
            acceptance_check="Размер сырого HTML ответа <= 2 097 152 байт.",
        ))

    if not parser.canonical:
        findings.append(_make_finding(
            code="MISSING_CANONICAL",
            severity="MEDIUM",
            block="access",
            url=url,
            summary="Отсутствует тег rel=\"canonical\".",
            impact="Повышается риск размывания сигналов между дублями URL с параметрами и слэшами.",
            fix="Прописать self-referencing <link rel=\"canonical\"> в <head> исходного HTML.",
            acceptance_check="В исходном HTML присутствует один корректный <link rel=\"canonical\"> на целевой URL.",
        ))

    if h1_count != 1:
        findings.append(_make_finding(
            code="H1_COUNT_INVALID",
            severity="HIGH",
            block="aeo",
            url=url,
            summary=f"На странице найдено {h1_count} тегов H1 (требуется ровно 1).",
            impact="Нарушается иерархия документа и машинное определение главной темы страницы.",
            fix="Оставить ровно один H1, согласованный с <title> и ключевой сущностью страницы.",
            acceptance_check="Количество тегов <h1> в исходном HTML равно 1.",
        ))

    if not is_empty_shell and words < thin_words:
        findings.append(_make_finding(
            code="THIN_CONTENT",
            severity="HIGH",
            block="aeo",
            url=url,
            summary=f"Мало текстового контента в исходном HTML ({words} слов, порог {thin_words}).",
            impact="Странице не хватает фактуры для цитирования в AI-ответах; риск фильтра за малоценность.",
            fix="Дополнить страницу проверяемой фактурой: условия, цифры, ограничения, таблицы и блок FAQ (либо объединить/закрыть страницу).",
            acceptance_check=f"Количество видимых слов в initial HTML >= {thin_words} за счёт предметной фактуры без воды.",
        ))

    if not is_empty_shell and not has_direct_lead:
        findings.append(_make_finding(
            code="WEAK_DIRECT_LEAD",
            severity="MEDIUM",
            block="aeo",
            url=url,
            summary=f"Первый абзац после H1 не даёт компактного прямого ответа ({lead_words} слов, ориентир 35–70 слов).",
            impact="Системы извлечения и обрезка первых ~40–60 слов не получают готового определения или сути предложения.",
            fix="Разместить сразу под H1 автономный лид на 40–60 слов: кто вы / что это, ключевые цифры, регион и главное отличие.",
            acceptance_check="Первый абзац под H1 содержит 35–75 слов, явно называет сущность и отвечает на главный интент.",
        ))

    if not is_empty_shell and parser.table_count == 0 and parser.list_count == 0:
        findings.append(_make_finding(
            code="NO_STRUCTURED_BLOCKS",
            severity="MEDIUM",
            block="aeo",
            url=url,
            summary="На странице нет HTML-таблиц и списков (<table>, <ul>, <ol>).",
            impact="Сплошная проза хуже извлекается в сравнительные и пошаговые AI-ответы.",
            fix="Вынести тарифы, параметры и сравнения в чистые HTML-таблицы и маркированные/нумерованные списки.",
            acceptance_check="На странице есть минимум 1 HTML-таблица или структурированный список с фактами.",
        ))

    if not is_empty_shell and numeric_facts < 3:
        findings.append(_make_finding(
            code="LOW_FACT_DENSITY",
            severity="HIGH",
            block="aeo",
            url=url,
            summary=f"Низкая плотность проверяемых цифр и метрик (найдено {numeric_facts}).",
            impact="Общие рекламные фразы без чисел, сроков, цен и границ не проходят отбор на цитирование.",
            fix="Заменить общие заявления на проверяемые цифры, сроки, лимиты, кейсы и оговорки рядом с каждой цифрой.",
            acceptance_check="На странице присутствует >= 3 проверяемых числовых факта с единицами измерения и контекстом.",
        ))

    if accordion_count > 0:
        findings.append(_make_finding(
            code="FAQ_IN_ACCORDION",
            severity="MEDIUM",
            block="aeo",
            url=url,
            summary=f"Обнаружены скрытые аккордеоны/спойлеры ({accordion_count} эл.: <details> или aria-expanded/accordion).",
            impact="Скрытие FAQ в аккордеонах и подгрузка по клику снижают извлечение и рост трафика по сравнению с открытым текстом.",
            fix="Опубликовать 8–11 предметных вопросов FAQ открытым текстом в HTML без скрытия за кликами и добавить 4+ внутренних ссылки в ответы.",
            acceptance_check="Вопросы и ответы FAQ видны в открытом HTML без <details>/JS-кликов; в ответах >= 4 внутренних ссылок.",
        ))
    elif faq_count == 0 and not is_empty_shell:
        findings.append(_make_finding(
            code="MISSING_FAQ_BLOCK",
            severity="MEDIUM",
            block="aeo",
            url=url,
            summary="На странице не обнаружен блок FAQ с вопросами и прямыми ответами.",
            impact="Теряется один из самых стабильных форматов цитирования и в классическом, и в ИИ-поиске.",
            fix="Добавить открытый блок из 8–11 реальных вопросов покупателей с прямыми ответами и 4+ внутренними ссылками.",
            acceptance_check="В открытом HTML присутствует блок FAQ (>= 8 вопросов) и JSON-LD FAQPage.",
        ))

    if parse_errors > 0:
        findings.append(_make_finding(
            code="JSONLD_PARSE_ERROR",
            severity="HIGH",
            block="entity",
            url=url,
            summary=f"Ошибки синтаксиса JSON-LD ({parse_errors} невалидных блоков).",
            impact="Невалидная разметка полностью игнорируется поисковыми и AI-парсерами.",
            fix="Исправить синтаксис JSON-LD и проверить через валидатор Schema.org.",
            acceptance_check="Все блоки <script type=\"application/ld+json\"> валидно парсятся без ошибок.",
        ))

    if not ld_types and parse_errors == 0:
        findings.append(_make_finding(
            code="MISSING_SCHEMA",
            severity="HIGH",
            block="entity",
            url=url,
            summary="На странице отсутствует структурированная разметка Schema.org (JSON-LD).",
            impact="Машинам сложнее однозначно связать бренд, продукт, цены, автора и внешние профили.",
            fix="Внедрить связный JSON-LD граф (@id): Organization (+ sameAs), BreadcrumbList, целевой тип (Product/Service/Article) и FAQPage.",
            acceptance_check="В initial HTML присутствует валидный JSON-LD с Organization, BreadcrumbList и типом страницы.",
        ))
    elif ld_types and not has_id_graph:
        findings.append(_make_finding(
            code="DISCONNECTED_SCHEMA_GRAPH",
            severity="LOW",
            block="entity",
            url=url,
            summary="JSON-LD блоки не связаны в единый граф через @id.",
            impact="Разрозненные фрагменты разметки слабее передают связи «компания → автор → продукт → предложение».",
            fix="Связать узлы Schema.org через стабильные идентификаторы @id (Organization, Person, Product/Service, Article).",
            acceptance_check="Узлы JSON-LD содержат >= 2 определений @id и явные ссылки между ними.",
        ))

    if not same_as:
        findings.append(_make_finding(
            code="MISSING_SAMEAS",
            severity="MEDIUM",
            block="entity",
            url=url,
            summary="В Schema.org не заполнено поле sameAs.",
            impact="Поисковым и AI-системам труднее склеить сущность сайта с картами, каталогами, СМИ и соцсетями.",
            fix="Добавить в Organization.sameAs официальные URL (Яндекс Карты, 2ГИС, VC, Дзен, YouTube, VK, Wikidata/реестры).",
            acceptance_check="В Organization JSON-LD указано >= 3 актуальных официальных URL в sameAs.",
        ))

    if is_stale_date:
        findings.append(_make_finding(
            code="STALE_CONTENT_DATE",
            severity="HIGH",
            block="entity",
            url=url,
            summary=f"Обнаружена устаревшая дата контента ({newest_year} г., старше 24 месяцев).",
            impact="В RAG-отборе свежие источники системно вытесняют страницы без обновлений старше 12–24 месяцев.",
            fix="Провести содержательное обновление фактов, цен и примеров, затем обновить видимую дату и dateModified.",
            acceptance_check=f"Контент переработан, видимая дата и dateModified отражают реальное обновление ({ref_year} г.).",
        ))
    elif newest_year is None and not is_empty_shell:
        findings.append(_make_finding(
            code="MISSING_DATES",
            severity="MEDIUM",
            block="entity",
            url=url,
            summary="На странице и в разметке отсутствуют явные даты публикации и обновления.",
            impact="Без сигнала свежести модели чаще отдают приоритет датированным сторонним публикациям.",
            fix="Добавить видимую дату актуальности/обновления и поля datePublished / dateModified в JSON-LD.",
            acceptance_check="На странице видна реальная дата обновления и заполнено dateModified в JSON-LD.",
        ))

    if not has_author and not is_empty_shell:
        findings.append(_make_finding(
            code="MISSING_AUTHOR_ATTRIBUTION",
            severity="LOW",
            block="entity",
            url=url,
            summary="Не обнаружено указание автора или эксперта (ни в тексте, ни через Person Schema).",
            impact="Снижаются сигналы E-E-A-T и доверие к экспертным и YMYL-материалам.",
            fix="Указать реального автора/эксперта с должностью и опытом, добавить Person Schema с sameAs.",
            acceptance_check="На странице указан эксперт/автор и добавлен узел Person в JSON-LD.",
        ))

    if not has_ru_commercial and not is_empty_shell:
        missing_comm = [
            label for label, ok in (
                ("цены/тарифы", has_prices),
                ("юрданные (ИНН/ОГРН)", has_legal),
                ("контакты", has_contacts),
                ("политика конфиденциальности", has_privacy),
            )
            if not ok
        ]
        findings.append(_make_finding(
            code="WEAK_COMMERCIAL_TRUST",
            severity="MEDIUM",
            block="entity",
            url=url,
            summary=f"Неполный коммерческий и трастовый контур для РФ (не найдено в HTML: {', '.join(missing_comm)}).",
            impact="Коммерческие факторы и доверие критичны для Яндекса, Алисы AI и Google AI Overviews; при перепроверке в браузере убедитесь, что блоки не грузятся через JS.",
            fix="Вывести в открытый SSR HTML прозрачные цены/условия, реквизиты юрлица, прямые контакты и политику конфиденциальности.",
            acceptance_check="В исходном HTML присутствуют цены/тарифы, ИНН/ОГРН, телефон/почта и ссылка на политику.",
        ))

    if parser.img_missing_alt > 0:
        findings.append(_make_finding(
            code="IMAGES_MISSING_ALT",
            severity="LOW",
            block="aeo",
            url=url,
            summary=f"У {parser.img_missing_alt} из {parser.img_total} изображений отсутствует атрибут alt.",
            impact="Ухудшается Accessibility Tree и контекстное распознавание изображений (для декоративных нужен пустой alt=\"\").",
            fix="Добавить описательный alt для контентных фото/графиков и пустой alt=\"\" для декоративных иконок.",
            acceptance_check="Количество тегов <img> без атрибута alt равно 0.",
        ))

    # --- Per-page scores ---
    # Block 2: AEO Extractability (0–25)
    aeo_score = 0
    if not is_empty_shell:
        if h1_count == 1:
            aeo_score += 2
        if len(h2_list) >= 2:
            aeo_score += 2
        if has_direct_lead:
            aeo_score += 5
        elif lead_words >= 15:
            aeo_score += 2
        # Autonomous H2 sections + landmarks
        if autonomous_h2 >= 2 or (len(h2_list) >= 1 and words >= thin_words):
            aeo_score += 3
        elif words >= thin_words:
            aeo_score += 1
        if ({"main", "article"} & parser.landmarks) and parser.img_missing_alt == 0:
            aeo_score += 2
        elif parser.landmarks:
            aeo_score += 1
        # Structured facts & caveats
        if parser.table_count >= 1:
            aeo_score += 2
        if parser.list_count >= 1:
            aeo_score += 1
        if numeric_facts >= 5:
            aeo_score += 2
        elif numeric_facts >= 2:
            aeo_score += 1
        if has_caveats:
            aeo_score += 1
        # Open FAQ
        if faq_count >= 8 and accordion_count == 0:
            aeo_score += 4
        elif faq_count >= 4 and accordion_count == 0:
            aeo_score += 2
        elif faq_count >= 2:
            aeo_score += 1
        if faq_internal_links >= 4:
            aeo_score += 1
    aeo_score = min(25, aeo_score)

    # Block 3: Entity Clarity, Schema C.L.E.A.N. & E-E-A-T (0–25)
    entity_score = 0
    if parse_errors == 0:
        if has_org_schema:
            entity_score += 2
        if has_content_schema:
            entity_score += 2
        if has_breadcrumb_schema:
            entity_score += 2
        if has_id_graph:
            entity_score += 3
        elif ld_ids:
            entity_score += 1
        if len(same_as) >= 3:
            entity_score += 2
        elif len(same_as) >= 1:
            entity_score += 1
    if has_fresh_date and has_visible_date and has_jsonld_date:
        entity_score += 5
    elif has_fresh_date:
        entity_score += 3
    elif newest_year is not None and not is_stale_date:
        entity_score += 2
    if "Person" in ld_type_set and AUTHOR_RE.search(visible_text):
        entity_score += 4
    elif has_author:
        entity_score += 2
    entity_score += min(5, commercial_hits + (1 if has_ru_commercial else 0))
    entity_score = min(25, entity_score)

    return {
        "url": url,
        "title": title,
        "description": parser.meta_description,
        "canonical": parser.canonical,
        "html_bytes": html_bytes,
        "words": words,
        "directives": {
            "noindex": has_noindex,
            "nosnippet": has_nosnippet,
            "noai": has_noai,
            "raw": robots_combined.strip(),
        },
        "ssr": {
            "is_empty_shell": is_empty_shell,
            "spa_shell_tag": spa_shell_tag,
            "js_notice": js_notice,
            "script_count": parser.script_count,
        },
        "aeo": {
            "h1_count": h1_count,
            "h1_texts": h1_list,
            "h2_count": len(h2_list),
            "h2_question_count": h2_question_count,
            "autonomous_h2_count": autonomous_h2,
            "lead_words": lead_words,
            "has_direct_lead": has_direct_lead,
            "table_count": parser.table_count,
            "list_count": parser.list_count,
            "numeric_facts": numeric_facts,
            "has_caveats": has_caveats,
            "faq_count": faq_count,
            "accordion_count": accordion_count,
            "faq_internal_links": faq_internal_links,
            "landmarks": sorted(parser.landmarks),
            "img_total": parser.img_total,
            "img_missing_alt": parser.img_missing_alt,
        },
        "entity": {
            "jsonld_types": sorted(set(ld_types)),
            "parse_errors": parse_errors,
            "has_id_graph": has_id_graph,
            "same_as": same_as,
            "newest_year": newest_year,
            "has_visible_date": has_visible_date,
            "has_jsonld_date": has_jsonld_date,
            "has_fresh_date": has_fresh_date,
            "is_stale_date": is_stale_date,
            "has_author": has_author,
            "has_prices": has_prices,
            "has_legal": has_legal,
            "has_contacts": has_contacts,
            "has_privacy": has_privacy,
            "has_ru_commercial_signals": has_ru_commercial,
            "external_profiles_detected": sorted(external_profiles),
        },
        "scores": {
            "aeo": aeo_score,
            "entity": entity_score,
        },
        "findings": findings,
    }


@dataclass
class _FetchResult:
    url: str
    final_url: str
    status: int
    ttfb_ms: int
    html_bytes: int
    words: int
    headers: dict[str, str] = field(default_factory=dict)
    body: str = ""
    redirect_hops: int = 0
    error: str | None = None


class _HopCountingRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self) -> None:
        super().__init__()
        self.hops = 0

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        self.hops += 1
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_url(url: str, user_agent: str, timeout: int = 15, insecure: bool = False) -> _FetchResult:
    ctx = ssl.create_default_context()
    if insecure:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

    redirect_handler = _HopCountingRedirectHandler()
    https_handler = urllib.request.HTTPSHandler(context=ctx)
    opener = urllib.request.build_opener(redirect_handler, https_handler)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.7,en;q=0.5",
        },
    )
    t0 = time.perf_counter()
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(3 * 1024 * 1024)  # Cap read at 3 MB to avoid runaway memory.
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            charset = resp.headers.get_content_charset() or "utf-8"
            body = raw.decode(charset, errors="replace")
            headers = {k.lower(): v for k, v in resp.headers.items()}
            words = len(WORD_RE.findall(_strip_tags_text(body)))
            return _FetchResult(
                url=url,
                final_url=resp.geturl(),
                status=resp.status,
                ttfb_ms=elapsed_ms,
                html_bytes=len(raw),
                words=words,
                headers=headers,
                body=body,
                redirect_hops=redirect_handler.hops,
            )
    except urllib.error.HTTPError as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        try:
            raw = exc.read(256 * 1024)
            body = raw.decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            raw = b""
            body = ""
        headers = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        final_url = exc.geturl() or url
        code = exc.code
        exc.close()
        return _FetchResult(
            url=url,
            final_url=final_url,
            status=code,
            ttfb_ms=elapsed_ms,
            html_bytes=len(raw),
            words=len(WORD_RE.findall(_strip_tags_text(body))) if body else 0,
            headers=headers,
            body=body,
            redirect_hops=redirect_handler.hops,
            error=f"HTTP {code}",
        )
    except Exception as exc:  # noqa: BLE001
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return _FetchResult(
            url=url,
            final_url=url,
            status=0,
            ttfb_ms=elapsed_ms,
            html_bytes=0,
            words=0,
            redirect_hops=redirect_handler.hops,
            error=f"{type(exc).__name__}: {exc}",
        )


def _normalize_target_url(raw: str) -> str:
    s = raw.strip()
    if not re.match(r"^https?://", s, re.I):
        s = "https://" + s
    return s


def audit_live_site(
    target_url: str,
    extra_paths: list[str] | None = None,
    extra_urls: list[str] | None = None,
    timeout: int = 15,
    insecure: bool = False,
    reference_year: int | None = None,
    thin_words: int = 250,
) -> dict[str, Any]:
    """Run full automated live-site AEO/GEO audit."""
    base_url = _normalize_target_url(target_url)
    parsed = urllib.parse.urlparse(base_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    path = parsed.path or "/"

    findings: list[dict[str, str]] = []

    # 1. robots.txt
    robots_res = _fetch_url(f"{origin}/robots.txt", BROWSER_UA, timeout=timeout, insecure=insecure)
    robots_info: dict[str, Any] = {
        "status": robots_res.status,
        "present": robots_res.status == 200,
        "classes": None,
        "sitemaps": [],
    }
    if robots_res.status == 200:
        r_parsed = analyze_robots_txt(robots_res.body, path=path)
        robots_info["classes"] = {k: v for k, v in r_parsed.items() if k != "sitemaps"}
        robots_info["sitemaps"] = r_parsed["sitemaps"]
    elif robots_res.status >= 500:
        findings.append(_make_finding(
            code="ROBOTS_5XX",
            severity="CRITICAL",
            block="access",
            url=f"{origin}/robots.txt",
            summary=f"/robots.txt отвечает ошибкой {robots_res.status}.",
            impact="Ответ 5xx на robots.txt может полностью остановить обход сайта поисковыми и AI-ботами.",
            fix="Устранить ошибку сервера и отдавать валидный /robots.txt с кодом 200 OK.",
            acceptance_check="GET /robots.txt возвращает 200 OK.",
        ))

    # 2. Check robots.txt policy by bot class
    classic_blocked: list[str] = []
    ai_search_blocked: list[str] = []
    ai_user_blocked: list[str] = []
    ai_training_blocked: list[str] = []
    if robots_info["classes"]:
        cls = robots_info["classes"]
        classic_blocked = [b for b, ok in cls["search_classic"].items() if not ok]
        ai_search_blocked = [b for b, ok in cls["ai_search"].items() if not ok]
        ai_user_blocked = [b for b, ok in cls["ai_user"].items() if not ok]
        ai_training_blocked = [b for b, ok in cls["ai_training"].items() if not ok]

        if classic_blocked:
            findings.append(_make_finding(
                code="ROBOTS_CLASSIC_BLOCKED",
                severity="CRITICAL",
                block="access",
                url=f"{origin}/robots.txt",
                summary=f"В robots.txt закрыты базовые поисковые краулеры: {', '.join(classic_blocked)}.",
                impact="Без классического индекса (Яндекс, Google, Bing) сайт выпадает и из органики, и из Алисы AI / Google AIO / Copilot.",
                fix="Открыть доступ для Googlebot, YandexBot и Bingbot к целевым разделам.",
                acceptance_check="Googlebot, YandexBot и Bingbot разрешены для целевого пути в robots.txt.",
            ))
        if ai_search_blocked or ai_user_blocked:
            blocked_all = ai_search_blocked + ai_user_blocked
            findings.append(_make_finding(
                code="ROBOTS_AI_SEARCH_BLOCKED",
                severity="CRITICAL",
                block="access",
                url=f"{origin}/robots.txt",
                summary=f"В robots.txt закрыты поисковые или пользовательские AI-боты: {', '.join(blocked_all)}.",
                impact="AI-поисковики и ассистенты не смогут индексировать и подгружать актуальные цены и ответы с сайта.",
                fix="Разрешить OAI-SearchBot, ChatGPT-User, PerplexityBot, Perplexity-User, Claude-SearchBot, Claude-User и YandexAdditional (тренировочных ботов можно регулировать отдельно).",
                acceptance_check="Все поисковые и user-fetch AI-боты разрешены в robots.txt.",
            ))
        if ai_training_blocked:
            findings.append(_make_finding(
                code="ROBOTS_AI_TRAINING_BLOCKED",
                severity="INFO",
                block="access",
                url=f"{origin}/robots.txt",
                summary=f"В robots.txt закрыты боты обучения: {', '.join(ai_training_blocked)}.",
                impact="Это допустимая политика опт-аута от обучения (не блокирует AI-поиск напрямую), но снижает попадание фактов в долгосрочную память новых версий моделей.",
                fix="Оставить как осознанное решение либо открыть, если бренд заинтересован в закреплении фактов в весах моделей.",
                acceptance_check="Политика для training-ботов согласована отдельно от search/user-ботов.",
            ))

    # 3. Optional discovery files & sitemap
    sitemap_url = robots_info["sitemaps"][0] if robots_info["sitemaps"] else f"{origin}/sitemap.xml"
    discovery_targets = {
        "sitemap": sitemap_url,
        "llms_txt": f"{origin}/llms.txt",
        "entitymap_json": f"{origin}/entitymap.json",
    }
    discovery: dict[str, Any] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        disc_futs = {
            name: pool.submit(_fetch_url, durl, BROWSER_UA, timeout, insecure)
            for name, durl in discovery_targets.items()
        }
        probe_futs = {
            name: pool.submit(_fetch_url, base_url, ua, timeout, insecure)
            for name, _cls, ua in PROBE_BOTS
        }
        for name, fut in disc_futs.items():
            res = fut.result()
            discovery[name] = {"url": discovery_targets[name], "status": res.status, "bytes": res.html_bytes}
        probe_results = {name: fut.result() for name, fut in probe_futs.items()}

    if discovery["sitemap"]["status"] != 200:
        findings.append(_make_finding(
            code="SITEMAP_UNAVAILABLE",
            severity="MEDIUM",
            block="access",
            url=sitemap_url,
            summary=f"XML-карта сайта недоступна (статус {discovery['sitemap']['status']}).",
            impact="Замедляется обнаружение и переобход обновлённых страниц поисковыми системами.",
            fix="Опубликовать валидный /sitemap.xml с честным lastmod и прописать его в robots.txt.",
            acceptance_check="GET /sitemap.xml возвращает 200 OK и указан в директиве Sitemap в robots.txt.",
        ))

    if discovery["llms_txt"]["status"] != 200:
        findings.append(_make_finding(
            code="LLMS_TXT_ABSENT_OPTIONAL",
            severity="INFO",
            block="access",
            url=f"{origin}/llms.txt",
            summary="Файл /llms.txt отсутствует (опционально — низкий приоритет).",
            impact="Не является фактором ранжирования в Google/Яндексе и почти не влияет на цитируемость массовых ИИ; имеет смысл только после исправления SSR, контента и внешних площадок.",
            fix="Не тратить ресурсы в первую очередь; добавлять опционально для документации и агентных сценариев.",
            acceptance_check="Информационный пункт — не блокирует готовность сайта.",
        ))

    # 4. Evaluate multi-UA probes on primary URL
    browser_probe = probe_results["Browser"]
    bot_matrix: list[dict[str, Any]] = []
    waf_blocked_bots: list[str] = []
    training_blocked_bots: list[str] = []
    parity_drop_bots: list[str] = []
    slow_bots: list[str] = []
    all_failed = all(r.status == 0 or r.status in (403, 429) for r in probe_results.values())

    for name, bcls, _ua in PROBE_BOTS:
        res = probe_results[name]
        entry = {
            "agent": name,
            "class": bcls,
            "status": res.status,
            "ttfb_ms": res.ttfb_ms,
            "html_bytes": res.html_bytes,
            "words": res.words,
            "redirect_hops": res.redirect_hops,
            "error": res.error,
        }
        bot_matrix.append(entry)

        if bcls in ("search_classic", "ai_search", "ai_user"):
            if res.status != 200:
                waf_blocked_bots.append(f"{name} ({res.status or 'err'})")
            else:
                if browser_probe.status == 200 and browser_probe.words >= 150 and res.words < browser_probe.words * 0.5:
                    parity_drop_bots.append(f"{name} ({res.words} vs {browser_probe.words} слов)")
                if res.ttfb_ms > 1500:
                    slow_bots.append(f"{name} ({res.ttfb_ms} мс)")
        elif bcls == "ai_training" and res.status != 200:
            training_blocked_bots.append(f"{name} ({res.status or 'err'})")

    if all_failed:
        findings.append(_make_finding(
            code="ALL_PROBES_BLOCKED_OR_UNREACHABLE",
            severity="HIGH",
            block="access",
            url=base_url,
            summary=f"Ни один клиент не получил 200 OK (Browser: {browser_probe.status or browser_probe.error}).",
            impact="Возможна жёсткая блокировка по TLS-фингерпринту Python/WAF, гео-блок или недоступность сайта — требуется перепроверка в серверных логах и браузере.",
            fix="Проверить access-логи WAF/CDN (Cloudflare, DDoS-Guard, Qrator, Nginx) по verified IP Googlebot, YandexBot, OAI-SearchBot и ChatGPT-User.",
            acceptance_check="В серверных логах целевые поисковые и AI-боты получают 200 OK без 403/429/499.",
        ))
    elif waf_blocked_bots:
        findings.append(_make_finding(
            code="BOT_WAF_OR_HTTP_BLOCK",
            severity="CRITICAL",
            block="access",
            url=base_url,
            summary=f"Селективная блокировка/ошибка для ботов при доступном сайте: {', '.join(waf_blocked_bots)}.",
            impact="Даже при открытом robots.txt фильтр WAF/CDN режет RAG- и поисковых ботов — сайт становится невидим для этих систем.",
            fix="Добавить официальные IP-диапазоны и User-Agent поисковых и пользовательских AI-ботов в исключения WAF/CDN.",
            acceptance_check="Все целевые боты (Googlebot, YandexBot, OAI-SearchBot, ChatGPT-User, PerplexityBot, Claude-SearchBot) получают 200 OK.",
        ))

    if parity_drop_bots:
        findings.append(_make_finding(
            code="BOT_CONTENT_PARITY_DROP",
            severity="CRITICAL",
            block="access",
            url=base_url,
            summary=f"AI/поисковые боты получают урезанный HTML по сравнению с браузерным UA: {', '.join(parity_drop_bots)}.",
            impact="Признак антибот-заглушки, капчи или некорректного клоакинга — модель не видит реальный контент страницы.",
            fix="Отдавать ботам тот же полноценный SSR HTML, что и обычным пользователям.",
            acceptance_check="Объём видимого текста для AI-ботов составляет >= 80% от объёма для браузерного UA.",
        ))

    if not all_failed and training_blocked_bots:
        findings.append(_make_finding(
            code="BOT_TRAINING_WAF_BLOCKED",
            severity="INFO",
            block="access",
            url=base_url,
            summary=f"Сетевой/WAF отказ для ботов обучения при доступном сайте: {', '.join(training_blocked_bots)}.",
            impact="Не блокирует AI-поиск напрямую (если search/user-боты проходят), но ограничивает попадание фактов бренда в будущие обучающие выборки моделей.",
            fix="Проверить правила WAF/CDN и решить осознанно, открывать ли training-ботов отдельно от поисковых.",
            acceptance_check="Политика WAF для GPTBot/ClaudeBot соответствует решению владельца сайта.",
        ))

    if slow_bots or (browser_probe.status == 200 and browser_probe.ttfb_ms > 1500):
        findings.append(_make_finding(
            code="SLOW_TTFB_RAG_RISK",
            severity="HIGH",
            block="access",
            url=base_url,
            summary=f"Медленный ответ сервера (Browser TTFB: {browser_probe.ttfb_ms} мс; медленные боты: {', '.join(slow_bots) or 'Browser'}). При проверке через VPN/из другого региона сверьте реальный TTFB по серверным логам.",
            impact="Stateless RAG-боты не используют 304 кэш и обрывают медленные запросы (NGINX 499), резко снижая цитируемость.",
            fix="Внедрить серверное/edge-кэширование HTML для быстрого 200 OK (цель TTFB <= 300 мс, порог <= 800 мс) и проверить access.log на коды 499.",
            acceptance_check="Медианный TTFB ключевых страниц в логах <= 800 мс (цель <= 300 мс) без кодов 499 в access.log.",
        ))

    if browser_probe.redirect_hops > 2:
        findings.append(_make_finding(
            code="REDIRECT_CHAIN",
            severity="MEDIUM",
            block="access",
            url=base_url,
            summary=f"Цепочка редиректов из {browser_probe.redirect_hops} шагов до {browser_probe.final_url}.",
            impact="Лишние редиректы замедляют RAG-фетч и теряют часть сигналов индексации.",
            fix="Сократить редиректы до прямого 301 -> 1 hop -> 200.",
            acceptance_check="Количество редиректов до финального 200 OK <= 1.",
        ))

    # 5. Analyze HTML on primary URL + extra paths/URLs
    pages_to_analyze: list[tuple[str, _FetchResult]] = []
    # Pick best 200 response for primary URL (prefer Browser, fallback to Googlebot/YandexBot)
    primary_res = browser_probe
    if primary_res.status != 200:
        for alt in ("Googlebot", "YandexBot", "OAI-SearchBot"):
            if probe_results[alt].status == 200:
                primary_res = probe_results[alt]
                break
    if primary_res.status == 200 and primary_res.body:
        pages_to_analyze.append((primary_res.final_url, primary_res))

    additional_targets: list[str] = []
    for p in extra_paths or []:
        p_clean = p.strip()
        if not p_clean:
            continue
        if re.match(r"^https?://", p_clean, re.I):
            additional_targets.append(p_clean)
        else:
            additional_targets.append(urllib.parse.urljoin(origin + "/", p_clean.lstrip("/")))
    for u in extra_urls or []:
        u_clean = u.strip()
        if u_clean:
            additional_targets.append(_normalize_target_url(u_clean))

    if additional_targets:
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            futs = [pool.submit(_fetch_url, u, BROWSER_UA, timeout, insecure) for u in additional_targets]
            for u, fut in zip(additional_targets, futs):
                res = fut.result()
                if res.status == 200 and res.body:
                    pages_to_analyze.append((res.final_url, res))
                else:
                    findings.append(_make_finding(
                        code="PAGE_FETCH_FAILED",
                        severity="HIGH",
                        block="access",
                        url=u,
                        summary=f"Дополнительная страница вернула {res.status or res.error}.",
                        impact="Недоступная страница выпадает из поиска и AI-цитирований.",
                        fix="Проверить URL и обеспечить ответ 200 OK.",
                        acceptance_check=f"GET {u} возвращает 200 OK.",
                    ))

    analyzed_pages = [
        analyze_html(res.body, url=purl, headers=res.headers, reference_year=reference_year, thin_words=thin_words)
        for purl, res in pages_to_analyze
    ]
    for p in analyzed_pages:
        findings.extend(p["findings"])

    # 6. Compute Block 1 (Access & SSR: 0–25)
    access_score = 0
    if robots_res.status != 500:
        if not classic_blocked:
            access_score += 4
        if not ai_search_blocked and not ai_user_blocked:
            access_score += 5
    if not all_failed and not waf_blocked_bots and not parity_drop_bots:
        access_score += 6
    elif not all_failed and len(waf_blocked_bots) <= 1 and not parity_drop_bots:
        access_score += 3
    # Speed, size, sitemap, directives
    if browser_probe.status == 200 and browser_probe.ttfb_ms <= 800:
        access_score += 2
    elif browser_probe.status == 200 and browser_probe.ttfb_ms <= 1500:
        access_score += 1
    if discovery["sitemap"]["status"] == 200:
        access_score += 1
    no_directive_blocks = bool(analyzed_pages) and all(
        not p["directives"]["noindex"] and not p["directives"]["nosnippet"] and p["html_bytes"] <= 2 * 1024 * 1024
        for p in analyzed_pages
    )
    if no_directive_blocks:
        access_score += 2
    # SSR completeness
    if analyzed_pages:
        ssr_ratio = sum(1 for p in analyzed_pages if not p["ssr"]["is_empty_shell"]) / len(analyzed_pages)
        access_score += round(5 * ssr_ratio)
    access_score = min(25, access_score)

    aeo_avg = round(sum(p["scores"]["aeo"] for p in analyzed_pages) / len(analyzed_pages)) if analyzed_pages else 0
    entity_avg = round(sum(p["scores"]["entity"] for p in analyzed_pages) / len(analyzed_pages)) if analyzed_pages else 0
    automated_total = access_score + aeo_avg + entity_avg

    external_hooks = sorted({
        link for p in analyzed_pages for link in p["entity"]["external_profiles_detected"]
    })

    return {
        "mode": "live",
        "target": base_url,
        "audited_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "robots": robots_info,
        "discovery": discovery,
        "bot_matrix": bot_matrix,
        "pages": analyzed_pages,
        "external_hooks_detected": external_hooks,
        "score": {
            "access": {"score": access_score, "max": 25},
            "aeo": {"score": aeo_avg, "max": 25},
            "entity": {"score": entity_avg, "max": 25},
            "automated_total": automated_total,
            "automated_max": 75,
            "external_geo": {
                "score": None,
                "max": 25,
                "status": "MANUAL_REQUIRED",
                "note": "Оценивается агентом по протоколу внешнего присутствия и GEO ORM (Алиса AI, Google AIO, ChatGPT, Perplexity, Claude, карты, UGC, СМИ).",
            },
            "total_max": 100,
        },
        "findings": _sort_findings(findings),
    }


def audit_static_dir(
    root: Path,
    max_pages: int = 50,
    reference_year: int | None = None,
    thin_words: int = 250,
) -> dict[str, Any]:
    """Audit a local static HTML export folder (Next.js out/, Astro dist/, Hugo public/)."""
    html_files = sorted(root.rglob("*.html"))[:max_pages]
    findings: list[dict[str, str]] = []

    robots_path = root / "robots.txt"
    robots_info: dict[str, Any] = {"present": robots_path.is_file(), "classes": None, "sitemaps": []}
    classic_blocked: list[str] = []
    ai_search_blocked: list[str] = []
    ai_user_blocked: list[str] = []

    if robots_path.is_file():
        r_parsed = analyze_robots_txt(robots_path.read_text(encoding="utf-8", errors="replace"), "/")
        robots_info["classes"] = {k: v for k, v in r_parsed.items() if k != "sitemaps"}
        robots_info["sitemaps"] = r_parsed["sitemaps"]
        cls = robots_info["classes"]
        classic_blocked = [b for b, ok in cls["search_classic"].items() if not ok]
        ai_search_blocked = [b for b, ok in cls["ai_search"].items() if not ok]
        ai_user_blocked = [b for b, ok in cls["ai_user"].items() if not ok]
        if classic_blocked:
            findings.append(_make_finding(
                code="ROBOTS_CLASSIC_BLOCKED",
                severity="CRITICAL",
                block="access",
                url="/robots.txt",
                summary=f"В robots.txt закрыты поисковые краулеры: {', '.join(classic_blocked)}.",
                impact="Блокирует базовую индексацию и AI-выдачу.",
                fix="Разрешить Googlebot, YandexBot, Bingbot в robots.txt.",
                acceptance_check="Базовые краулеры разрешены в robots.txt.",
            ))
        if ai_search_blocked or ai_user_blocked:
            findings.append(_make_finding(
                code="ROBOTS_AI_SEARCH_BLOCKED",
                severity="CRITICAL",
                block="access",
                url="/robots.txt",
                summary=f"В robots.txt закрыты AI search/user боты: {', '.join(ai_search_blocked + ai_user_blocked)}.",
                impact="ИИ-поисковики не смогут получать актуальные страницы сайта.",
                fix="Разрешить OAI-SearchBot, ChatGPT-User, PerplexityBot, Claude-SearchBot и YandexAdditional.",
                acceptance_check="Поисковые и user-fetch AI-боты разрешены в robots.txt.",
            ))

    findings.append(_make_finding(
        code="STATIC_MODE_WAF_NOT_TESTED",
        severity="INFO",
        block="access",
        url=str(root),
        summary="Проверка выполнена по локальному статическому экспорту — WAF/CDN и TTFB на проде не проверялись.",
        impact="На проде WAF может резать AI-ботов даже при чистом robots.txt.",
        fix="После деплоя прогнать geo_audit.py по живому URL продакшена.",
        acceptance_check="Прогон скрипта по живому URL продакшена подтверждает 200 OK для всех AI-ботов.",
    ))

    analyzed_pages: list[dict[str, Any]] = []
    for path in html_files:
        rel = path.relative_to(root).as_posix()
        url = "/" + rel[: -len("index.html")] if rel.endswith("index.html") else "/" + rel
        source = path.read_text(encoding="utf-8", errors="replace")
        page = analyze_html(source, url=url, reference_year=reference_year, thin_words=thin_words)
        analyzed_pages.append(page)
        findings.extend(page["findings"])

    # Block 1 in static mode (scaled out of 25; live WAF 6 pts + TTFB 2 pts credited proportionally to offline checks)
    access_score = 0
    if not classic_blocked:
        access_score += 5
    if not ai_search_blocked and not ai_user_blocked:
        access_score += 6
    if (root / "sitemap.xml").is_file():
        access_score += 2
    if analyzed_pages:
        clean_dir = sum(
            1 for p in analyzed_pages
            if not p["directives"]["noindex"] and not p["directives"]["nosnippet"] and p["html_bytes"] <= 2 * 1024 * 1024
        ) / len(analyzed_pages)
        ssr_ratio = sum(1 for p in analyzed_pages if not p["ssr"]["is_empty_shell"]) / len(analyzed_pages)
        access_score += round(5 * clean_dir) + round(7 * ssr_ratio)
    access_score = min(25, access_score)

    aeo_avg = round(sum(p["scores"]["aeo"] for p in analyzed_pages) / len(analyzed_pages)) if analyzed_pages else 0
    entity_avg = round(sum(p["scores"]["entity"] for p in analyzed_pages) / len(analyzed_pages)) if analyzed_pages else 0
    automated_total = access_score + aeo_avg + entity_avg

    external_hooks = sorted({
        link for p in analyzed_pages for link in p["entity"]["external_profiles_detected"]
    })

    return {
        "mode": "static",
        "target": str(root),
        "audited_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "robots": robots_info,
        "discovery": {
            "sitemap": {"present": (root / "sitemap.xml").is_file()},
            "llms_txt": {"present": (root / "llms.txt").is_file()},
            "entitymap_json": {"present": (root / "entitymap.json").is_file()},
        },
        "bot_matrix": [],
        "pages": analyzed_pages,
        "external_hooks_detected": external_hooks,
        "score": {
            "access": {"score": access_score, "max": 25, "note": "Локальный экспорт; WAF/CDN и TTFB требуют проверки на проде."},
            "aeo": {"score": aeo_avg, "max": 25},
            "entity": {"score": entity_avg, "max": 25},
            "automated_total": automated_total,
            "automated_max": 75,
            "external_geo": {
                "score": None,
                "max": 25,
                "status": "MANUAL_REQUIRED",
                "note": "Оценивается агентом по протоколу внешнего присутствия и GEO ORM.",
            },
            "total_max": 100,
        },
        "findings": _sort_findings(findings),
    }


SEVERITY_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFO": 4}


def _sort_findings(findings: list[dict[str, str]]) -> list[dict[str, str]]:
    return sorted(findings, key=lambda f: (SEVERITY_ORDER.get(f["severity"], 9), f["block"], f["code"], f["url"]))


def format_text_report(report: dict[str, Any]) -> str:
    """Render concise Russian human-readable report."""
    lines: list[str] = []
    sc = report["score"]
    lines.append("=" * 76)
    lines.append(f"AEO / GEO АВТОАУДИТ: {report['target']} ({report['mode']})")
    lines.append("=" * 76)
    lines.append(
        f"Онсайт-балл (автопроверка): {sc['automated_total']} / {sc['automated_max']}  "
        f"[Блок 1 Доступ/SSR: {sc['access']['score']}/25 | "
        f"Блок 2 AEO-структура: {sc['aeo']['score']}/25 | "
        f"Блок 3 Сущность/Schema/E-E-A-T: {sc['entity']['score']}/25]"
    )
    lines.append("Блок 4 (Внешний GEO и ORM): ТРЕБУЕТСЯ ПРОТОКОЛ АГЕНТА (0–25) -> итог /100")

    if report["bot_matrix"]:
        lines.append("\n-- Доступность по User-Agent (основной URL) --")
        lines.append(f"{'Агент':18s} {'Класс':14s} {'Код':>4s} {'TTFB':>7s} {'КБ':>6s} {'Слов':>6s}")
        for row in report["bot_matrix"]:
            kb = row["html_bytes"] / 1024
            lines.append(
                f"{row['agent']:18s} {row['class']:14s} {row['status']:>4d} "
                f"{row['ttfb_ms']:>5d}ms {kb:>6.0f} {row['words']:>6d}"
            )

    if report["pages"]:
        lines.append(f"\n-- Проверено страниц: {len(report['pages'])} --")
        for p in report["pages"]:
            aeo = p["aeo"]
            ent = p["entity"]
            lines.append(
                f"  {p['url']} | слов={p['words']} | H1={aeo['h1_count']} | H2={aeo['h2_count']} | "
                f"табл={aeo['table_count']} | FAQ={aeo['faq_count']}(акк={aeo['accordion_count']}) | "
                f"Schema={','.join(ent['jsonld_types']) or 'НЕТ'} | дата={ent['newest_year'] or 'НЕТ'} | "
                f"AEO={p['scores']['aeo']}/25 Entity={p['scores']['entity']}/25"
            )

    if report["external_hooks_detected"]:
        lines.append(f"\n-- Внешние профили, найденные на сайте ({len(report['external_hooks_detected'])}) --")
        for link in report["external_hooks_detected"][:12]:
            lines.append(f"  - {link}")

    lines.append(f"\n-- Находки ({len(report['findings'])}) --")
    for f in report["findings"]:
        lines.append(f"[{f['severity']}] ({f['block']}) {f['code']} @ {f['url']}")
        lines.append(f"  Проблема: {f['summary']}")
        lines.append(f"  Решение:  {f['fix']}")
        lines.append(f"  Приёмка:  {f['acceptance_check']}")

    return "\n".join(lines)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        description="Automated AEO/GEO readiness audit for live URLs or static HTML exports."
    )
    parser.add_argument("target", nargs="?", help="Live URL (https://example.ru) or local HTML folder")
    parser.add_argument("--pages", nargs="*", default=[], help="Extra relative paths or URLs on the site (e.g. /pricing /faq)")
    parser.add_argument("--urls-file", type=Path, help="Text file with one URL per line (first URL is primary)")
    parser.add_argument("--max-pages", type=int, default=50, help="Max HTML pages in static folder mode (default: 50)")
    parser.add_argument("--thin-words", type=int, default=250, help="Thin page word threshold (default: 250)")
    parser.add_argument("--timeout", type=int, default=15, help="HTTP timeout in seconds (default: 15)")
    parser.add_argument("--insecure", action="store_true", help="Skip TLS certificate verification (staging only)")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print JSON report to stdout")
    parser.add_argument("--json-out", type=Path, help="Also save JSON report to file")
    args = parser.parse_args()

    urls_from_file: list[str] = []
    if args.urls_file:
        if not args.urls_file.is_file():
            print(f"error: urls file not found: {args.urls_file}", file=sys.stderr)
            return 2
        urls_from_file = [
            line.strip() for line in args.urls_file.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]

    target = args.target or (urls_from_file[0] if urls_from_file else None)
    if not target:
        parser.print_help(sys.stderr)
        return 2

    target_path = Path(target)
    if target_path.is_dir():
        report = audit_static_dir(target_path, max_pages=args.max_pages, thin_words=args.thin_words)
        if not report["pages"]:
            print(f"error: no *.html files found under {target_path}", file=sys.stderr)
            return 2
    else:
        extra_urls = urls_from_file[1:] if (urls_from_file and not args.target) else urls_from_file
        report = audit_live_site(
            target,
            extra_paths=args.pages,
            extra_urls=extra_urls,
            timeout=args.timeout,
            insecure=args.insecure,
            thin_words=args.thin_words,
        )

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_text_report(report))

    has_severe = any(f["severity"] in ("CRITICAL", "HIGH") for f in report["findings"])
    return 1 if has_severe else 0


if __name__ == "__main__":
    raise SystemExit(main())
