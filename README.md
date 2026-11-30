# Firmware Tenders

A small static site that lists open Government of Canada tenders matching your
firmware/embedded keywords. The data comes from the CanadaBuys open-data CSVs.

- `build.py` downloads the open and new tender notices, filters them by your
  keywords and writes a static site to `site/`. It uses only the standard
  library (Python 3.11+).
- `config.toml` sets the keywords, French and synonym aliases, scoring and
  exclusions.
- `.github/workflows/build.yml` rebuilds every 2 hours on weekdays and
  publishes to GitHub Pages for free.

## Run it locally

```bash
python build.py            # downloads the CSVs and builds ./site
python -m http.server -d site 8000   # then open http://localhost:8000
```

To build from CSVs you already downloaded, run
`python build.py --open open.csv --new new.csv`.

The terminal shows the top matches and their scores. Use them to tune `config.toml`.

## Publish on GitHub Pages

1. Create a new GitHub repo (it can be private if your plan supports private Pages) and push this folder.
2. Go to **Settings → Pages → Build and deployment → Source** and choose **GitHub Actions**.
3. Go to **Actions → Build and publish → Run workflow** for the first build.

After that it runs on its own. Each run commits `data/seen.json` so the "NEW"
badges carry over between builds.

## Tuning matches

- Every matched keyword earns points: **3** if it's in the title, **1** if it's
  only in the description. A tender needs `min_score` points (1 by default).
  "Best match" sorting uses these scores.
- Keywords under `[match.title_only]` count only in titles. "embedded",
  "software", "hardware" and "electronics" are listed there because they show
  up in ordinary prose; phrases like "software development" or "hardware
  design" still count anywhere.
- `exclude.title_phrases` drops tenders whose title shows they're product
  purchases (licences, subscriptions) or building hardware.
- `aliases` match French terms and synonyms against your chips
  (`micrologiciel` → firmware).
- `exclude.phrases` drops false positives. "PCB" also means polychlorinated
  biphenyls in cleanup tenders, so that one is already excluded.
- Each tender's page shows its UNSPSC code. Once you see which codes your good
  matches use, add their prefixes under `[match.unspsc]` so tenders with
  vague wording still get caught.

## Notes

- Column names come from the CanadaBuys data dictionary and are matched by
  prefix, ignoring case, so small header changes won't break the build. If a
  required column ever goes missing, the build stops and prints the headers it
  found.
- Saved tenders, filters and notes are stored in your browser
  (localStorage). They don't sync between devices.
- Days-left badges are worked out in the browser, so they stay correct between
  builds.
- Run tests with `python -m unittest discover tests`. They use a fixture CSV
  with the real column names and made-up rows.
