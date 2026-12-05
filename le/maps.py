"""Step 1 (maps) and step 2 (clean): Google Maps search with gosom/google-maps-scraper, then filtering.

On Windows the engine runs in Docker (the Windows binary of v1.18.1 crashes: gosom issue #322).
On Linux and macOS the release binary is downloaded on first use.
"""
import json
import os
import platform
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

from .common import ROOT, domain_of, log, read_csv, write_csv

VERSION = "1.18.1"
IMAGE = f"gosom/google-maps-scraper:v{VERSION}"
BIN_DIR = ROOT / "bin"
ASSETS = {"Linux": f"google_maps_scraper-{VERSION}-linux-amd64",
          "Darwin": f"google_maps_scraper-{VERSION}-darwin-amd64"}
DEPTHS = {"quick": 4, "standard": 10, "deep": 20}  # scroll steps; about 5-6 places per step
DOCKER_DESKTOP = [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker/Docker/Docker Desktop.exe",
                  Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Docker/Docker/Docker Desktop.exe"]

FIRM_COLUMNS = ["name", "website", "domain", "phone", "address", "suburb", "state", "postcode", "area", "category",
                "rating", "reviews", "maps_link", "place_id", "search", "source"]
AU_STATES = {"new south wales": "NSW", "victoria": "VIC", "queensland": "QLD", "western australia": "WA",
             "south australia": "SA", "tasmania": "TAS", "australian capital territory": "ACT",
             "northern territory": "NT"}
STATE_CODES = set(AU_STATES.values())


def queries(cfg):
    areas = cfg.get("areas") or [""]
    out = []
    for kw in cfg["keywords"]:
        for area in areas:
            place = f"{area}, {cfg['city']}" if area else cfg["city"]
            out.append(f"{kw} in {place} #!#{kw} | {area or cfg['city']}")
    return out


def _docker_up():
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def _ensure_docker():
    if not shutil.which("docker"):
        raise SystemExit("Docker Desktop is needed on Windows. Install it from docker.com, start it, then retry.")
    if _docker_up():
        return
    app = next((p for p in DOCKER_DESKTOP if p.exists()), None)
    if not app:
        raise SystemExit("Docker isn't running. Start Docker Desktop, then retry.")
    log("Starting Docker Desktop...")
    subprocess.Popen([str(app)])
    for _ in range(40):
        time.sleep(5)
        if _docker_up():
            return
    raise SystemExit("Docker Desktop didn't start within 3 minutes. Start it yourself, then retry.")


def _ensure_binary():
    name = ASSETS.get(platform.system())
    if not name:
        raise SystemExit(f"No engine build for {platform.system()}.")
    path = BIN_DIR / name
    if not path.exists():
        BIN_DIR.mkdir(exist_ok=True)
        url = f"https://github.com/gosom/google-maps-scraper/releases/download/v{VERSION}/{name}"
        log(f"Downloading google-maps-scraper v{VERSION} (one time, about 70 MB)...")
        urllib.request.urlretrieve(url, path.with_suffix(".part"))
        path.with_suffix(".part").replace(path)
        path.chmod(0o755)
    return path


def run_maps(cfg, rdir, depth="standard", concurrency=4, only_new=True):
    raw_dir = rdir / "raw"
    all_q = queries(cfg)
    done_file = raw_dir / "done-queries.txt"
    done = set(done_file.read_text(encoding="utf-8").splitlines()) if done_file.exists() else set()
    todo = [q for q in all_q if not (only_new and q in done)]
    log(f"{len(all_q)} searches in total, {len(all_q) - len(todo)} already done, {len(todo)} to run.")
    if not todo:
        return
    stamp = time.strftime("%Y%m%d-%H%M")
    out_name = f"maps-{stamp}.csv"
    (raw_dir / f"maps-{stamp}.queries.txt").write_text("\n".join(todo) + "\n", encoding="utf-8")
    args = ["-input", f"maps-{stamp}.queries.txt", "-results", out_name,
            "-depth", str(DEPTHS.get(depth, depth)), "-c", str(concurrency),
            "-lang", "en", "-exit-on-inactivity", "3m"]
    if platform.system() == "Windows":
        _ensure_docker()
        cmd = ["docker", "run", "--rm", "--name", f"gmaps-{stamp}", "-v", f"{raw_dir}:/work", "-w", "/work",
               "-v", "gmaps-playwright-cache:/opt", IMAGE] + args
        log(f"Using the Docker engine ({IMAGE}). The first run downloads it (about 1 GB).")
    else:
        cmd = [str(_ensure_binary())] + args
    log(f"Searching Google Maps. Progress is in runs/{cfg['name']}/raw/maps-{stamp}.engine.log")
    with open(raw_dir / f"maps-{stamp}.engine.log", "w", encoding="utf-8") as engine_log:
        proc = subprocess.run(cmd, cwd=raw_dir, stdout=engine_log, stderr=subprocess.STDOUT)
    log(f"Engine finished (exit code {proc.returncode}).")
    # Mark searches as done only if they produced output, so failed ones run again next time.
    found = set()
    try:
        for r in read_csv(raw_dir / out_name):
            found.add(r.get("input_id", ""))
    except SystemExit:
        pass
    newly = [q for q in todo if q.split("#!#", 1)[1] in found]
    with open(done_file, "a", encoding="utf-8") as f:
        for q in newly:
            f.write(q + "\n")
    log(f"{len(newly)} of {len(todo)} searches returned places. Rerun `maps` to retry the rest.")


def _rx(words):
    return re.compile("|".join(words), re.I) if words else None


def _state_from(text):
    """'Parramatta NSW' -> 'NSW' (Australian areas only)."""
    last = (text or "").replace(",", " ").split()
    return last[-1].upper() if last and last[-1].upper() in STATE_CODES else ""


def clean(cfg, rdir):
    from .websearch import web_rows
    keep, drop, chains = _rx(cfg.get("keep_categories")), _rx(cfg.get("drop_categories")), _rx(cfg.get("chains"))
    rows, by_domain, seen = [], {}, set()
    skipped = {"closed": 0, "category": 0, "chain": 0, "duplicate": 0}
    raw_files = sorted((rdir / "raw").glob("maps-*.csv"))
    web_files = sorted((rdir / "raw").glob("websearch-*.csv"))
    if not raw_files and not web_files:
        raise SystemExit("No results yet. Run the `maps` step (and/or `websearch`) first.")
    for raw in raw_files:
        for r in read_csv(raw):
            name, cat = (r.get("title") or "").strip(), (r.get("category") or "").strip()
            if not name:
                continue
            if "closed" in (r.get("status") or "").lower():
                skipped["closed"] += 1
                continue
            if (keep and not keep.search(cat + " " + name)) or (drop and drop.search(cat)):
                skipped["category"] += 1
                continue
            if chains and chains.search(name):
                skipped["chain"] += 1
                continue
            website = (r.get("website") or "").strip()
            domain = domain_of(website)
            key = domain or r.get("place_id") or name.lower()
            if key in seen:
                skipped["duplicate"] += 1
                continue
            seen.add(key)
            try:
                addr = json.loads(r.get("complete_address") or "{}") or {}
            except ValueError:
                addr = {}
            search = r.get("input_id", "")
            area = search.split("|", 1)[1].strip() if "|" in search else ""
            state = AU_STATES.get((addr.get("state") or "").lower(), addr.get("state", "")) or _state_from(area)
            row = {
                "name": name, "website": website, "domain": domain, "phone": r.get("phone", ""),
                "address": r.get("address", ""), "suburb": addr.get("city", ""), "state": state,
                "postcode": addr.get("postal_code", ""), "area": area, "category": cat,
                "rating": r.get("review_rating", ""), "reviews": r.get("review_count", ""),
                "maps_link": r.get("link", ""), "place_id": r.get("place_id", ""), "search": search,
                "source": "maps",
            }
            rows.append(row)
            if domain:
                by_domain[domain] = row
    web_new = web_dupe = 0
    for w in web_rows(cfg, rdir, keep):
        if chains and chains.search(w["name"]):
            skipped["chain"] += 1
            continue
        if w["domain"] in by_domain:
            by_domain[w["domain"]]["source"] = "maps+web"
            web_dupe += 1
            continue
        w["state"] = _state_from(w["area"])
        rows.append(w)
        by_domain[w["domain"]] = w
        web_new += 1
    write_csv(rdir / "1-firms.csv", rows, FIRM_COLUMNS)
    with_site = sum(1 for r in rows if r["domain"])
    log(f"{len(rows)} firms kept ({with_site} with their own website). "
        f"From web search: {web_new} new, {web_dupe} already found on Maps. Skipped: {skipped}")
