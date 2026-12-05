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
