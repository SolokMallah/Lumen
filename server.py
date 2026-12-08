# Lumen server in Python. Needs Python 3.8+ and no extra packages.
import glob, json, os, re, sys, time, urllib.error, urllib.request
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.parse
from urllib.parse import parse_qs, quote, urlparse

KEY = os.environ.get("GEMINI_API_KEY")
MODEL = os.environ.get("GEMINI_MODEL", "gemini-4-hydrogen")
FALLBACKS = os.environ.get("GEMINI_FALLBACKS", "gemini-3.5-flash,gemini-3.1-flash-lite").split(",")
PORT = int(os.environ.get("PORT", 3000))
HERE = os.path.dirname(os.path.abspath(__file__))
if not KEY:
    sys.exit("Missing key. Set GEMINI_API_KEY first (see README.md).")



class ApiError(Exception):
    pass


def clean(s):
    s = re.sub(r"<[^>]+>", "", str(s or ""))
    for a, b in (("&quot;", '"'), ("&#x27;", "'"), ("&#39;", "'"), ("&amp;", "&")):
        s = s.replace(a, b)
    return s.strip()


def fetch(url, headers=None, data=None, timeout=30):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.headers.get("Content-Type", ""), r.read()


def safe_url(u):
    try:
        x = urlparse(u)
        host = x.hostname or ""
        return (x.scheme in ("http", "https") and "." in host
                and not re.match(r"(127\.|10\.|192\.168\.|169\.254\.|172\.(1[6-9]|2\d|3[01])\.|0\.)", host))
    except Exception:
        return False


UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Lumen/1.0"}


def parse_ddg(html, n):
    out = []
    for c in html.split('class="result__a"')[1:]:
        m = re.search(r'href="([^"]+)"[^>]*>(.*?)</a>', c, re.S)
        if not m:
            continue
        href = m.group(1).replace("&amp;", "&")
        u = re.search(r"uddg=([^&]+)", href)
        url = urllib.parse.unquote(u.group(1)) if u else href
        if url.startswith("//"):
            url = "https:" + url
        if not re.match(r"https?://", url) or "duckduckgo.com/y.js" in url:
            continue
        s = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', c, re.S)
        out.append({"title": m.group(2), "href": url, "body": s.group(1) if s else ""})
        if len(out) >= n:
            break
    return out


def wikipedia(q, n):
    _, b = fetch("https://en.wikipedia.org/w/api.php?action=query&list=search&format=json&srlimit=%d&srsearch=%s" % (n, quote(q)), UA, timeout=15)
    return [{"title": r["title"], "href": "https://en.wikipedia.org/wiki/" + quote(r["title"].replace(" ", "_")), "body": r["snippet"]}
            for r in json.loads(b)["query"]["search"]]


def commons_images(q, n):
    _, b = fetch("https://commons.wikimedia.org/w/api.php?action=query&generator=search&gsrnamespace=6&prop=imageinfo&iiprop=url&iiurlwidth=300&format=json&gsrlimit=%d&gsrsearch=%s" % (n, quote(q)), UA, timeout=15)
    out = []
    for p in (json.loads(b).get("query") or {}).get("pages", {}).values():
        i = (p.get("imageinfo") or [{}])[0]
        if i.get("thumburl") and i.get("descriptionurl"):
            out.append({"title": p["title"].replace("File:", ""), "thumbnail": i["thumburl"], "url": i["descriptionurl"]})
    return out


def ddg(kind, q, n):
    if not q:
        raise ApiError("Empty search")
    try:
        if kind == "images":
            return commons_images(q, n)
        try:
            _, raw = fetch("https://html.duckduckgo.com/html/", {**UA, "Content-Type": "application/x-www-form-urlencoded"},
                           urllib.parse.urlencode({"q": q}).encode(), 15)
            res = parse_ddg(raw.decode("utf-8", "ignore"), n)
        except Exception:
            res = []
        return res or wikipedia(q, n)  # fall back to Wikipedia if DuckDuckGo blocks or returns nothing
    except Exception as e:
        raise ApiError("Search failed. Check your internet and try again. (" + str(e)[:80] + ")")


