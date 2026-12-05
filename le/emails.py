"""Step 5 (emails): build likely owner emails from director names + the firm's domain, and verify them.

Verification uses MillionVerifier when MILLIONVERIFIER_API_KEY is in .env: it stops at the first
deliverable address per person, and stops early on catch-all domains, to save credits.
Without a key it picks the most likely pattern (marked "guess") and writes to-verify.csv, which you
can upload to any bulk verifier and bring back with:  python run.py <niche> emails --import results.csv
"""
import json
import os
import re
import unicodedata
import urllib.parse

from .common import Cache, as_list, http_json, log, read_csv, write_csv

GENERIC_ORDER = ["info", "hello", "enquiries", "enquiry", "contact", "office", "sales", "admin", "accounts"]
STATUS_MAP = {"ok": "ok", "valid": "ok", "deliverable": "ok", "good": "ok",
              "catch_all": "catch_all", "catch-all": "catch_all", "catchall": "catch_all", "accept_all": "catch_all",
              "accept all": "catch_all", "accept-all": "catch_all", "risky": "catch_all",
              "invalid": "invalid", "bad": "invalid", "undeliverable": "invalid", "disposable": "invalid",
              "unknown": "unknown"}


def _ascii(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]", "", s)


def patterns(first, last, domain):
    f, l = _ascii(first), _ascii(last)
    if not f or not domain:
        return []
    out = [f"{f}@{domain}"]
    if l:
        out += [f"{f}.{l}@{domain}", f"{f}{l}@{domain}", f"{f[0]}{l}@{domain}", f"{f[0]}.{l}@{domain}",
                f"{l}@{domain}"]
    return out


class Verifier:
    def __init__(self, rdir):
        self.key = os.environ.get("MILLIONVERIFIER_API_KEY", "").strip()
        self.results = Cache(rdir / "cache" / "verify.jsonl")
        self.mx = Cache(rdir / "cache" / "mx.jsonl")
        self.used = 0

    def has_mx(self, domain):
        if domain not in self.mx:
            try:
                res = http_json(f"https://dns.google/resolve?name={urllib.parse.quote(domain)}&type=MX")
                self.mx.set(domain, bool(res.get("Answer")))
            except Exception:
                return True  # don't drop a firm because the DNS lookup failed
        return self.mx.get(domain)

    def status(self, email):
        """'ok' | 'catch_all' | 'invalid' | 'unknown' | None (not checked and no API key)."""
        if email in self.results:
            return self.results.get(email)
        if not self.key:
            return None
        try:
            res = http_json("https://api.millionverifier.com/api/v3/?" + urllib.parse.urlencode(
                {"api": self.key, "email": email, "timeout": 20}), timeout=40)
        except Exception:
            return "unknown"
        if res.get("error"):
            if "credit" in str(res["error"]).lower() or "api" in str(res["error"]).lower():
                raise SystemExit(f"MillionVerifier error: {res['error']}")
            return "unknown"
        self.used += 1
        st = STATUS_MAP.get(str(res.get("result", "")).lower(), "unknown")
        self.results.set(email, st)
        return st


def pick(cands, ver, catch_all_domains, domain):
    """Choose one address from candidates in order -> (email, status) or ('', '')."""
    if not cands:
        return "", ""
    if domain in catch_all_domains:
        return cands[0], "catch_all"
    unknown = ""
    for e in cands:
        st = ver.status(e)
        if st is None:
            return cands[0], "guess"
        if st == "ok":
            return e, "ok"
        if st == "catch_all":
            catch_all_domains.add(domain)
            return cands[0], "catch_all"
        if st == "unknown" and not unknown:
            unknown = e
    return (unknown, "unknown") if unknown else ("", "")


def import_results(rdir, path):
    rows = read_csv(path)
    if not rows:
        raise SystemExit("That file is empty.")
    cols = list(rows[0].keys())
    ecol = next((c for c in cols if c.lower().strip() in ("email", "email address", "e-mail")), None) \
        or next((c for c in cols if "email" in c.lower()), None)
    scol = next((c for c in cols if c.lower().strip() in ("result", "status", "quality", "verification",
                                                          "email status", "verdict")), None)
    if not ecol or not scol:
        raise SystemExit(f"Couldn't find the email and result columns in {cols}.")
    cache, n = Cache(rdir / "cache" / "verify.jsonl"), 0
    for r in rows:
        email = (r.get(ecol) or "").strip().lower()
        if email:
            cache.set(email, STATUS_MAP.get((r.get(scol) or "").strip().lower(), "unknown"))
            n += 1
    log(f"Imported {n} verification results from {path}. Now run the emails step again.")


def run_emails(cfg, rdir, max_people=2):
    firms = read_csv(rdir / "3-companies.csv")
    skip_types = set(cfg.get("skip_site_types", []))
    ver = Verifier(rdir)
    log("Verifying with MillionVerifier." if ver.key else
        "No MILLIONVERIFIER_API_KEY in .env: emails are best guesses and to-verify.csv lists every candidate.")
    catch_all, rows, to_verify = set(), [], []
    for i, f in enumerate(firms, 1):
        if f["site_type"] in skip_types or (f.get("company_status") and f["company_status"] != "active"):
            continue
        domain = f["domain"]
        if domain and not ver.has_mx(domain):
            domain = ""
        directors = as_list(f.get("directors"))[:max_people]
        found = False
        for d in directors:
            cands = patterns(d["first"], d["last"], domain)
            to_verify += cands
            email, st = pick(cands, ver, catch_all, domain)
            rows.append({**f, "first_name": d["first"], "last_name": d["last"], "full_name": d["full"],
                         "role": "Director", "email": email, "email_type": "personal" if email else "",
                         "email_status": st})
            found = found or st in ("ok", "catch_all", "guess")
        if not found:  # fall back to the firm's own generic address
            site = [e for e in as_list(f.get("site_emails")) if not domain or e.endswith("@" + domain)]
            site.sort(key=lambda e: GENERIC_ORDER.index(e.split("@")[0]) if e.split("@")[0] in GENERIC_ORDER else 99)
            if site:
                st = ver.status(site[0]) or "guess"
                if st == "guess":
                    to_verify.append(site[0])
                first = directors[0] if directors else {"first": "", "last": "", "full": ""}
                rows.append({**f, "first_name": first["first"], "last_name": first["last"],
                             "full_name": first["full"], "role": "Director" if directors else "",
                             "email": site[0], "email_type": "generic", "email_status": st})
        if i % 50 == 0:
            log(f"  {i}/{len(firms)} firms done ({ver.used} verifier credits used)")
    write_csv(rdir / "4-people.csv", rows)
    if not ver.key:
        write_csv(rdir / "to-verify.csv", [{"email": e} for e in dict.fromkeys(to_verify)], ["email"])
    counts = {}
    for r in rows:
        counts[r["email_status"] or "none"] = counts.get(r["email_status"] or "none", 0) + 1
    log(f"{len(rows)} people/addresses. Email status: {counts}. Verifier credits used this run: {ver.used}")
