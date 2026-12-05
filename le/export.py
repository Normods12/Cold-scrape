"""Step 6 (export): final send-ready CSV, filtered, de-duplicated and checked against suppression lists."""
import re
from pathlib import Path

from .common import ROOT, log, read_csv, write_csv

COLUMNS = ["email", "first_name", "last_name", "full_name", "role", "company_name", "legal_name", "website",
           "phone", "area", "city", "category", "rating", "reviews", "company_number", "size_band",
           "incorporated", "site_type", "email_type", "email_status", "linkedin", "maps_link"]


def _suppressed(paths):
    emails, domains = set(), set()
    for p in paths:
        p = Path(p) if Path(p).is_absolute() else ROOT / p
        if not p.exists():
            log(f"  Suppression file not found, skipped: {p}")
            continue
        for token in re.findall(r"[A-Za-z0-9._%+@-]+\.[A-Za-z]{2,}", p.read_text(encoding="utf-8", errors="replace")):
            token = token.lower().lstrip("@")
            (emails if "@" in token else domains).add(token)
    return emails, domains


def run_export(cfg, rdir, statuses=("ok", "catch_all"), include_micro=True, suppress=()):
    rows = read_csv(rdir / "4-people.csv")
    sup_emails, sup_domains = _suppressed(list(cfg.get("suppression_files", [])) + list(suppress))
    out, seen, dropped = [], set(), {}

    def drop(reason):
        dropped[reason] = dropped.get(reason, 0) + 1

    for r in rows:
        email = (r.get("email") or "").lower()
        if not email:
            drop("no email"); continue
        if r["email_status"] not in statuses:
            drop(f"status {r['email_status']}"); continue
        if not include_micro and r.get("size_band") == "micro":
            drop("micro company"); continue
        if email in sup_emails or email.split("@")[1] in sup_domains:
            drop("suppressed"); continue
        if email in seen:
            drop("duplicate"); continue
        seen.add(email)
        out.append({**r, "email": email, "company_name": r["name"], "city": cfg.get("city", "")})
    # Personal addresses first, then generic; within each, bigger firms first.
    rank = {"medium+": 0, "small": 1, "unknown": 2, "micro": 3}
    out.sort(key=lambda r: (r["email_type"] != "personal", rank.get(r.get("size_band"), 4)))
    path = rdir / f"leads-{cfg['name']}.csv"
    write_csv(path, out, COLUMNS)
    log(f"{len(out)} leads written to {path}")
    log(f"Not exported: {dropped}")


FIRM_COLUMNS = ["name", "site_name", "website", "domain", "phone", "address", "suburb", "state", "postcode",
                "category", "rating", "reviews", "site_type", "abn", "linkedin", "facebook", "instagram",
                "source", "maps_link", "search"]


def run_firms(cfg, rdir, website_only=False):
    """Company-level list with no personal emails: for niches where owner emails are found later."""
    rows = read_csv(rdir / "2-sites.csv")
    skip = set(cfg.get("skip_site_types", []))
    out, dropped = [], {}
    for r in rows:
        reason = ("type " + r["site_type"]) if r["site_type"] in skip else \
            "no website" if website_only and not r.get("domain") else ""
        if reason:
            dropped[reason] = dropped.get(reason, 0) + 1
            continue
        if r.get("source") == "web" and r.get("site_name"):
            r = {**r, "name": r["site_name"].split("|")[0].split(" - ")[0].strip() or r["name"]}
        out.append(r)
    order = {"match": 0, "mixed": 1, "unclear": 2, "no-site": 3}
    out.sort(key=lambda r: (order.get(r["site_type"], 4), not r.get("domain"), r.get("state", ""), r["name"].lower()))
    path = rdir / f"firms-{cfg['name']}.csv"
    write_csv(path, out, FIRM_COLUMNS)
    by_state, by_type, by_src = {}, {}, {}
    for r in out:
        by_state[r.get("state") or "?"] = by_state.get(r.get("state") or "?", 0) + 1
        by_type[r["site_type"]] = by_type.get(r["site_type"], 0) + 1
        by_src[r.get("source") or "maps"] = by_src.get(r.get("source") or "maps", 0) + 1
    log(f"{len(out)} firms written to {path} ({sum(1 for r in out if r.get('domain'))} with a website)")
    log(f"By type: {by_type}  By source: {by_src}  By state: {by_state}")
    log(f"Not exported: {dropped}")
