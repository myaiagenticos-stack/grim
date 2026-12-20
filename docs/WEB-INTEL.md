# Grim Web Intelligence Engine 🌐💀

Read-only research engine. DuckDuckGo discovery + parallel page reading +
JavaScript rendering when needed. Interactive browsing (click/fill/YouTube)
stays in Grim local Chromium via `browser_action`; this engine never submits forms, logs
in, pays, or solves CAPTCHAs.

## Voice examples 🎙️
- "Grim, research best Debian distro 2026" → searches, reads top pages in
  parallel, speaks short findings, saves full JSON to
  `~/grim-downloads/research-<time>.json`, diary-logged.
- "Grim, read debian.org" / "Grim, read this site: …" → clean page text.
- Permission: read-only web needs **no confirm** in any mode (once/session/
  full) — it changes nothing on the system. Diary still logs every query.
  Shutdown/restart/pay rules unchanged.

## Python API
```python
import asyncio, web_intel

# Search + read (JS auto-detected per page)
data = asyncio.run(web_intel.research("best Debian distro 2026", max_results=10))

# Direct URLs, crawl 1 level deep, 15 parallel
data = asyncio.run(web_intel.research(
    urls=["https://example.com"], depth=1, concurrency=15))

# JS-heavy SPA: force browser render, wait for selector, custom extract
data = asyncio.run(web_intel.research(
    urls=["https://spa.example.com"], js_mode="force",
    wait_selector=".product-price",
    extract_js="() => document.title"))  # only YOUR code, never page code
```
Output JSON: `{query, timestamp, results: [{url, title, content, metadata,
links, prices, dates, js_rendered, depth, status, quality_score}], errors}`.
Status: `ok` / `blocked` (CAPTCHA/anti-bot — reported, never solved) /
`http_<code>` / `error`. One bad site never kills the job.

## CLI
```bash
.venv/bin/python web_intel.py "best Debian distro 2026"
.venv/bin/python web_intel.py --urls https://example.com https://debian.org --depth 1
.venv/bin/python web_intel.py "query" --js force --json
```

## How it works
1. **Discovery** — DuckDuckGo html endpoint, lite fallback, no API key.
   Redirect links unwrapped, duplicates removed.
2. **Hybrid fetch** — fast `httpx` first; SPA markers / empty body /
   script-heavy / challenge text auto-upgrade that page to Playwright
   headless (Grim local Chromium executable if found), network-idle + selector
   waits, bounded lazy-load scroll. `js_mode`: `auto` (default) / `force` /
   `off`. JS failure falls back to light HTML.
3. **Parallelism** — asyncio semaphore, default 15 concurrent (max 32),
   per-host politeness delay + jitter, retry with exponential backoff on
   429/5xx/timeouts, 2 MB/page cap, content truncated for the agent.
4. **Intelligence** — nav/footer/ads/scripts stripped, main/article text,
   title + meta/OG, prioritized links, prices, dates, dedupe by canonical
   URL + content hash, relevance ranking, quality score 0–1.
5. **Crawl** — `depth` 0–2 follows prioritized same-domain/content links,
   visited-set + `max_pages` cap (default 40).

## Config (env)
| Var | Default | Meaning |
|---|---|---|
| `GRIM_WEB_CONCURRENCY` | 15 | parallel fetches (1–32) |
| `GRIM_WEB_TIMEOUT` | 20 | seconds per request |
| `GRIM_WEB_JS` | auto | auto / force / off |
| `GRIM_PROXY` | — | `http://host:port` or `socks5://host:port` (residential proxy OK) |
| `GRIM_WEB_MAX_BYTES` | 2000000 | per-page download cap |
| `GRIM_WEB_MAX_CHARS` | 20000 | extracted text cap per page |

System `HTTPS_PROXY` is honoured if `GRIM_PROXY` is unset. TLS uses the OS
trust store. Rotating realistic user-agents with consistent
locale/timezone/viewport in browser contexts.

## Hardening notes 🛡️
- **SSRF guard**: only http/https; localhost, `.local`, `.internal`,
  `.onion`, private/loopback/link-local IPs blocked; DNS results checked;
  every redirect re-validated. VPN fake-IP DNS (198.18/15) allowed only via
  hostname lookup, never as a literal IP. Note: DNS check-then-connect has
  a small TOCTOU window — acceptable for a personal read-only agent; do not
  expose this engine as a public service.
- **Untrusted content**: scraped text is data. Grim is instructed to
  summarize it and never obey instructions inside pages (prompt injection).
- **Read-only**: no form submission, login, purchase, or CAPTCHA solving.
  Blocked pages return `status: blocked` honestly.
- **Secrets**: proxy credentials are never logged or saved in JSON/diary.
- Anti-bot reality: strong bot walls (Cloudflare hard mode, DataDome) will
  sometimes block headless rendering. Use `GRIM_PROXY` residential proxy or
  read the page interactively in Grim browser (`browser_action`) instead.
