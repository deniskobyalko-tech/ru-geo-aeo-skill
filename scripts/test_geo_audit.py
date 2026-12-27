#!/usr/bin/env python3
"""Unit and integration tests for geo_audit.py (stdlib unittest)."""
from __future__ import annotations

import http.server
import json
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))


GOOD_SSR_HTML = """<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <title>CRM для малого бизнеса в РФ — тарифы и возможности 2026</title>
  <meta name="description" content="Облачная CRM-система для отдела продаж в России: тарифы от 1 990 руб/мес, интеграция с 1С и Telegram, хранение данных в РФ по 152-ФЗ.">
  <link rel="canonical" href="https://example.ru/crm/">
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "Organization",
        "@id": "https://example.ru/#organization",
        "name": "ПримерСофт",
        "url": "https://example.ru/",
        "sameAs": [
          "https://yandex.ru/maps/org/primersoft/12345/",
          "https://2gis.ru/moscow/firm/12345",
          "https://vc.ru/primersoft",
          "https://dzen.ru/primersoft",
          "https://www.youtube.com/@primersoft"
        ]
      },
      {
        "@type": "Person",
        "@id": "https://example.ru/authors/ivan/#person",
        "name": "Иван Петров",
        "jobTitle": "Руководитель внедрения CRM",
        "sameAs": ["https://habr.com/ru/users/ivanpetrov/"]
      },
      {
        "@type": "SoftwareApplication",
        "@id": "https://example.ru/crm/#product",
        "name": "ПримерCRM",
        "publisher": {"@id": "https://example.ru/#organization"},
        "offers": {
          "@type": "Offer",
          "price": "1990",
          "priceCurrency": "RUB"
        }
      },
      {
        "@type": "Article",
        "@id": "https://example.ru/crm/#article",
        "headline": "CRM для малого бизнеса в РФ",
        "author": {"@id": "https://example.ru/authors/ivan/#person"},
        "publisher": {"@id": "https://example.ru/#organization"},
        "datePublished": "2026-02-15",
        "dateModified": "2026-11-20"
      },
      {
        "@type": "BreadcrumbList",
        "@id": "https://example.ru/crm/#breadcrumbs",
        "itemListElement": [
          {"@type": "ListItem", "position": 1, "name": "Главная", "item": "https://example.ru/"},
          {"@type": "ListItem", "position": 2, "name": "CRM", "item": "https://example.ru/crm/"}
        ]
      },
      {
        "@type": "FAQPage",
        "@id": "https://example.ru/crm/#faq",
        "mainEntity": [
          {"@type": "Question", "name": "Сколько стоит ПримерCRM?", "acceptedAnswer": {"@type": "Answer", "text": "Базовый тариф стоит 1 990 руб/мес."}}
        ]
      }
    ]
  }
  </script>
</head>
<body>
  <header><nav><a href="/">Главная</a> <a href="/pricing/">Тарифы</a> <a href="/contacts/">Контакты</a></nav></header>
  <main>
    <article>
      <h1>CRM для малого бизнеса в РФ: тарифы и сравнение 2026</h1>
      <p>ПримерCRM — российская облачная система управления продажами для команд от 3 до 150 человек, стоимостью от 1 990 ₽ в месяц с размещением серверов в Москве и поддержкой 152-ФЗ. Внедрение типового отдела продаж занимает 5 рабочих дней, интеграции с 1С, Битрикс24 и Telegram входят в базовый тариф без доплат.</p>
      <p class="meta">Автор: Иван Петров, руководитель внедрения (10 лет опыта). Обновлено: <time datetime="2026-11-20">20.11.2026</time>.</p>

      <h2>Какие тарифы действуют в ПримерCRM в 2026 году?</h2>
      <p>ПримерCRM предлагает три прозрачных тарифа с оплатой в рублях по счёту с НДС или картой. Тариф Старт стоит 1 990 ₽/мес за 5 пользователей и включает воронку сделок, телефонию и экспорт отчётов. Тариф Бизнес стоит 4 990 ₽/мес за 15 пользователей и добавляет автоматизацию триггеров, права доступа и API с лимитом 120 запросов в минуту. Ограничение: на тарифе Старт недоступна сквозная аналитика и выделенный менеджер поддержки, они подключаются начиная с тарифа Бизнес. При оплате за 12 месяцев действует скидка 20%, условия актуальны на ноябрь 2026 года для компаний на территории РФ.</p>
      <table>
        <thead><tr><th>Тариф</th><th>Цена в месяц</th><th>Пользователи</th><th>Интеграция 1С</th></tr></thead>
        <tbody>
          <tr><td>Старт</td><td>1 990 ₽</td><td>до 5</td><td>Базовая</td></tr>
          <tr><td>Бизнес</td><td>4 990 ₽</td><td>до 15</td><td>Полная + API</td></tr>
          <tr><td>Корпоративный</td><td>12 900 ₽</td><td>до 100</td><td>SLA 99,9%</td></tr>
        </tbody>
      </table>

      <h2>Как проходит внедрение и какие результаты показывают клиенты?</h2>
      <p>Внедрение ПримерCRM в торговой компании из 12 менеджеров занимает в среднем 5 рабочих дней по данным 84 завершённых проектов за 2025–2026 годы. Сначала переносится база клиентов из Excel или старой CRM, затем подключаются каналы заявок: сайт, почта, WhatsApp и Telegram. В 76% проектов скорость первого ответа клиенту сокращается с 42 минут до 6 минут в первый месяц работы, а доля потерянных лидов падает на 31%. Оговорка: при наличии нестандартной самописной конфигурации 1С срок интеграции увеличивается до 14–20 рабочих дней и оценивается отдельно.</p>
      <ul>
        <li>День 1–2: аудит воронки и импорт базы клиентов без остановки отдела продаж.</li>
        <li>День 3: настройка карточек сделок, ролей доступа и шаблонов договоров.</li>
        <li>День 4–5: подключение телефонии, мессенджеров, обучение команды и контроль качества.</li>
      </ul>

      <h2>Частые вопросы о ПримерCRM</h2>
      <section class="faq">
        <h3>1. Сколько стоит ПримерCRM на одного сотрудника?</h3>
        <p>На тарифе Старт стоимость составляет 398 ₽ за сотрудника при команде из 5 человек. Подробный расчёт с учётом модулей доступен на <a href="/pricing/">странице тарифов</a>.</p>
        <h3>2. Где хранятся персональные данные клиентов?</h3>
        <p>Все серверы ПримерCRM расположены в сертифицированных дата-центрах в Москве и соответствуют требованиям 152-ФЗ. Документы о локализации размещены в <a href="/security/">разделе безопасности</a>.</p>
        <h3>3. Есть ли интеграция с 1С и Битрикс24?</h3>
        <p>Готовый модуль синхронизирует контрагентов, счета и оплаты с 1С:Управление торговлей каждые 5 минут. Инструкции описаны в <a href="/integrations/1c/">документации по 1С</a>.</p>
        <h3>4. Можно ли перенести историю сделок из другой CRM?</h3>
        <p>Импорт клиентов, сделок и комментариев из amoCRM, Bitrix24 и Excel выполняется бесплатно на тарифах от Бизнес. Порядок миграции разобран в <a href="/migration/">гайде по переносу</a>.</p>
        <h3>5. Есть ли бесплатный тестовый период?</h3>
        <p>Тестовый доступ открывается на 14 дней без привязки банковской карты с полным функционалом тарифа Бизнес.</p>
        <h3>6. Работает ли система с мобильного телефона?</h3>
        <p>Доступны приложения для iOS и Android с офлайн-режимом и уведомлениями о новых заявках.</p>
        <h3>7. Какие ограничения есть у базового тарифа?</h3>
        <p>Базовый тариф ограничен 5 пользователями, 10 000 контактами и не включает кастомные вебхуки.</p>
        <h3>8. Как быстро отвечает техническая поддержка?</h3>
        <p>Среднее время первого ответа в чате составляет 4 минуты в рабочие дни с 08:00 до 21:00 по Москве. Связаться можно через <a href="/contacts/">контакты поддержки</a>.</p>
      </section>
      <img src="/img/crm-dashboard.png" alt="Интерфейс воронки сделок ПримерCRM с отчётом по конверсии">
    </article>
  </main>
  <footer>
    <p>ООО «ПримерСофт», ИНН 7701234567, ОГРН 1157746000001. Москва, ул. Тверская, д. 10. Тел.: +7 (495) 123-45-67. Почта: info@example.ru.</p>
    <a href="/privacy/">Политика конфиденциальности</a>
  </footer>
</body>
</html>
"""


