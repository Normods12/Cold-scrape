"""Step 3 (sites): visit each firm's website for emails, a company number, LinkedIn and a type check
(for cleaning: commercial or domestic)."""
import html as htmllib
import json
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

from .common import Cache, domain_of, http_get, log, read_csv, write_csv

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
MAILTO = re.compile(r"mailto:([^\"'?>\s]+)", re.I)
CFEMAIL = re.compile(r'data-cfemail="([0-9a-fA-F]+)"')
HREF = re.compile(r"href=[\"']([^\"'#]+)[\"']", re.I)
SUBPAGE = re.compile(r"contact|about|team|people|who-we-are|meet|our-story|management", re.I)
LINKEDIN = re.compile(r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/company/[A-Za-z0-9_\-%.]+", re.I)
# "Company No. 01234567", "Registered in England No: 1234567", "Reg. No. SC123456"
COMPANY_NO = re.compile(r"(?:company|registration|registered|reg\.?|co\.?)\s*(?:no|number|num|nr)\.?\s*[:.#-]?\s*"
                        r"((?:SC|NI|OC|SO|NC|R0)?\s?\d(?: ?\d){5,7})\b", re.I)
ABN = re.compile(r"\bA\.?B\.?N\.?\s*(?:no\.?|number)?\s*[:#.-]?\s*(\d{2}\s?\d{3}\s?\d{3}\s?\d{3})\b", re.I)
FACEBOOK = re.compile(r"https?://(?:www\.|m\.)?facebook\.com/(?!sharer|share|plugins|dialog|tr[/?]|policy|privacy)"
                      r"[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)?", re.I)
INSTAGRAM = re.compile(r"https?://(?:www\.)?instagram\.com/(?!p/|reel|explore|accounts|stories)[A-Za-z0-9_.]{2,30}", re.I)
OG_NAME = re.compile(r"<meta[^>]+(?:property|name)=[\"']og:site_name[\"'][^>]*content=[\"']([^\"']+)|"
                     r"<meta[^>]+content=[\"']([^\"']+)[\"'][^>]*(?:property|name)=[\"']og:site_name", re.I)
TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
BAD_EMAIL = re.compile(r"\.(png|jpe?g|gif|webp|svg|css|js)$|example\.|sentry|wixpress|domain\.com|"
                       r"yourdomain|email\.com|@(?:\d+x)?\.|godaddy|schema\.org", re.I)


def _cf_decode(hexstr):
    key = int(hexstr[:2], 16)
    return "".join(chr(int(hexstr[i:i + 2], 16) ^ key) for i in range(2, len(hexstr), 2))


def _text(page):
    page = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", page)
    return " ".join(htmllib.unescape(re.sub(r"<[^>]+>", " ", page)).split())


def _company_number(text):
    m = COMPANY_NO.search(text)
    if not m:
        return ""
    num = m.group(1).replace(" ", "").upper()
    prefix = re.match(r"[A-Z]+", num)
    if prefix:
        return prefix.group(0) + num[len(prefix.group(0)):].zfill(6)
    return num.zfill(8)


def _fetch(url):
    if "://" not in url:
        try:
            return http_get("https://" + url)
        except Exception:
            return http_get("http://" + url)
    return http_get(url)


def scan_site(website, good_words, bad_words):
    out = {"ok": False, "final_domain": "", "emails": [], "company_number": "", "linkedin": "",
           "facebook": "", "instagram": "", "abn": "", "site_name": "", "good_hits": 0, "bad_hits": 0}
    try:
        final_url, page = _fetch(website)
    except Exception:
        return out
    out["ok"] = True
    out["final_domain"] = domain_of(final_url)
    m = OG_NAME.search(page) or TITLE.search(page)
    if m:
        out["site_name"] = " ".join(htmllib.unescape(next((g for g in m.groups() if g), "")).split())[:120]
    pages = [page]
    host = urllib.parse.urlparse(final_url).netloc
    subs = []
    for href in HREF.findall(page):
        url = urllib.parse.urljoin(final_url, href)
        p = urllib.parse.urlparse(url)
        if p.netloc == host and SUBPAGE.search(p.path) and url not in subs:
            subs.append(url)
    for url in subs[:3]:
        try:
            pages.append(http_get(url)[1])
        except Exception:
            pass
    emails, texts = [], []
    for pg in pages:
        found = MAILTO.findall(pg) + [_cf_decode(h) for h in CFEMAIL.findall(pg)]
        text = _text(pg)
        texts.append(text)
        found += EMAIL.findall(text)
        for e in found:
            e = urllib.parse.unquote(e).strip().strip(".").lower()
            if EMAIL.fullmatch(e) and not BAD_EMAIL.search(e) and e not in emails:
                emails.append(e)
        for field, rx in (("linkedin", LINKEDIN), ("facebook", FACEBOOK), ("instagram", INSTAGRAM)):
            if not out[field]:
                m = rx.search(pg)
                out[field] = m.group(0) if m else ""
    full = " ".join(texts).lower()
    out["emails"] = emails[:10]
    out["company_number"] = _company_number(" ".join(texts))
    m = ABN.search(" ".join(texts))
    out["abn"] = re.sub(r"\D", "", m.group(1)) if m else ""
    out["good_hits"] = sum(full.count(w.lower()) for w in good_words)
    out["bad_hits"] = sum(full.count(w.lower()) for w in bad_words)
    return out


def site_type(scan):
    if not scan.get("ok"):
        return "no-site"
    g, b = scan["good_hits"], scan["bad_hits"]
    if g == 0 and b == 0:
        return "unclear"
    if b == 0 or g >= b * 2:
        return "match"
    if g == 0:
        return "wrong-type"
    return "mixed"


def run_sites(cfg, rdir, workers=16):
    firms = read_csv(rdir / "1-firms.csv")
    cache = Cache(rdir / "cache" / "sites.jsonl")
    good, bad = cfg.get("site_good_words", []), cfg.get("site_bad_words", [])
    todo = [f for f in firms if f["website"] and f["website"] not in cache]
    log(f"{len(firms)} firms, {len(todo)} websites to visit ({len(firms) - len(todo)} done before or no site).")
    with ThreadPoolExecutor(workers) as pool:
        futures = {pool.submit(scan_site, f["website"], good, bad): f["website"] for f in todo}
        for i, fut in enumerate(as_completed(futures), 1):
            try:
                cache.set(futures[fut], fut.result())
            except Exception:
                cache.set(futures[fut], {"ok": False})
            if i % 50 == 0:
                log(f"  {i}/{len(todo)} sites visited")
    rows = []
    for f in firms:
        scan = cache.get(f["website"], {"ok": False}) if f["website"] else {"ok": False}
        domain = f["domain"] or scan.get("final_domain", "")
        own = [e for e in scan.get("emails", []) if domain and e.endswith("@" + domain)]
        rows.append({**f, "domain": domain, "site_type": site_type(scan) if f["website"] else "no-site",
                     "site_emails": json.dumps(own or scan.get("emails", [])[:3]),
                     "company_number_site": scan.get("company_number", ""),
                     "abn": scan.get("abn", ""), "site_name": scan.get("site_name", ""),
                     "linkedin": scan.get("linkedin", ""), "facebook": scan.get("facebook", ""),
                     "instagram": scan.get("instagram", "")})
    write_csv(rdir / "2-sites.csv", rows)
    counts = {}
    for r in rows:
        counts[r["site_type"]] = counts.get(r["site_type"], 0) + 1
    log(f"Website check done: {counts}. "
        f"{sum(1 for r in rows if r['site_emails'] != '[]')} with an email, "
        f"{sum(1 for r in rows if r['company_number_site'])} with a UK company number, "
        f"{sum(1 for r in rows if r['abn'])} with an ABN.")
