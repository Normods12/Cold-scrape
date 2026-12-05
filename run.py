"""Lead engine: Google Maps -> website check -> Companies House directors -> owner emails -> send-ready CSV.

  python run.py <niche> maps [--depth quick|standard|deep] [--concurrency 4]
  python run.py <niche> websearch     (second source: web search results -> firm websites)
  python run.py <niche> clean
  python run.py <niche> sites
  python run.py <niche> companies
  python run.py <niche> emails [--import verifier-results.csv]
  python run.py <niche> export [--guesses] [--no-micro] [--suppress file.csv]
  python run.py <niche> firms [--website-only]   (company list, no personal emails)
  python run.py <niche> all          (the niche file's "steps" in order; each resumes where it stopped)
  python run.py <niche> status

<niche> is a file name in niches/ without .json, e.g. uk-commercial-cleaning-london or au-commercial-cleaning.
"""
import argparse

from le import common
from le.common import load_env, load_niche, log, read_csv, run_dir
from le import maps, sites, companies, emails, export, websearch

STEPS = ["maps", "websearch", "clean", "sites", "companies", "emails", "export", "firms"]
DEFAULT_ALL = ["maps", "clean", "sites", "companies", "emails", "export"]


def status(rdir):
    for name in ["1-firms.csv", "2-sites.csv", "3-companies.csv", "4-people.csv"] + \
            [p.name for p in rdir.glob("leads-*.csv")]:
        p = rdir / name
        log(f"  {name:<40} {len(read_csv(p)) if p.exists() else '-'} rows")
    done = rdir / "raw" / "done-queries.txt"
    log(f"  Maps searches done: {len(done.read_text(encoding='utf-8').splitlines()) if done.exists() else 0}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("niche")
    ap.add_argument("step", choices=STEPS + ["all", "status"])
    ap.add_argument("--depth", default="standard")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--workers", type=int, default=16, help="parallel website visits")
    ap.add_argument("--import", dest="import_file", help="verifier results CSV to load (emails step)")
    ap.add_argument("--guesses", action="store_true", help="export unverified guesses too")
    ap.add_argument("--no-micro", action="store_true", help="leave out micro-entity companies")
    ap.add_argument("--suppress", action="append", default=[], help="extra suppression file (emails/domains)")
    ap.add_argument("--website-only", action="store_true", help="firms step: leave out firms with no website")
    a = ap.parse_args()

    load_env()
    cfg = load_niche(a.niche)
    rdir = run_dir(a.niche)
    steps = cfg.get("steps", DEFAULT_ALL) if a.step == "all" else [a.step]
    if a.step == "status":
        return status(rdir)
    common.LOG_FILE = rdir / "run.log"
    for step in steps:
        log(f"=== STEP START: {step} ===")
        try:
            run_step(step, a, cfg, rdir)
        except SystemExit as e:
            if e.code not in (None, 0):
                log(f"=== STEP FAILED: {step} === {e.code}")
            raise
        except Exception as e:
            log(f"=== STEP FAILED: {step} === {type(e).__name__}: {e}")
            raise
        log(f"=== STEP DONE: {step} ===")
    log("=== ALL DONE ===" if a.step == "all" else f"=== FINISHED: {a.step} ===")


def run_step(step, a, cfg, rdir):
    if step == "maps":
        maps.run_maps(cfg, rdir, a.depth, a.concurrency)
    elif step == "websearch":
        websearch.run_websearch(cfg, rdir)
    elif step == "clean":
        maps.clean(cfg, rdir)
    elif step == "sites":
        sites.run_sites(cfg, rdir, a.workers)
    elif step == "companies":
        companies.run_companies(cfg, rdir)
    elif step == "emails":
        if a.import_file:
            emails.import_results(rdir, a.import_file)
        emails.run_emails(cfg, rdir)
    elif step == "export":
        st = ("ok", "catch_all", "guess") if a.guesses else ("ok", "catch_all")
        export.run_export(cfg, rdir, st, not a.no_micro, a.suppress)
    elif step == "firms":
        export.run_firms(cfg, rdir, a.website_only)


if __name__ == "__main__":
    main()
