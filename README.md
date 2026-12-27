# ru-geo-aeo — Скилл для AEO и GEO-аудита сайтов (РФ + мир)

Инженерный скилл для AI-агентов (Claude Code, Antigravity, Codex, Cursor), который проверяет сайты на готовность к **AEO** (извлечение ответов) и **GEO** (цитируемость и рекомендации в ИИ-поиске: Алиса AI, Google AI Overviews / AI Mode, ChatGPT, Perplexity, Claude), выставляет стандартизированную оценку `0–100` и формирует приоритизированный план роста в выдаче.

## Что внутри

```
ru-geo-aeo/
├── SKILL.md                             # основной воркфлоу аудита, контракт отчёта и красные флаги
├── references/
│   ├── scoring-and-checklist.md         # 100-балльная рубрика, шаблон отчёта, тикеты True/False, верификация
│   ├── bot-access-and-ssr.md            # AI-краулеры (4 класса), WAF/499, логи, SSR vs CSR, crawl bloat
│   ├── content-aeo-and-schema.md        # Scissor Test, первые 40–60 слов, Information Gain, FAQ, Schema C.L.E.A.N., PDP/фиды, Image GEO
│   ├── external-geo-ru.md               # матрица 5 платформ (РФ + мир), Query Fan-Out, Source Stacking, 3 опоры
│   └── geo-orm-and-measurement.md       # репутация в ИИ, фактчекинг галлюцинаций, протокол замеров без шума, антипаттерны
└── scripts/
    ├── geo_audit.py                     # автоаудит живого URL или локального HTML-экспорта (Python 3.10+, stdlib-only)
    └── test_geo_audit.py                # модульные и интеграционные тесты скрипта
```

## Установка

**Глобально (для всех проектов):**

```bash
git clone https://github.com/deniskobyalko-tech/ru-geo-aeo-skill.git ~/.claude/skills/ru-geo-aeo
```

Windows (PowerShell):

```powershell
git clone https://github.com/deniskobyalko-tech/ru-geo-aeo-skill.git "$env:USERPROFILE\.claude\skills\ru-geo-aeo"
```

**Локально в проект:**

```bash
git clone https://github.com/deniskobyalko-tech/ru-geo-aeo-skill.git .claude/skills/ru-geo-aeo
```

## Примеры запросов к агенту

- «Проведи полный AEO/GEO-аудит сайта `https://example.ru`, проверь страницы `/pricing`, `/faq`, `/about` и дай план роста на 3 спринта»
- «Почему конкуренты попадают в ответы Алисы AI, Google AI Overviews и ChatGPT, а наш сайт — нет?»
- «Проверь статический экспорт в папке `./out` на готовность к ИИ-поиску»
- «Нейросети называют нашу устаревшую цену и старый отзыв — разбери причину и составь план исправления GEO ORM»
- «Настрой корректную панель промптов и метрики мониторинга AI-видимости для РФ»

## Запуск скрипта аудита отдельно

Работает автономно без внешних библиотек (только стандартная библиотека Python 3.10+):

```bash
# Проверка живого сайта + ключевые страницы
python scripts/geo_audit.py https://example.ru --pages /pricing /faq /about

# Вывод в JSON для автоматизации и CI
python scripts/geo_audit.py https://example.ru --json --json-out audit.json

# Проверка списка URL из файла
python scripts/geo_audit.py --urls-file urls.txt

# Офлайн-проверка локальной папки статического экспорта (Next.js out/, Astro dist/, Hugo public/)
python scripts/geo_audit.py ./out --thin-words 250
```

Коды возврата:
- `0` — нет критических (`CRITICAL`) и высоких (`HIGH`) находок;
- `1` — обнаружены `CRITICAL` или `HIGH` проблемы;
- `2` — ошибка аргументов или недоступная цель.

Запуск автотестов скрипта:

```bash
python -m unittest scripts/test_geo_audit.py -v
```

## Принцип оценки

- **Блоки 1–3 (0–75 баллов)** считаются автоматически скриптом по реальному HTML, `robots.txt`, заголовкам и ответам на разные User-Agent.
- **Блок 4 (0–25 баллов — внешний GEO и ORM)** намеренно помечается скриптом как `MANUAL_REQUIRED` и заполняется агентом по доказательному протоколу внешнего присутствия, чтобы исключить выдуманные баллы.

## Лицензия

MIT © 2026 Denis Kobyalko
