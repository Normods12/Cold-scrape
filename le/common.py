"""Shared helpers: paths, .env, niche config, CSV files, caches, web requests."""
import csv
import json
import os
import re
import sys
import threading
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
csv.field_size_limit(10**9)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Hosts that are not the firm's own website (no email patterns can be built on them).
NOT_OWN_SITE = ("facebook.com", "instagram.com", "linkedin.com", "twitter.com", "x.com", "yell.com",
                "checkatrade.com", "google.com", "business.site", "wixsite.com", "godaddysites.com",
                "sites.google.com", "youtube.com", "bark.com", "trustpilot.com", "yelp.", "mybusiness",
                "square.site", "webnode", "weebly.com", "jimdosite.com", "squarespace.com", "linktr.ee")


LOG_FILE = None  # set by run.py to runs/<niche>/run.log


def log(msg):
    print(msg, flush=True)
    if LOG_FILE:
        import time
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            for line in str(msg).splitlines() or [""]:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")


def load_env():
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_niche(name):
    path = ROOT / "niches" / f"{name}.json"
    if not path.exists():
        options = ", ".join(p.stem for p in (ROOT / "niches").glob("*.json"))
        raise SystemExit(f"No niche file niches/{name}.json. Available: {options}")
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["name"] = name
    return cfg


def run_dir(name):
    d = ROOT / "runs" / name
    (d / "cache").mkdir(parents=True, exist_ok=True)
    (d / "raw").mkdir(exist_ok=True)
    return d


def read_csv(path):
    path = Path(path)
    if not path.exists():
        raise SystemExit(f"Missing {path}. Run the earlier step first.")
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, columns=None):
    path = Path(path)
    if columns is None:
        columns = []
        for r in rows:
            for k in r:
                if k not in columns:
                    columns.append(k)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


class Cache:
    """Append-only JSON-lines cache, so a stopped run picks up where it left off."""

    def __init__(self, path):
        self.path = Path(path)
        self.data = {}
        self.lock = threading.Lock()
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    item = json.loads(line)
                    self.data[item["k"]] = item["v"]
                except (ValueError, KeyError):
                    pass

    def __contains__(self, key):
        return key in self.data

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        with self.lock:
            self.data[key] = value
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"k": key, "v": value}, ensure_ascii=False) + "\n")


def http_get(url, headers=None, timeout=12, limit=800_000):
    """-> (final url, text). Raises on network errors."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-GB,en", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.geturl(), r.read(limit).decode("utf-8", errors="replace")


def http_json(url, headers=None, timeout=20):
    return json.loads(http_get(url, headers=headers, timeout=timeout, limit=5_000_000)[1])


def domain_of(url):
    if not url:
        return ""
    if "://" not in url:
        url = "http://" + url
    host = urllib.parse.urlparse(url).netloc.lower().split(":")[0]
    host = host[4:] if host.startswith("www.") else host
    if not host or any(h in host for h in NOT_OWN_SITE):
        return ""
    return host


def norm_company(name):
    """Company name for matching: lower case, no Ltd/Limited/punctuation."""
    s = (name or "").lower().replace("&", " and ")
    s = re.sub(r"\b(ltd|limited|llp|plc|uk|the|co|company|services|service|group)\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def as_list(value):
    """Columns that hold lists are stored as JSON text in the CSVs."""
    if not value:
        return []
    try:
        out = json.loads(value)
        return out if isinstance(out, list) else []
    except ValueError:
        return []