def ask_ai(messages, system, max_tokens):
    contents = []
    for m in messages:
        blocks = [{"type": "text", "text": m["content"]}] if isinstance(m["content"], str) else m["content"]
        parts = [{"text": p["text"]} if p["type"] == "text"
                 else {"inline_data": {"mime_type": p["source"]["media_type"], "data": p["source"]["data"]}} for p in blocks]
        contents.append({"role": "model" if m["role"] == "assistant" else "user", "parts": parts})
    body = json.dumps({"system_instruction": {"parts": [{"text": system}]}, "contents": contents,
                       "generationConfig": {"maxOutputTokens": max_tokens * 3}}).encode()
    raw, last = None, "The AI is busy right now. Please try again in a moment."
    for model in [MODEL] + [m for m in FALLBACKS if m and m != MODEL]:
        for attempt in range(2):
            try:
                _, raw = fetch(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                               {"x-goog-api-key": KEY, "content-type": "application/json"}, body, 90)
                break
            except urllib.error.HTTPError as e:
                try:
                    last = json.loads(e.read())["error"]["message"]
                except Exception:
                    last = f"AI request failed ({e.code}). Check GEMINI_API_KEY."
                if e.code in (400, 401, 403):
                    raise ApiError(last)  # key or request problem: other models won't help
                if e.code in (429, 500, 502, 503, 504) and attempt == 0:
                    time.sleep(1.5)  # busy: retry once, then try the next model
                    continue
                break  # 404 or still busy: next model
            except Exception as e:
                last = "Couldn't reach the AI service: " + str(e)[:80]
                break
        if raw:
            break
    if not raw:
        raise ApiError(last)
    try:
        parts = json.loads(raw)["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts if not p.get("thought"))
    except (KeyError, IndexError):
        raise ApiError("The AI returned no answer. Try rephrasing.")


def page_text(url):
    try:
        ctype, b = fetch(url, {"User-Agent": "LumenBot/1.0"}, timeout=5)
        if "text/html" not in ctype:
            return ""
        t = b.decode("utf-8", "ignore")
        t = re.sub(r"<(script|style|noscript)[\s\S]*?</\1>", " ", t, flags=re.I)
        t = re.sub(r"<[^>]+>", " ", t).replace("&nbsp;", " ").replace("&amp;", " ")
        return re.sub(r"\s+", " ", t).strip()[:3500]
    except Exception:
        return ""


def search(q, b):
    out = []
    for r in ddg("web", q, 8):
        url = r.get("href") or r.get("url") or ""
        if re.match(r"https?://", url):
            out.append({"title": clean(r.get("title")), "url": url, "desc": clean(r.get("body")),
                        "host": re.sub(r"^www\.", "", urlparse(url).hostname or "")})
    return {"web": out}


def images(q, b):
    out = []
    for r in ddg("images", q, 16):
        thumb, page = r.get("thumbnail") or r.get("image"), r.get("url") or ""
        if thumb and re.match(r"https?://", page):
            out.append({"title": clean(r.get("title")), "page": page, "thumb": thumb})
    return {"images": out}


def answer(q, b):
    src = [s for s in b.get("sources", []) if safe_url(s.get("url", ""))][:5]
    texts = [page_text(s["url"]) for s in src[:3]]
    ctx = "\n\n".join(f"[{i + 1}] {s.get('title')} ({s['url']})\n{s.get('desc')}\n{texts[i] if i < len(texts) else ''}"
                      for i, s in enumerate(src))
    system = (f"You are the AI answer engine inside a search engine. Today is {date.today().strftime('%a %b %d %Y')}. "
              "Answer using ONLY the numbered web sources supplied with the latest query, and put the source number like [1] after each claim it supports. "
              "Ignore citation numbers in earlier turns. If the user asks about your previous answer (summarize, simplify), use the earlier turns. "
              "If the sources do not contain the answer, say so plainly instead of guessing. Never invent facts, quotes, numbers or links. "
              'Start with a direct answer in 1-2 sentences, then useful details as short paragraphs or lines starting with "• ". Plain text only, no markdown. '
              "Finish with one last line that starts with RELATED: followed by 3 short follow-up questions separated by |")
    hist = [{"role": "assistant" if m.get("role") == "assistant" else "user", "content": str(m.get("content", ""))[:3000]}
            for m in b.get("history", [])[-6:]]
    t = ask_ai(hist + [{"role": "user", "content": f"Query: {b.get('q')}\n\nSources:\n{ctx or '(none for this query)'}"}], system, 900)
    ans, _, rel = t.partition("RELATED:")
    return {"answer": ans.strip(), "related": [s.strip() for s in rel.split("|") if s.strip()][:3]}


def ask(b):
    if not safe_url(b.get("url", "")):
        raise ApiError("That link can't be opened.")
    t = page_text(b["url"])
    if not t:
        return {"answer": "Couldn't read that page. It may block automated access."}
    q = ("Question: " + b["question"]) if b.get("question") else "Summarize this page in 3 sentences."
    a = ask_ai([{"role": "user", "content": f"Page: {b.get('title')}\n\n{t}\n\n{q}"}],
               "Answer using only the page text provided. If it does not contain the answer, say so. Plain text, concise.", 500)
    return {"answer": a.strip()}


def lens(b):
    m = re.match(r"^data:(image/(?:jpeg|png|gif|webp));base64,(.+)$", b.get("image", ""), re.S)
    if not m:
        raise ApiError("Unsupported image")
    t = ask_ai([{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": m.group(1), "data": m.group(2)}},
        {"type": "text", "text": "Describe the main subject of this image as a web search query of at most 8 words. Output only the query."}]}],
        "You turn images into search queries.", 60)
    return {"query": re.sub(r'["\n]', " ", t.strip())}


