"""Web intel unit tests — offline fixtures + mocked retry. Run: python test_web_intel.py"""
import sys as _sys, os as _os
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import asyncio
try:
    import bs4  # noqa: F401
except ImportError:
    import unittest as _ut
    raise _ut.SkipTest("beautifulsoup4 absent (env)")
from hands import web_intel as W
DDG = """
<html><body>
<div class="result"><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.debian.org%2F&amp;rut=x">Debian</a>
<a class="result__snippet">The universal operating system</a></div>
<div class="result"><a class="result__a" href="https://example.com/page?utm_source=x">Example</a>
<a class="result__snippet">Example snippet text here</a></div>
<div class="result"><a class="result__a" href="https://example.com/page">Dupe</a></div>
</body></html>"""
hits = W.parse_ddg(DDG, 10)
assert len(hits) == 2, hits
assert hits[0]["url"] == "https://www.debian.org/" and "universal" in hits[0]["snippet"]

PAGE = """<html><head><title>Cool Laptop</title>
<meta name="description" content="A fast laptop">
<meta property="og:title" content="Cool Laptop OG"></head><body>
<nav><a href="/login">Login</a></nav>
<main><h1>Cool Laptop</h1>
<p>This laptop costs $1,299.99 and launched on 2026-01-15 for developers everywhere.</p>
<p>Second paragraph with enough text to survive cleaning filters easily yes.</p>
<a href="/products/laptop-pro">Laptop Pro product page details</a>
<a href="https://other.example.org/review">External review of this laptop</a></main>
<footer>copyright junk</footer><script>evil()</script></body></html>"""
c = W.clean_html(PAGE, "https://shop.example.com/laptop")
assert c["title"] == "Cool Laptop" and c["metadata"]["description"] == "A fast laptop"
assert "$1,299.99" in c["prices"] and "2026-01-15" in c["dates"], c
assert "copyright junk" not in c["content"] and "evil" not in c["content"]
assert c["links"][0]["url"].endswith("/products/laptop-pro")  # prioritized

assert W.needs_js('<div id="root"></div>' + "<script src=x></script>" * 5)
assert W.needs_js("<html><body>Please enable JavaScript to continue</body></html>")
assert not W.needs_js("<html><body>" + "<p>Real server rendered content. </p>" * 80 + "</body></html>")
assert W.detect_blocked("<html><body>Please complete the captcha</body></html>", 403)
assert not W.detect_blocked(PAGE, 200)

for bad in ("file:///etc/passwd", "javascript:alert(1)", "data:text/html,x",
            "http://localhost/admin", "http://127.0.0.1/", "http://192.168.1.1/",
            "http://10.0.0.5/", "https://example.onion/", "http://[::1]/"):
    try:
        W.validate_url(bad, resolve=False); raise AssertionError(bad)
    except ValueError:
        pass
assert W.validate_url("example.com", resolve=False) == "https://example.com"

r = W.rank_and_dedupe([
    {"url": "https://a.com/x?utm_source=1", "title": "Debian guide",
     "content": "Debian is stable. " * 100, "metadata": {}, "prices": [], "dates": []},
    {"url": "https://a.com/x", "title": "dupe", "content": "other",
     "metadata": {}, "prices": [], "dates": []},
    {"url": "https://b.com/y", "title": "Random", "content": "short",
     "metadata": {}, "prices": [], "dates": []}], "debian stable")
assert len(r) == 2 and r[0]["url"].startswith("https://a.com"), r
assert 0 <= r[0]["quality_score"] <= 1

# Mocked retry: 503 twice then 200 -> success; blocked scheme never retried
class FakeResp:
    def __init__(self, code, body=b"<html><body>ok page content here</body></html>"):
        self.status_code, self.headers = code, {"content-type": "text/html"}
        self.encoding, self._body = "utf-8", body
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    async def aiter_bytes(self, n=None): yield self._body

class FakeClient:
    def __init__(self): self.calls = 0
    def stream(self, *a, **k):
        self.calls += 1
        return FakeResp(503 if self.calls < 3 else 200)

async def _retry():
    fc = FakeClient()
    status, final, html = await W._fetch_http(
        fc, "https://example.com/", W._HostGate(0), timeout=5)
    assert status == 200 and fc.calls == 3, (status, fc.calls)
asyncio.run(_retry())

s = W.summarize_for_voice({"results": [
    {"status": "ok", "title": "T", "url": "https://x.com",
     "content": "A sufficiently long first line of real content here."}],
    "errors": []})
assert "T" in s and "untrusted" in s

print("WEB INTEL TESTS PASSED ✅")

# QA regressions: CGNAT, *.localhost, trailing dot, redact, malformed canonical
for bad in ("http://100.64.0.1/", "http://sub.localhost/", "http://localhost./",
            "http://2130706433/"):
    try:
        W.validate_url(bad, resolve=False); raise AssertionError(bad)
    except ValueError:
        pass
assert W.redact_url("https://user:pass@x.com/p?token=abc&q=1") == "https://x.com/p?token=***&q=1"
assert W.canonical_url("https://[::1").startswith("invalid:")
print("WEB INTEL QA REGRESSIONS PASSED ✅")

# ===== FIX ROUND C: blocked / headlines / fallback / NAT64 / brotli =====
# detect_blocked: 202 (DDG anomaly), 403/429, just-a-moment, bots-use
assert W.detect_blocked("<html>anomaly</html>", 202)
assert W.detect_blocked("<html>nope</html>", 403)
assert W.detect_blocked("<html>slow down</html>", 429)
assert W.detect_blocked(
    "<html><head><title>Just a moment...</title></head>"
    "<body>Checking your browser</body></html>", 200)
