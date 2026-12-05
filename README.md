# Cold-scrape: lead engine

Builds a send-ready cold email list of **business owners** from Google Maps, for any niche and city. In the UK it finds owners' names through Companies House.

```
Google Maps -> filter -> website check -> Companies House directors -> owner emails + verification -> final CSV
```

The first niche set up is **commercial cleaning companies in London** (`niches/uk-commercial-cleaning-london.json`).

- **Language:** Python 3.10+, standard library only. Nothing to `pip install`.
- **Google Maps engine:** [gosom/google-maps-scraper](https://github.com/gosom/google-maps-scraper) v1.18.1 (MIT). On Windows it runs in Docker. On Linux and macOS it downloads its own binary on first use.

---

## Contents

1. [Setup on a new machine](#1-setup-on-a-new-machine)
2. [Running it](#2-running-it)
3. [What each step does](#3-what-each-step-does)
4. [Output files](#4-output-files)
5. [Monitoring a run (for AI agents and humans)](#5-monitoring-a-run-for-ai-agents-and-humans)
6. [Problems and fixes](#6-problems-and-fixes)
7. [Verifying emails](#7-verifying-emails)
8. [Adding a new niche or city](#8-adding-a-new-niche-or-city)
9. [Project layout](#9-project-layout)

---

## 1. Setup on a new machine

1. **Python 3.10 or newer.** On Windows, get it from python.org and tick **"Add python.exe to PATH"** during install. Check with `python --version`.
2. **Docker Desktop**, Windows only. Install it from docker.com and **start it before running**. The first Maps run downloads the engine image (about 1 GB).
3. **Get the code:**
   ```
   git clone https://github.com/Normods12/Cold-scrape.git
   cd Cold-scrape
   ```
4. **Add the keys.** Copy `.env.example` to `.env`, then fill it in:

   | Key | Needed? | Where to get it |
   |---|---|---|
   | `COMPANIES_HOUSE_KEY` | Yes, for UK niches | Free. Register at https://developer.company-information.service.gov.uk/, create an application, then add a **REST** API key |
   | `MILLIONVERIFIER_API_KEY` | Optional | https://app.millionverifier.com/api. Paid per check. Without it, see [section 7](#7-verifying-emails) |

   `.env` is in `.gitignore`. Never commit it.

---

## 2. Running it

All commands are run from the repo folder. `<niche>` is a file name in `niches/` without `.json`.

**Everything in order:**
```
python run.py uk-commercial-cleaning-london all
```

**One step at a time:**
```
python run.py uk-commercial-cleaning-london maps        # Google Maps search (slowest: hours)
python run.py uk-commercial-cleaning-london clean
python run.py uk-commercial-cleaning-london sites
python run.py uk-commercial-cleaning-london companies
python run.py uk-commercial-cleaning-london emails
python run.py uk-commercial-cleaning-london export
python run.py uk-commercial-cleaning-london status      # row counts so far
```

**Options:**

| Option | Step | Meaning |
|---|---|---|
| `--depth quick\|standard\|deep` | maps | How far to scroll each search: about 20 / 55 / 110 places. Default `standard` |
| `--concurrency 4` | maps | Searches run in parallel. Lower it if the machine struggles |
| `--workers 16` | sites | Websites visited in parallel |
| `--import results.csv` | emails | Load results from a bulk email verifier |
| `--no-micro` | export | Leave out micro-entity companies, which usually have fewer than 10 staff |
| `--guesses` | export | Also export unverified guesses. Not recommended |
| `--suppress file.csv` | export | Skip any email or domain in this file. Can be repeated |

**Test small first:** copy the niche file to, for example, `niches/test.json`, keep 1 keyword and 2 areas, then run `python run.py test all`. It should finish in about 10–20 minutes.

**Resuming:** every step can be stopped (Ctrl+C) and run again. Finished work is cached in `runs/<niche>/cache/` and skipped. `maps` only repeats searches that returned nothing.

**Expected time for London cleaning:** 264 Maps searches (8 keywords × 33 boroughs) take about 3–6 hours. The website check takes minutes. Companies House takes about 1.5 s per firm. Emails take seconds to minutes.

---

## 3. What each step does

| Step | Reads | Writes | What it does |
|---|---|---|---|
| `maps` | niche file | `raw/maps-*.csv` | Searches Google Maps for every keyword in every area |
| `clean` | `raw/maps-*.csv` | `1-firms.csv` | Removes closed places, wrong categories (`drop_categories`), chains (`chains`) and duplicates (same domain or place) |
| `sites` | `1-firms.csv` | `2-sites.csv` | Visits the homepage plus up to 3 contact/about/team pages. Collects emails (including Cloudflare-hidden ones), the UK company number and the LinkedIn page. Counts `site_good_words` and `site_bad_words` to set `site_type` |
| `companies` | `2-sites.csv` | `3-companies.csv` | Looks up the company number from the website on Companies House. If there isn't one, searches by name, with a postcode bonus. Records status, SIC codes, accounts type, `size_band` and active directors, longest-serving first |
| `emails` | `3-companies.csv` | `4-people.csv` | For up to 2 directors per firm, builds `first@`, `first.last@`, `firstlast@`, `flast@`, `f.last@` and `last@`, then verifies them. If no owner email works, falls back to the site's generic address (info@, hello@, ...). Skips domains with no mail server |
| `export` | `4-people.csv` | `leads-<niche>.csv` | Keeps `ok` and `catch_all` emails, removes duplicates and suppressed contacts, and sorts personal emails and bigger firms first |

**`site_type` values:**
- `match`: right type.
- `mixed`: both kinds of words.
- `wrong-type`: only bad words. These are skipped by later steps.
- `unclear`: neither kind of word.
- `no-site`: no website, or it didn't load.

**`size_band` values**, from the last filed accounts: `micro`, `small`, `medium+`, `unknown` (no accounts yet), or the company status if it isn't active (`dissolved`, `liquidation`, ...).

**`email_status` values:**
- `ok`: verified deliverable.
- `catch_all`: the domain accepts every address, so this can't be confirmed.
- `unknown`: the verifier couldn't tell.
- `guess`: not verified.

---

## 4. Output files

Everything for a niche is in `runs/<niche>/`. This folder is in `.gitignore`.

```
runs/<niche>/
  run.log               <- timestamped log of every step: watch this
  raw/
    maps-<time>.csv               raw Google Maps results (grows while maps runs)
    maps-<time>.engine.log        Maps engine output
    maps-<time>.queries.txt       searches sent in that batch
    done-queries.txt              searches finished so far
  1-firms.csv  2-sites.csv  3-companies.csv  4-people.csv
  to-verify.csv         only when there's no verifier key
  leads-<niche>.csv     FINAL LIST
  cache/                resume data, safe to keep
```

Final CSV columns:
`email, first_name, last_name, full_name, role, company_name, legal_name, website, phone, area, city, category, rating, reviews, company_number, size_band, incorporated, site_type, email_type, email_status, linkedin, maps_link`

---

## 5. Monitoring a run (for AI agents and humans)

### Start the run so it can be watched

Run it in the background, or in its own terminal, and leave it running:
```
python run.py uk-commercial-cleaning-london all
```

### Where to look

| What | How |
|---|---|
| Overall progress | Read `runs/<niche>/run.log` (last 30 lines) |
| Row counts per step | `python run.py <niche> status` |
| Maps progress while the `maps` step runs | Count the rows in the newest `runs/<niche>/raw/maps-*.csv`. It should keep growing |
| Maps engine errors | Tail the newest `runs/<niche>/raw/maps-*.engine.log` |
| Docker engine alive (Windows) | `docker ps` should list a container named `gmaps-<time>` |

### Markers in `run.log`

Each line starts with a timestamp. Look for:

| Marker | Meaning |
|---|---|
| `=== STEP START: <step> ===` | A step began |
| `=== STEP DONE: <step> ===` | A step finished without errors |
| `=== STEP FAILED: <step> === <reason>` | A step stopped. See [section 6](#6-problems-and-fixes) |
| `=== ALL DONE ===` | `all` finished. The final list is `runs/<niche>/leads-<niche>.csv` |
| `  N/M sites visited`, `  N/M looked up`, `  N/M firms done` | Progress inside a step |

### Is it healthy?

- **maps:** the raw CSV grows every few minutes. If it hasn't grown for **15+ minutes** and `docker ps` shows no `gmaps-` container, the engine has stopped. Run `maps` again: it continues from where it stopped.
- **sites:** progress lines appear every 50 sites. It shouldn't take more than about 30 minutes for 2,000 firms.
- **companies:** progress lines appear every 25 firms, at about 1.5 s per firm. `rate limit hit, waiting 60 s` is normal, and it carries on by itself.
- **emails:** progress lines appear every 50 firms and show verifier credits used.
- When finished, `status` shows rows in `leads-<niche>.csv`.

### Rules for an agent monitoring the run

- **Do** rerun the step that failed after fixing the cause. Earlier steps don't need rerunning.
- **Do** report: the current step, its progress numbers, any `STEP FAILED` line, and the final lead count from the `export` step's summary line.
- **Don't** delete `runs/<niche>/cache/` or `raw/`. They hold paid and slow work.
- **Don't** edit `.env`, commit it, or print its contents.
- **Don't** start two runs of the same niche at once.
- **Don't** pass `--guesses` to export unless the user asks.

---

## 6. Problems and fixes

| Message or symptom | Cause | Fix |
|---|---|---|
| `Docker Desktop is needed on Windows` / `Docker isn't running` | Docker isn't installed or not started | Start Docker Desktop, wait until it says "running", then rerun `maps` |
| `maps` ends with `0 of N searches returned places` | Google blocked the engine, or there's no internet | Wait 30–60 min, then rerun with `--concurrency 2`. Check the engine log |
| Raw CSV stopped growing, no `gmaps-` container | Engine crashed (often Docker restarting or the PC sleeping) | Rerun `maps`. Turn off sleep on the machine |
| `No Google Maps results yet` | `clean` ran before `maps` produced anything | Run `maps` first |
| `Missing ...csv. Run the earlier step first.` | Steps run out of order | Run the step that writes that file |
| `Put your Companies House API key in .env` | No key | Add `COMPANIES_HOUSE_KEY` to `.env` |
| `Companies House rejected the API key` | Wrong key, or not a REST key | Make a new **REST** key in the developer hub |
| `MillionVerifier error: ...credits...` | Credits ran out | Top up, then rerun `emails`. Checked addresses are cached |
| Very few Companies House matches | Many firms trade under a different name | Normal. Unmatched firms still get the website's email |
| Python `UnicodeEncodeError` in the console | Old Windows console encoding | Run `set PYTHONIOENCODING=utf-8` first |

---

## 7. Verifying emails

- **With `MILLIONVERIFIER_API_KEY`:** each person's patterns are checked in order. It stops at the first deliverable one. On catch-all domains it stops after one check, which saves credits.
- **Without a key:** each person gets the most likely pattern marked `guess`, and `runs/<niche>/to-verify.csv` lists every candidate. To finish:
  1. Upload `to-verify.csv` to any bulk verifier, such as MillionVerifier, NeverBounce or ZeroBounce, and download the results CSV.
  2. Load them back in:
     ```
     python run.py <niche> emails --import path/to/results.csv
     python run.py <niche> export
     ```
     The import detects the email column and the result/status column automatically.

Send only to `ok` addresses, plus `catch_all` addresses if you accept some bounce risk, so your sending domains stay healthy.

---

## 8. Adding a new niche or city

Copy `niches/uk-commercial-cleaning-london.json` to a new name, such as `uk-recruitment-manchester.json`, and change:

| Field | Meaning |
|---|---|
| `city` | City name added to every search |
| `areas` | Districts or boroughs searched one by one. Use `[]` to search the whole city once |
| `keywords` | Google Maps search terms |
| `keep_categories` | A place must match one of these in its Maps category or name (regex, case ignored) |
| `drop_categories` | A Maps category matching any of these is removed |
| `chains` | Names to remove, such as large national firms |
| `site_good_words` / `site_bad_words` | Website words that mark the right or wrong type of firm |
| `skip_site_types` | `site_type` values to skip after the website check. Default `["wrong-type"]` |
| `suppression_files` | Files of emails or domains never to export, such as past contacts or unsubscribes |

Companies House only covers UK companies. Outside the UK, the `companies` step finds no directors, and `emails` uses the website's own address.

---

## 9. Project layout

```
run.py              command line: python run.py <niche> <step>
le/common.py        paths, .env, CSV files, cache, logging, web requests
le/maps.py          steps maps + clean
le/sites.py         step sites
le/companies.py     step companies
le/emails.py        step emails (patterns, MillionVerifier, --import)
le/export.py        step export
niches/*.json       one file per niche or city
.env.example        copy to .env and add keys
runs/               output (not in git)
bin/                Maps engine binary on Linux/macOS (not in git)
```
