"""Step 4 (companies): match each firm to Companies House for its directors, status and size.

Free API key: https://developer.company-information.service.gov.uk/ (put it in .env as COMPANIES_HOUSE_KEY).
Limit is 600 requests per 5 minutes; this step stays under it.
"""
import base64
import json
import os
import threading
import time
import urllib.error
import urllib.parse
from difflib import SequenceMatcher

from .common import Cache, http_json, log, norm_company, read_csv, write_csv

API = "https://api.company-information.service.gov.uk"
_lock = threading.Lock()
_last = [0.0]


def _get(path, params=None):
    key = os.environ.get("COMPANIES_HOUSE_KEY", "").strip()
    if not key:
        raise SystemExit("Put your Companies House API key in .env as COMPANIES_HOUSE_KEY (see README).")
    auth = base64.b64encode(f"{key}:".encode()).decode()
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    for attempt in range(5):
        with _lock:
            wait = 0.55 - (time.time() - _last[0])
            if wait > 0:
                time.sleep(wait)
            _last[0] = time.time()
        try:
            return http_json(url, headers={"Authorization": f"Basic {auth}"})
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code == 401:
                raise SystemExit("Companies House rejected the API key. Check COMPANIES_HOUSE_KEY in .env.")
            if e.code == 429:
                log("  Companies House rate limit hit, waiting 60 s...")
                time.sleep(60)
                continue
            time.sleep(3 * (attempt + 1))
        except Exception:
            time.sleep(3 * (attempt + 1))
    return None


def size_band(accounts_type, status):
    t = (accounts_type or "").lower()
    if status and status != "active":
        return status
    if t == "micro-entity":
        return "micro"
    if t == "dormant":
        return "dormant"
    if t in ("full", "medium", "group", "audited-abridged", "audit-exemption-subsidiary"):
        return "medium+"
    if t:
        return "small"
    return "unknown"


def _district(postcode):
    return (postcode or "").upper().split(" ")[0].strip()


def find_company(name, postcode):
    """Best name match from a Companies House search -> (company number, score) or ('', 0)."""
    res = _get("/search/companies", {"q": name, "items_per_page": 10}) or {}
    target, best = norm_company(name), ("", 0.0)
    for item in res.get("items", []):
        score = SequenceMatcher(None, target, norm_company(item.get("title", ""))).ratio()
        if item.get("company_status") == "active":
            score += 0.03
        if postcode and _district(postcode) == _district((item.get("address") or {}).get("postal_code", "")):
            score += 0.15
        if score > best[1]:
            best = (item.get("company_number", ""), score)
    return best if best[1] >= 0.85 else ("", round(best[1], 2))


def _person(officer):
    """'SMITH, John Paul' -> first/last names."""
    raw = officer.get("name", "")
    last, _, rest = raw.partition(",")
    first = rest.split()[0] if rest.split() else ""
    return {"first": first.strip().title(), "last": last.strip().title(),
            "full": f"{first.strip().title()} {last.strip().title()}".strip(),
            "role": officer.get("officer_role", ""), "appointed": officer.get("appointed_on", "")}


def company_details(number):
    prof = _get(f"/company/{number}") or {}
    if not prof:
        return None
    officers = _get(f"/company/{number}/officers", {"items_per_page": 50}) or {}
    directors = [_person(o) for o in officers.get("items", [])
                 if not o.get("resigned_on") and o.get("officer_role") in ("director", "llp-designated-member",
                                                                            "llp-member")]
    directors.sort(key=lambda d: d["appointed"] or "9999")  # longest-serving first: usually the owner
    acc = ((prof.get("accounts") or {}).get("last_accounts") or {}).get("type", "")
    return {"company_number": number, "legal_name": prof.get("company_name", ""),
            "company_status": prof.get("company_status", ""), "incorporated": prof.get("date_of_creation", ""),
            "sic_codes": ",".join(prof.get("sic_codes") or []), "accounts_type": acc,
            "size_band": size_band(acc, prof.get("company_status")), "directors": directors}


def run_companies(cfg, rdir):
    firms = read_csv(rdir / "2-sites.csv")
    cache = Cache(rdir / "cache" / "companies.jsonl")
    skip_types = set(cfg.get("skip_site_types", []))
    todo = [f for f in firms if f["site_type"] not in skip_types]
    log(f"{len(todo)} firms to look up on Companies House "
        f"({len(firms) - len(todo)} skipped as {sorted(skip_types)}).")
    for i, f in enumerate(todo, 1):
        key = f["domain"] or f["place_id"] or f["name"]
        if key in cache:
            continue
        number, how, score = f.get("company_number_site", ""), "website", 1.0
        details = company_details(number) if number else None
        if not details:
            number, score = find_company(f["name"], f["postcode"])
            how = "name-search" if number else "none"
            details = company_details(number) if number else None
        cache.set(key, {"how": how if details else "none", "score": score, "details": details})
        if i % 25 == 0:
            log(f"  {i}/{len(todo)} looked up")
    rows = []
    for f in firms:
        hit = cache.get(f["domain"] or f["place_id"] or f["name"]) or {}
        d = hit.get("details") or {}
        rows.append({**f, "ch_match": hit.get("how", "skipped"), "ch_score": hit.get("score", ""),
                     "company_number": d.get("company_number", ""), "legal_name": d.get("legal_name", ""),
                     "company_status": d.get("company_status", ""), "incorporated": d.get("incorporated", ""),
                     "sic_codes": d.get("sic_codes", ""), "accounts_type": d.get("accounts_type", ""),
                     "size_band": d.get("size_band", ""), "directors": json.dumps(d.get("directors", []))})
    write_csv(rdir / "3-companies.csv", rows)
    matched = [r for r in rows if r["company_number"]]
    bands = {}
    for r in matched:
        bands[r["size_band"]] = bands.get(r["size_band"], 0) + 1
    log(f"Matched {len(matched)} of {len(todo)} firms to Companies House. Size bands: {bands}")