assert W.detect_blocked(
    "<html><body>Unfortunately, bots use DuckDuckGo too. "
    "Please try again.</body></html>", 200)
# long real article mentioning the phrase is NOT blocked
assert not W.detect_blocked(
    "<html><body>" + "<p>Just a moment in history, explained. </p>" * 300
    + "</body></html>", 200)

# Headline fixture: nav/footer excluded, story headlines kept in order
NEWS = """<html><head><title>BBC News</title></head><body>
<nav><h2>Sign in to your account today please</h2></nav>
<main>
<article><h2><a href="/news/articles/storm">Storm hits coast as floods rise across region</a></h2></article>
<article><h2><a href="/news/articles/markets">Markets climb after central bank holds rates steady</a></h2></article>
<h3>Subscribe to our newsletter for daily updates</h3>
</main><footer><h2>Privacy policy and terms of use explained</h2></footer>
</body></html>"""
cnews = W.clean_html(NEWS, "https://www.bbc.com/news")
heads = [h["text"] for h in cnews["headlines"]]
assert any("Storm hits coast" in h for h in heads), heads
assert any("Markets climb" in h for h in heads), heads
assert not any("Sign in" in h or "Privacy" in h for h in heads), heads
assert cnews["headlines"][0]["url"].startswith("https://www.bbc.com/news/")

# News summary: seed order (HN before BBC) even if results rank BBC first
def _seed_result(url, title, head):
    return {"status": "ok", "url": url, "title": title,
            "content": "x " * 100,
            "headlines": [{"text": head, "url": url + "story"}]}
summary = W.summarize_for_voice({
    "query": "latest tech news headlines",
    "results": [_seed_result("https://www.bbc.com/news", "BBC News",
                             "BBC headline story here today"),
                _seed_result("https://news.ycombinator.com/", "Hacker News",
                             "HN headline story here today")],
    "errors": []})
assert summary.index("Hacker News") < summary.index("BBC News"), summary

# Fallback engine parsers (Bing / Mojeek / Brave HTML fixtures)
BING = """<html><body><ol>
<li class="b_algo"><h2><a href="https://www.debian.org/">Debian</a></h2>
<div class="b_caption"><p>The universal operating system</p></div></li>
<li class="b_algo"><h2><a href="https://www.bing.com/search?q=x">Bing self</a></h2></li>
</ol></body></html>"""
bh = W.parse_bing(BING, 10)
assert len(bh) == 1 and bh[0]["url"] == "https://www.debian.org/" \
    and "universal" in bh[0]["snippet"], bh
MOJEEK = """<html><body><ul class="results-standard">
<li><a class="title" href="https://example.com/a">Example A</a>
<p class="s">Snippet A text</p></li></ul></body></html>"""
mh = W.parse_mojeek(MOJEEK, 10)
assert mh and mh[0]["url"] == "https://example.com/a" \
    and "Snippet A" in mh[0]["snippet"], mh
assert all(name != "brave" for name, _u, _p in W._SEARCH_ENGINES)

# search_web falls back when DDG blocked (202) -> Bing answers
class EngineClient:
    def __init__(self): self.seen = []
    def stream(self, method, url, **k):
        self.seen.append(url)
        if "duckduckgo" in url:
            return FakeResp(202, b"<html><body>bots use DuckDuckGo</body></html>")
        if "bing" in url:
            return FakeResp(200, BING.encode())
        return FakeResp(200, b"<html></html>")

async def _fallback():
    ec = EngineClient()
    hits, engine = await W.search_web(ec, "debian", 5, W._HostGate(0), 5)
    assert engine == "bing" and hits[0]["url"] == "https://www.debian.org/", \
        (engine, hits, ec.seen)
asyncio.run(_fallback())

# NAT64 blocked (embedded private IPv4 + well-known prefix)
for bad in ("http://[64:ff9b::7f00:1]/", "http://[64:ff9b::a9fe:a9fe]/",
            "http://[64:ff9b:1::1]/"):
    try:
        W.validate_url(bad, resolve=False); raise AssertionError(bad)
    except ValueError:
        pass
assert W._ip_is_private("64:ff9b::808:808")

# Brotli advertised only if importable; garbage bodies rejected/retried
hdr = W._headers("ua")
assert ("br" in hdr["Accept-Encoding"]) == W._brotli_available(), hdr
assert "br" not in W._headers("ua", allow_br=False)["Accept-Encoding"]
assert W._looks_garbage("\ufffd" * 500 + "\x01\x02" * 200)
assert not W._looks_garbage("<html><body>real text here</body></html>")

class GarbageClient:
    def __init__(self): self.calls = 0; self.encodings = []
    def stream(self, method, url, headers=None, **k):
        self.calls += 1
        self.encodings.append((headers or {}).get("Accept-Encoding", ""))
        if self.calls == 1:
            return FakeResp(200, b"\x9f\x8e\x01\x02" * 400)
        return FakeResp(200, b"<html><body>clean page content</body></html>")

async def _garbage():
    gc = GarbageClient()
    status, final, html = await W._fetch_http(
        gc, "https://example.com/", W._HostGate(0), timeout=5)
    assert status == 200 and "clean page" in html and gc.calls == 2, gc.calls
    assert "br" not in gc.encodings[1], gc.encodings  # retry drops br
asyncio.run(_garbage())

# CLI seeds flags parse (no network: --help exits 0 via SystemExit)
try:
    W.main(["--help"]); raise AssertionError("help should exit")
except SystemExit as e:
    assert e.code == 0
print("WEB INTEL FIX-C TESTS PASSED ✅")