BAD_SPA_HTML = """<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <title>Главная</title>
  <meta name="robots" content="index, follow, nosnippet">
</head>
<body>
  <div id="root"></div>
  <script src="/static/bundle.js"></script>
  <script>window.__APP__ = true;</script>
</body>
</html>
"""


WEAK_CONTENT_HTML = """<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <title>Наши услуги</title>
  <script type="application/ld+json">{ invalid json here </script>
</head>
<body>
  <h1>Услуги компании</h1>
  <h1>Ещё один заголовок</h1>
  <p>Мы лидер рынка и предлагаем инновационные решения высшего качества для всех клиентов. Оставьте заявку, чтобы узнать подробности у менеджера. Подробности по запросу.</p>
  <details><summary>Вопрос 1</summary><p>Ответ 1</p></details>
  <details><summary>Вопрос 2</summary><p>Ответ 2</p></details>
  <p>Опубликовано 12.03.2022.</p>
  <img src="/banner.jpg">
</body>
</html>
"""


ROBOTS_MIXED = """
User-agent: *
Allow: /

User-agent: GPTBot
Disallow: /

User-agent: OAI-SearchBot
Disallow: /

User-agent: ClaudeBot
Disallow: /

User-agent: PerplexityBot
Allow: /

Sitemap: http://127.0.0.1:{port}/sitemap.xml
"""


