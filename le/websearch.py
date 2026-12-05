"""Step `websearch`: find firm websites through web search, as a second source next to Google Maps.

Two ways to run it:
  * With SERPER_API_KEY (serper.dev, Google results) or BRAVE_API_KEY (api.search.brave.com) in .env,
    the searches run automatically and results go to raw/websearch-api.csv.
  * Without a key, the step writes raw/websearch-queries.txt. A person or an AI agent runs each search
    on Google and records the results in raw/websearch-agent.csv with the columns
    query,rank,title,url,snippet. See README section "Web search without an API key".
`clean` reads every raw/websearch-*.csv file.
"""
import json
import os
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from .common import UA, Cache, domain_of, log, read_csv, write_csv

COLUMNS = ["query", "rank", "title", "url", "snippet"]
# Directories, marketplaces, job boards, news and social sites: never a firm's own site.
BLOCK = ("yellowpages", "hipages", "oneflare", "airtasker", "serviceseeking", "truelocal", "localsearch",
         "yelp.", "productreview", "startlocal", "hotfrog", "cylex", "wordofmouth", "gumtree", "seek.com",
         "indeed.", "jora.", "glassdoor", "linkedin.", "facebook.", "instagram.", "youtube.", "tiktok.",
         "wikipedia.", "reddit.", "quora.", ".gov.", ".gov", ".edu", "abc.net.au", "news.com.au", "smh.com.au",
         "theage.com.au", "clutch.co", "bark.com", "expertise.com", "threebestrated", "yably", "aussieweb",
         "brownbook", "dlook", "pink-pages", "whitepages", "infobel", "foursquare", "mapquest", "google.",
         "bing.", "apple.com", "amazon.", "ebay.", "pinterest.", "twitter.", "x.com", "medium.com",
         "franchise", "businessesforsale", "seekbusiness", "bsale", "checkatrade", "trustpilot", "yell.com",
         "thomsonlocal", "freeindex", "scoot.co.uk", "192.com", "cleanerscorner", "realestate.com",
         "domain.com.au", "builderscrack", "nocowboys", "service.com.au", "zaubee", "find-open", "opendi")
LISTICLE = re.compile(r"\b(top|best)\s+\d+|\b\d+\s+best\b|\bbest\b.*\bin\b|near me|directory|list of|"
                      r"\bjobs?\b|\bvacanc|\bsalary|\bfor sale\b|\bquotes? from\b|compare", re.I)


def queries(cfg):
    kws = cfg.get("web_keywords") or cfg["keywords"][:3]
    areas = cfg.get("web_areas") or cfg.get("areas") or [""]
    return [f"{kw} {a}".strip() for kw in kws for a in areas]


def _post_json(url, body, headers):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
        "Content-Type": "application/json", "User-Agent": UA, **headers})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _get_json(url, headers):
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": UA, **headers})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _serper(q, page, cfg):
    res = _post_json("https://google.serper.dev/search",
                     {"q": q, "gl": cfg.get("country_code", "au"), "num": 10, "page": page},
                     {"X-API-KEY": os.environ["SERPER_API_KEY"]})
    return [{"title": r.get("title", ""), "url": r.get("link", ""), "snippet": r.get("snippet", "")}
            for r in res.get("organic", [])]


def _brave(q, page, cfg):
    params = {"q": q, "country": cfg.get("country_code", "au").upper(), "count": 20, "offset": page - 1}
    res = _get_json("https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode(params),
                    {"X-Subscription-Token": os.environ["BRAVE_API_KEY"]})
    return [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("description", "")}
            for r in (res.get("web") or {}).get("results", [])]


def run_websearch(cfg, rdir):
    raw = rdir / "raw"
    qs = queries(cfg)
    provider = "serper" if os.environ.get("SERPER_API_KEY") else "brave" if os.environ.get("BRAVE_API_KEY") else ""
    if not provider:
        (raw / "websearch-queries.txt").write_text("\n".join(qs) + "\n", encoding="utf-8")
        agent = raw / "websearch-agent.csv"
        if not agent.exists():
            write_csv(agent, [], COLUMNS)
        done = {r["query"] for r in read_csv(agent)}
        left = [q for q in qs if q not in done]
        log(f"No SERPER_API_KEY or BRAVE_API_KEY in .env, so web search is manual/agent mode.")
        log(f"{len(qs)} searches listed in {raw / 'websearch-queries.txt'}; {len(left)} not yet in websearch-agent.csv.")
        log("Run each one on Google and add the organic results to raw/websearch-agent.csv "
            "(columns query,rank,title,url,snippet). Then run `clean`.")
        return
    fetch = _serper if provider == "serper" else _brave
    pages = int(cfg.get("web_pages", 2))
    cache = Cache(rdir / "cache" / f"websearch-{provider}.jsonl")
    log(f"Web search with {provider}: {len(qs)} searches x {pages} pages.")
    for i, q in enumerate(qs, 1):
        for page in range(1, pages + 1):
            key = f"{q}#{page}"
            if key in cache:
                continue
            try:
                cache.set(key, fetch(q, page, cfg))
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    raise SystemExit(f"{provider} rejected the API key (HTTP {e.code}).")
                if e.code == 429:
                    log("  Search API rate limit, waiting 30 s...")
                    time.sleep(30)
                    continue
                log(f"  Search failed ({e.code}) for: {q}")
            except Exception as e:
                log(f"  Search failed ({type(e).__name__}) for: {q}")
            time.sleep(1.1 + random.random() * 0.5)
        if i % 20 == 0:
            log(f"  {i}/{len(qs)} searches done")
    rows = []
    for q in qs:
        rank = 0
        for page in range(1, pages + 1):
            for r in cache.get(f"{q}#{page}") or []:
                rank += 1
                rows.append({"query": q, "rank": rank, **r})
    write_csv(raw / "websearch-api.csv", rows, COLUMNS)
    log(f"{len(rows)} search results saved to raw/websearch-api.csv")


def firm_name_from_title(title):
    parts = [p.strip() for p in re.split(r"\s+[|\-–—:]\s+", title or "") if p.strip()]
    if not parts:
        return ""
    if len(parts) > 1 and len(parts[-1]) <= 40:
        return parts[-1]
    return parts[0][:80]


def web_rows(cfg, rdir, keep_rx):
    """Firm candidates from all raw/websearch-*.csv files, one per domain."""
    extra_block = tuple(cfg.get("web_blocklist", []))
    out, seen = [], set()
    for path in sorted((rdir / "raw").glob("websearch-*.csv")):
        for r in read_csv(path):
            url, title = (r.get("url") or "").strip(), (r.get("title") or "").strip()
            dom = domain_of(url)
            if not dom or dom in seen:
                continue
            if any(b in dom for b in BLOCK + extra_block) or LISTICLE.search(title):
                continue
            if keep_rx and not keep_rx.search(f"{title} {r.get('snippet', '')} {dom}"):
                continue
            seen.add(dom)
            q = r.get("query", "")
            out.append({"name": firm_name_from_title(title), "website": f"https://{dom}/", "domain": dom,
                        "search": q, "area": q, "source": "web"})
    return out