def make(b):
    t = ask_ai([{"role": "user", "content": f"Create an SVG illustration of: {str(b.get('prompt', ''))[:300]}. Output only one complete <svg> element with viewBox=\"0 0 400 300\", flat colorful shapes, no text, no scripts, no external references."}],
               "You draw clean SVG illustrations.", 3000)
    m = re.search(r"<svg[\s\S]*</svg>", t, re.I)
    if not m:
        raise ApiError("Couldn't draw that. Try a simpler description.")
    svg = re.sub(r"<script[\s\S]*?</script>", "", m.group(0), flags=re.I)
    if "xmlns=" not in svg:
        svg = svg.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1)
    return {"svg": svg}


ROUTES = {
    ("GET", "/api/search"): lambda q, b: search(q, b),
    ("GET", "/api/images"): lambda q, b: images(q, b),
    ("POST", "/api/answer"): lambda q, b: answer(b.get("q"), b),
    ("POST", "/api/ask"): lambda q, b: ask(b),
    ("POST", "/api/lens"): lambda q, b: lens(b),
    ("POST", "/api/make"): lambda q, b: make(b),
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self, method):
        u = urlparse(self.path)
        fn = ROUTES.get((method, u.path))
        if fn:
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 12_000_000:
                    raise ApiError("Upload too large")
                body = json.loads(self.rfile.read(n) or b"{}") if method == "POST" else {}
                q = (parse_qs(u.query).get("q") or [""])[0]
                self.send(200, fn(q, body))
            except ApiError as e:
                self.send(500, {"error": str(e)})
            except Exception as e:
                self.send(500, {"error": "Something went wrong: " + str(e)})
            return
        if method == "GET" and u.path in ("/", "/index.html"):
            files = [os.path.join(HERE, "index.html")] + glob.glob(os.path.join(HERE, "index*.html"))
            for f in files:
                if os.path.exists(f):
                    return self.send(200, open(f, "rb").read(), "text/html; charset=utf-8")
        self.send(404, b"Not found", "text/plain")

    def do_GET(self):
        self.handle_any("GET")

    def do_POST(self):
        self.handle_any("POST")


if __name__ == "__main__":
    print(f"Lumen is running at http://localhost:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()