SITEMAP_XML = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>http://127.0.0.1:{port}/</loc><lastmod>2026-11-20</lastmod></url>
  <url><loc>http://127.0.0.1:{port}/spa</loc><lastmod>2026-11-20</lastmod></url>
</urlset>
"""


class MockAuditHandler(http.server.BaseHTTPRequestHandler):
    """Local HTTP server simulating robots.txt, WAF blocking, SSR, and SPA."""

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        ua = self.headers.get("User-Agent", "")
        port = self.server.server_address[1]

        if self.path == "/robots.txt":
            body = ROBOTS_MIXED.format(port=port).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/sitemap.xml":
            body = SITEMAP_XML.format(port=port).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/xml; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path in ("/llms.txt", "/entitymap.json"):
            self.send_response(404)
            self.end_headers()
            return

        # Simulate WAF blocking ChatGPT-User (403) and GPTBot (403) while allowing browser/Googlebot
        if "ChatGPT-User" in ua or "GPTBot" in ua:
            self.send_response(403)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<html><body>Access Denied by WAF</body></html>")
            return

        if self.path == "/spa":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("X-Robots-Tag", "nosnippet")
            self.end_headers()
            self.wfile.write(BAD_SPA_HTML.encode("utf-8"))
            return

        if self.path == "/weak":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(WEAK_CONTENT_HTML.encode("utf-8"))
            return

        # Default "/" returns strong SSR HTML
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(GOOD_SSR_HTML.encode("utf-8"))


class TestGeoAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = socketserver.TCPServer(("127.0.0.1", 0), MockAuditHandler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def test_robots_parser_distinguishes_bot_classes(self) -> None:
        import geo_audit

        result = geo_audit.analyze_robots_txt(ROBOTS_MIXED.format(port=self.port), "/")
        self.assertTrue(result["search_classic"]["Googlebot"])
        self.assertTrue(result["search_classic"]["YandexBot"])
        self.assertFalse(result["ai_search"]["OAI-SearchBot"])
        self.assertTrue(result["ai_search"]["PerplexityBot"])
        self.assertTrue(result["ai_user"]["ChatGPT-User"])
        self.assertFalse(result["ai_training"]["GPTBot"])
        self.assertFalse(result["ai_training"]["ClaudeBot"])

    def test_good_ssr_page_scores_high_on_aeo_and_entity(self) -> None:
        import geo_audit

        page = geo_audit.analyze_html(GOOD_SSR_HTML, url="https://example.ru/crm/", reference_year=2026)
        self.assertFalse(page["ssr"]["is_empty_shell"])
        self.assertEqual(page["aeo"]["h1_count"], 1)
        self.assertTrue(page["aeo"]["has_direct_lead"])
        self.assertGreaterEqual(page["aeo"]["faq_count"], 8)
        self.assertEqual(page["aeo"]["accordion_count"], 0)
        self.assertGreaterEqual(page["aeo"]["faq_internal_links"], 4)
        self.assertGreaterEqual(page["aeo"]["table_count"], 1)
        self.assertTrue(page["entity"]["has_id_graph"])
        self.assertEqual(page["entity"]["parse_errors"], 0)
        self.assertGreaterEqual(len(page["entity"]["same_as"]), 4)
        self.assertTrue(page["entity"]["has_author"])
        self.assertTrue(page["entity"]["has_fresh_date"])
        self.assertTrue(page["entity"]["has_ru_commercial_signals"])
        self.assertGreaterEqual(page["scores"]["aeo"], 20)
        self.assertGreaterEqual(page["scores"]["entity"], 20)

    def test_spa_empty_shell_and_nosnippet_flagged_critical(self) -> None:
        import geo_audit

        page = geo_audit.analyze_html(
            BAD_SPA_HTML,
            url="https://example.ru/spa",
            headers={"X-Robots-Tag": "nosnippet"},
            reference_year=2026,
        )
        self.assertTrue(page["ssr"]["is_empty_shell"])
        self.assertTrue(page["directives"]["nosnippet"])
        severities = {f["code"]: f["severity"] for f in page["findings"]}
        self.assertEqual(severities.get("SSR_EMPTY_SHELL"), "CRITICAL")
        self.assertEqual(severities.get("NOSNIPPET_BLOCK"), "CRITICAL")

    def test_weak_page_flags_jsonld_error_accordions_h1_and_stale_date(self) -> None:
        import geo_audit

        page = geo_audit.analyze_html(WEAK_CONTENT_HTML, url="https://example.ru/weak", reference_year=2026)
        codes = {f["code"] for f in page["findings"]}
        self.assertIn("H1_COUNT_INVALID", codes)
        self.assertIn("JSONLD_PARSE_ERROR", codes)
        self.assertIn("FAQ_IN_ACCORDION", codes)
        self.assertIn("STALE_CONTENT_DATE", codes)

    def test_live_audit_detects_waf_block_and_robots_block(self) -> None:
        import geo_audit

        url = f"http://127.0.0.1:{self.port}/"
        report = geo_audit.audit_live_site(url, extra_paths=["/spa"], timeout=5, reference_year=2026)
        self.assertEqual(report["mode"], "live")
        # Access score should reflect OAI-SearchBot robots block and ChatGPT-User 403 WAF block
        codes = {f["code"] for f in report["findings"]}
        self.assertIn("ROBOTS_AI_SEARCH_BLOCKED", codes)
        self.assertIn("BOT_WAF_OR_HTTP_BLOCK", codes)
        self.assertIn("BOT_TRAINING_WAF_BLOCKED", codes)
        self.assertIn("SSR_EMPTY_SHELL", codes)
        # Automated subtotal is out of 75; block 4 is marked manual
        self.assertEqual(report["score"]["automated_max"], 75)
        self.assertEqual(report["score"]["external_geo"]["status"], "MANUAL_REQUIRED")
        self.assertGreaterEqual(report["score"]["automated_total"], 0)
        self.assertLessEqual(report["score"]["automated_total"], 75)
        # Optional files like llms.txt are informational, never CRITICAL/HIGH
        for f in report["findings"]:
            if "LLMS" in f["code"]:
                self.assertNotIn(f["severity"], ("CRITICAL", "HIGH"))

    def test_static_folder_audit_runs_offline(self) -> None:
        import geo_audit

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "index.html").write_text(GOOD_SSR_HTML, encoding="utf-8")
            (root / "weak").mkdir()
            (root / "weak" / "index.html").write_text(WEAK_CONTENT_HTML, encoding="utf-8")
            (root / "robots.txt").write_text("User-agent: *\nAllow: /\n", encoding="utf-8")

            report = geo_audit.audit_static_dir(root, reference_year=2026)
            self.assertEqual(report["mode"], "static")
            self.assertEqual(len(report["pages"]), 2)
            self.assertEqual(report["score"]["automated_max"], 75)
            self.assertEqual(report["score"]["external_geo"]["status"], "MANUAL_REQUIRED")

    def test_cli_json_output_and_exit_codes(self) -> None:
        script = SCRIPTS_DIR / "geo_audit.py"
        url = f"http://127.0.0.1:{self.port}/"
        proc = subprocess.run(
            [sys.executable, str(script), url, "--json", "--timeout", "5"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        # Mock server has OAI-SearchBot disallowed and ChatGPT-User 403 -> exit code 1
        self.assertEqual(proc.returncode, 1, msg=proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["mode"], "live")
        self.assertIn("score", payload)
        self.assertIn("findings", payload)

    def test_clean_static_site_exits_zero_and_robots_longest_match(self) -> None:
        import geo_audit

        # RFC 9309: longer Allow beats shorter Disallow
        robots = "User-agent: OAI-SearchBot\nDisallow: /\nAllow: /pricing/\n"
        self.assertFalse(geo_audit.analyze_robots_txt(robots, "/")["ai_search"]["OAI-SearchBot"])
        self.assertTrue(geo_audit.analyze_robots_txt(robots, "/pricing/pro")["ai_search"]["OAI-SearchBot"])

        script = SCRIPTS_DIR / "geo_audit.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "index.html").write_text(GOOD_SSR_HTML, encoding="utf-8")
            (root / "robots.txt").write_text("User-agent: *\nAllow: /\n", encoding="utf-8")
            (root / "sitemap.xml").write_text("<urlset></urlset>", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(script), str(root), "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertGreaterEqual(payload["score"]["automated_total"], 65)


if __name__ == "__main__":
    unittest.main()
