#!/usr/bin/env python3
"""Firmware Tenders: build a static site of CanadaBuys tenders that match your keywords.

Usage:
    python build.py                      # download the latest CSVs and build ./site
    python build.py --open FILE --new FILE   # build from local CSVs (no download)

Standard library only (Python 3.11+).
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import re
import shutil
import sys
import tomllib
import urllib.request
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EASTERN_STD = timezone(timedelta(hours=-5))  # CanadaBuys publishes closing times in UTC-05:00
csv.field_size_limit(sys.maxsize)


# --------------------------------------------------------------------------- config

def load_config(path: Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


# --------------------------------------------------------------------------- download

def download(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "firmware-tenders/1.0 (personal tender digest)"})
    with urllib.request.urlopen(req, timeout=120) as resp, open(dest, "wb") as out:
        shutil.copyfileobj(resp, out)
    return dest


# --------------------------------------------------------------------------- CSV parsing

# Logical field -> column-name prefix in the CanadaBuys data dictionary.
# Matching is by case-insensitive prefix, so small casing drift in headers doesn't break us.
FIELDS = {
    "ref": "referenceNumber-",
    "solicitation": "solicitationNumber-",
    "title": "title-titre-eng",
    "title_fr": "title-titre-fra",
    "description": "tenderDescription-descriptionAppelOffres-eng",
    "description_fr": "tenderDescription-descriptionAppelOffres-fra",
    "published": "publicationDate-",
    "closes": "tenderClosingDate-",
    "amended": "amendmentDate-",
    "amendments": "amendmentNumber-",
    "status": "tenderStatus-appelOffresStatut-eng",
    "unspsc": "unspsc",
    "unspsc_desc": "unspscDescription-eng",
    "gsin_desc": "gsinDescription-nibsDescription-eng",
    "category": "procurementCategory-",
    "notice_type": "noticeType-avisType-eng",
    "method": "procurementMethod-methodeApprovisionnement-eng",
    "selection": "selectionCriteria-criteresSelection-eng",
    "limited_reason": "limitedTenderingReason-raisonAppelOffresLimite-eng",
    "trade_agreements": "tradeAgreements-accordsCommerciaux-eng",
    "regions_delivery": "regionsOfDelivery-regionsLivraison-eng",
    "regions_opportunity": "regionsOfOpportunity-regionAppelOffres-eng",
    "entity": "contractingEntityName-nomEntitContractante-eng",
    "end_user": "endUserEntitiesName-nomEntitesUtilisateurFinal-eng",
    "contact_name": "contactInfoName-",
    "contact_email": "contactInfoEmail-",
    "contact_phone": "contactInfoPhone-",
    "url": "noticeURL-URLavis-eng",
    "attachments": "attachment-piecesJointes-eng",
    "contract_start": "expectedContractStartDate-",
    "contract_end": "expectedContractEndDate-",
}


def resolve_columns(headers: list[str]) -> dict[str, str | None]:
    lower = {h.strip().lower(): h for h in headers}
    out: dict[str, str | None] = {}
    for key, prefix in FIELDS.items():
        p = prefix.lower()
        exact = lower.get(p)
        if exact:
            out[key] = exact
            continue
        cands = [orig for low, orig in lower.items() if low.startswith(p)]
        # "unspsc" prefix also matches "unspscDescription-..."; prefer the shortest name.
        cands.sort(key=len)
        out[key] = cands[0] if cands else None
    return out


@dataclass
class Tender:
    ref: str
    solicitation: str = ""
    title: str = ""
    title_fr: str = ""
    description: str = ""
    description_fr: str = ""
    published: str = ""
    closes: str = ""          # ISO 8601 with -05:00 offset, or ""
    amended: str = ""
    amendments: str = ""
    status: str = ""
    unspsc: str = ""
    unspsc_desc: str = ""
    gsin_desc: str = ""
    category: str = ""
    notice_type: str = ""
    method: str = ""
    selection: str = ""
    limited_reason: str = ""
    trade_agreements: str = ""
    regions_delivery: str = ""
    regions_opportunity: str = ""
    entity: str = ""
    end_user: str = ""
    contact_name: str = ""
    contact_email: str = ""
    contact_phone: str = ""
    url: str = ""
    attachments: list[str] = field(default_factory=list)
    contract_start: str = ""
    contract_end: str = ""
    # computed
    summary: str = ""
    hits: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    score: int = 0
    is_new: bool = False
    first_seen: str = ""
    slug: str = ""


_DT_FORMATS = ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d")


def parse_dt(value: str) -> datetime | None:
    v = (value or "").strip()
    if not v:
        return None
    v = re.sub(r"\.\d+", "", v)  # drop fractional seconds
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=EASTERN_STD)
    except ValueError:
        pass
    for fmt in _DT_FORMATS:
        try:
            return datetime.strptime(v, fmt).replace(tzinfo=EASTERN_STD)
        except ValueError:
            continue
    return None


def clean_text(value: str) -> str:
    """Strip HTML/markdown noise and normalise whitespace, keeping paragraph breaks."""
    t = html.unescape(value or "")
    t = re.sub(r"(?i)<br\s*/?>|</p>|</li>", "\n", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n\n", t)
    return t.strip()


def split_multi(value: str) -> list[str]:
    parts = re.split(r"[\n\r]+|\s*\*\s*|,\s*(?=https?://)", value or "")
    return [p.strip() for p in parts if p.strip()]


def slugify(ref: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", ref).strip("-").lower() or "tender"


def read_tenders(path: Path) -> list[Tender]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        cols = resolve_columns(reader.fieldnames or [])
        absent = sorted(k for k, c in cols.items() if not c)
        if absent:
            print(f"  {path.name}: columns not found for {absent}")
        missing = [k for k in ("ref", "title", "closes") if not cols[k]]
        if missing:
            raise SystemExit(f"{path.name}: can't find required columns {missing}. "
                             f"Headers were: {reader.fieldnames[:12]}…")
        tenders = []
        for row in reader:
            data = {k: (row.get(c) or "").strip() if c else "" for k, c in cols.items()}
            ref = data["ref"] or data["solicitation"]
            if not ref:
                continue
            t = Tender(ref=ref)
            for k, v in data.items():
                if k == "attachments":
                    t.attachments = [a for a in split_multi(v) if a.startswith("http")]
                elif k in ("description", "description_fr"):
                    setattr(t, k, clean_text(v))
                elif k in ("closes", "published", "amended", "contract_start", "contract_end"):
                    d = parse_dt(v)
                    setattr(t, k, d.isoformat() if d else "")
                elif k != "ref":
                    setattr(t, k, " ".join(v.split()) if k not in ("regions_delivery", "regions_opportunity", "trade_agreements") else v)
            t.slug = slugify(ref)
            tenders.append(t)
        return tenders


# --------------------------------------------------------------------------- matching

def _term_regex(term: str) -> re.Pattern:
    # Whole-word-ish match that tolerates hyphens/spaces inside the term ("Cortex M", "IEC62304").
    body = r"[\s\-]?".join(re.escape(p) for p in re.split(r"[\s\-]+", term.strip()))
    return re.compile(rf"(?<![\w]){body}(?![\w])", re.IGNORECASE)


class Matcher:
    def __init__(self, cfg: dict):
        m = cfg["match"]
        self.chips: list[str] = list(m["keywords"])
        terms: dict[str, str] = {k: k for k in self.chips}
        terms.update(m.get("aliases", {}))
        title_only = {k.lower() for k in m.get("title_only", {}).get("keywords", [])}
        self.terms = [(_term_regex(t), chip, t.lower() in title_only) for t, chip in terms.items()]
        s = m.get("scoring", {})
        self.w_title, self.w_body, self.min_score = s.get("title", 3), s.get("body", 1), s.get("min_score", 2)
        self.unspsc = [str(p) for p in m.get("unspsc", {}).get("prefixes", [])]
        ex = m.get("exclude", {})
        self.exclude = [_term_regex(p) for p in ex.get("phrases", [])]
        self.exclude_title = [_term_regex(p) for p in ex.get("title_phrases", [])]
        self.exclude_cats = [c.lower() for c in ex.get("categories", [])]

    def score(self, t: Tender) -> None:
        title = f"{t.title}\n{t.title_fr}"
        body = f"{t.description}\n{t.description_fr}\n{t.unspsc_desc}\n{t.gsin_desc}"
        cat = t.category.lower()
        if (any(c in cat for c in self.exclude_cats)
                or any(rx.search(title) or rx.search(body) for rx in self.exclude)
                or any(rx.search(title) for rx in self.exclude_title)):
            t.score = 0
            return
        hits: dict[str, None] = {}
        reasons: list[str] = []
        score = 0
        for rx, chip, title_only in self.terms:
            mt = rx.search(title)
            if mt:
                if chip not in hits:
                    score += self.w_title
                    reasons.append(f"“{mt.group(0)}” in the title")
                hits[chip] = None
                continue
            mb = None if title_only else rx.search(body)
            if mb and chip not in hits:
                score += self.w_body
                hits[chip] = None
                reasons.append(f"“{mb.group(0)}” in the description")
        codes = split_multi(t.unspsc)
        for p in self.unspsc:
            if any(c.startswith(p) for c in codes):
                score += 2
                reasons.append(f"UNSPSC code starts with {p}")
                break
        t.hits, t.reasons, t.score = list(hits), reasons, score

    def is_match(self, t: Tender) -> bool:
        return t.score >= self.min_score


def summarise(text: str, limit: int = 300) -> str:
    """First sentence or two of the description, without boilerplate headings."""
    paras = [p.strip() for p in text.split("\n") if p.strip()]
    skip = re.compile(r"^(description|title|notice|requirement|background|objective|scope)s?\s*:?\s*$", re.I)
    paras = [p for p in paras if not skip.match(p) and len(p) > 25]
    flat = " ".join(paras)
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z(])", flat)
    out = ""
    for s in sentences:
        if out and len(out) + len(s) + 1 > limit:
            break
        out = f"{out} {s}".strip()
    if len(out) > limit:
        out = out[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return out


# --------------------------------------------------------------------------- state

def update_seen(tenders: list[Tender], new_refs: set[str], state_path: Path, new_days: int, today: date) -> None:
    seen: dict[str, str] = {}
    if state_path.exists():
        seen = json.loads(state_path.read_text())
    for t in tenders:
        if t.ref not in seen:
            seen[t.ref] = today.isoformat()
        t.first_seen = seen[t.ref]
        age = (today - date.fromisoformat(t.first_seen)).days
        t.is_new = t.ref in new_refs or age < new_days
    # Forget refs not seen for a long time to keep the file small.
    live = {t.ref for t in tenders}
    cutoff = (today - timedelta(days=180)).isoformat()
    seen = {r: d for r, d in seen.items() if r in live or d >= cutoff}
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(seen, indent=0, sort_keys=True))


# --------------------------------------------------------------------------- rendering

e = html.escape
CHIP_ICON = ('<svg width="30" height="30" viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="2" '
             'aria-hidden="true"><rect x="8" y="8" width="16" height="16" rx="2"/><path d="M12 4v4M16 4v4M20 4v4'
             'M12 24v4M16 24v4M20 24v4M4 12h4M4 16h4M4 20h4M24 12h4M24 16h4M24 20h4"/></svg>')
SAVE_ICON = ('<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
             'aria-hidden="true"><path d="M6 3h12v18l-6-4-6 4z"/></svg>')


def fmt_date(iso: str, with_time: bool = False) -> str:
    if not iso:
        return "—"
    d = datetime.fromisoformat(iso)
    s = d.strftime("%b %-d, %Y")
    if with_time and (d.hour or d.minute):
        s += d.strftime(" · %H:%M") + " ET"
    return s


def page(title: str, body: str, cfg: dict, depth: int = 0, extra_head: str = "") -> str:
    up = "../" * depth
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans:wght@400;500;600;700&display=swap">
<link rel="stylesheet" href="{up}assets/style.css">
{extra_head}
</head>
<body>
<header class="top">
  <div class="wrap top-row">
    <a class="brand" href="{up}index.html">{CHIP_ICON}<span><b>{e(cfg['site']['title'])}</b><small>{e(cfg['site']['tagline'])}</small></span></a>
  </div>
</header>
{body}
<script src="{up}assets/app.js"></script>
</body>
</html>
"""


def kw_tags(hits: list[str]) -> str:
    return "".join(f'<span class="kw">{e(h)}</span>' for h in hits)


def region_of(t: Tender) -> str:
    r = split_multi(t.regions_delivery) or split_multi(t.regions_opportunity)
    return ", ".join(r[:2]) + (" +" if len(r) > 2 else "") if r else "—"


def card(t: Tender) -> str:
    dept = t.end_user or t.entity or "—"
    blob = " ".join([t.title, t.summary, dept]).lower()
    new = '<span class="new">NEW</span>' if t.is_new else ""
    return f"""<article class="card" data-ref="{e(t.ref)}" data-kw="{e('|'.join(t.hits))}" data-region="{e(region_of(t))}"
  data-closes="{e(t.closes)}" data-published="{e(t.published)}" data-score="{t.score}" data-new="{int(t.is_new)}" data-text="{e(blob)}">
  <div class="card-main">
    <div class="meta-top">{new}<span>{e(dept)}</span></div>
    <h2><a href="t/{t.slug}.html">{e(t.title or t.title_fr)}</a></h2>
    <p class="summary">{e(t.summary) or '<em>No description in the notice.</em>'}</p>
    <div class="matched"><span class="muted">Matched:</span>{kw_tags(t.hits)}</div>
    <dl class="facts">
      <div><dt>Region</dt><dd>{e(region_of(t))}</dd></div>
      <div><dt>Method</dt><dd>{e(t.method or t.notice_type or '—')}</dd></div>
      <div><dt>Ref</dt><dd class="mono">{e(t.solicitation or t.ref)}</dd></div>
    </dl>
  </div>
  <div class="card-side">
    <div class="muted small">Closes</div>
    <div class="closes">{e(fmt_date(t.closes))}</div>
    <span class="badge" data-closes="{e(t.closes)}"></span>
    <div class="actions">
      <a class="btn" href="t/{t.slug}.html">View details</a>
      <button type="button" class="save" data-ref="{e(t.ref)}" aria-pressed="false" aria-label="Save tender">{SAVE_ICON}</button>
    </div>
  </div>
</article>"""


def render_index(tenders: list[Tender], matcher: Matcher, cfg: dict, built: datetime) -> str:
    regions = sorted({region_of(t) for t in tenders} - {"—"})
    chips = "".join(f'<button type="button" class="chip" aria-pressed="false" data-kw="{e(k)}">{e(k)}</button>'
                    for k in matcher.chips)
    opts = "".join(f"<option>{e(r)}</option>" for r in regions)
    cards = "\n".join(card(t) for t in tenders)
    body = f"""<main class="wrap stack">
  <div class="heading-row">
    <div>
      <h1>Open matches</h1>
      <p class="muted">Tenders open for bids that mention your keywords.</p>
    </div>
    <div class="mono small muted">Last sync {built.astimezone(EASTERN_STD):%b %-d, %H:%M} ET</div>
  </div>

  <div class="stats">
    <div class="stat"><div class="small muted">Open matches</div><div class="num" id="st-total">{len(tenders)}</div></div>
    <div class="stat"><div class="small muted">Closing within 7 days</div><div class="num warn" id="st-soon">–</div></div>
    <div class="stat"><div class="small muted">New</div><div class="num accent">{sum(t.is_new for t in tenders)}</div></div>
    <div class="stat"><div class="small muted">Saved</div><div class="num" id="st-saved">0</div></div>
  </div>

  <section class="panel filters" aria-label="Filters">
    <div class="filter-row">
      <div class="field grow"><label for="q">Search titles and descriptions</label>
        <input id="q" type="search" placeholder="e.g. bootloader, Cortex-M, data logger"></div>
      <div class="field"><label for="region">Delivery region</label>
        <select id="region"><option value="">All regions</option>{opts}</select></div>
      <div class="field"><label for="sort">Sort by</label>
        <select id="sort"><option value="closes">Closing soonest</option><option value="published">Newest first</option><option value="score">Best match</option></select></div>
      <div class="field"><label for="view">Show</label>
        <select id="view"><option value="all">All matches</option><option value="saved">Saved only</option><option value="new">New only</option></select></div>
    </div>
    <div class="chips"><span class="small muted strong">Keywords</span>{chips}</div>
  </section>

  <div class="count-row"><span id="count"></span><button type="button" id="clear" class="link" hidden>Clear filters</button></div>

  <div id="list" class="list">
{cards}
  </div>
  <div id="empty" class="panel empty" hidden>No open tenders match these filters. Try fewer keywords.</div>

  <footer class="foot">Source: CanadaBuys tender notices, federal open data under the Open Government Licence – Canada.
  Always confirm details on the official notice before bidding.</footer>
</main>"""
    return page(cfg["site"]["title"], body, cfg)


def ics_for(t: Tender, cfg: dict) -> str | None:
    if not t.closes:
        return None
    d = datetime.fromisoformat(t.closes).astimezone(timezone.utc)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//firmware-tenders//EN",
        "BEGIN:VEVENT", f"UID:{t.slug}@firmware-tenders", f"DTSTAMP:{stamp}",
        f"DTSTART:{(d - timedelta(minutes=30)).strftime('%Y%m%dT%H%M%SZ')}",
        f"DTEND:{d.strftime('%Y%m%dT%H%M%SZ')}",
        f"SUMMARY:{esc('Bid closes: ' + t.title)[:250]}",
        f"DESCRIPTION:{esc((t.url or '') + chr(10) + (t.solicitation or t.ref))}",
        "BEGIN:VALARM", "TRIGGER:-P2D", "ACTION:DISPLAY", "DESCRIPTION:Tender closes in 2 days", "END:VALARM",
        "END:VEVENT", "END:VCALENDAR",
    ]
    return "\r\n".join(lines) + "\r\n"


def dl_row(label: str, value: str, mono: bool = False) -> str:
    if not value:
        return ""
    cls = ' class="mono"' if mono else ""
    return f"<dt>{e(label)}</dt><dd{cls}>{e(value)}</dd>"


def render_detail(t: Tender, cfg: dict) -> str:
    dept = t.end_user or t.entity or "—"
    new = '<span class="new">NEW</span>' if t.is_new else ""
    docs = "".join(
        f'<li><span>{e(Path(a.split("?")[0]).name or "Attachment")}</span><a href="{e(a)}" rel="noopener">Open</a></li>'
        for a in t.attachments
    ) or '<li class="muted">No attachments listed in the open data. Check the notice on CanadaBuys.</li>'
    reasons = "".join(f"<li>{e(r)}</li>" for r in t.reasons)
    desc = e(t.description).replace("\n\n", "</p><p>").replace("\n", "<br>")
    trade = ", ".join(split_multi(t.trade_agreements))
    regions_d = ", ".join(split_multi(t.regions_delivery))
    regions_o = ", ".join(split_multi(t.regions_opportunity))
    unspsc = " · ".join(x for x in (t.unspsc, t.unspsc_desc) if x)
    contact = "".join(f"<div>{x}</div>" for x in (
        e(t.contact_name) if t.contact_name else "",
        f'<a href="mailto:{e(t.contact_email)}">{e(t.contact_email)}</a>' if t.contact_email else "",
        e(t.contact_phone) if t.contact_phone else "",
    ) if x) or '<div class="muted">See the notice.</div>'
    open_btn = (f'<a class="btn btn-light" href="{e(t.url)}" rel="noopener">Open on CanadaBuys ↗</a>'
                if t.url else "")
    cal_btn = (f'<a class="btn btn-ghost" href="{t.slug}.ics" download>Add to calendar</a>' if t.closes else "")

    body = f"""<main class="wrap stack">
  <a class="back" href="../index.html">← All matches</a>
  <div class="title-block">
    <div class="meta-top">{new}<span class="badge" data-closes="{e(t.closes)}"></span><span>{e(dept)}</span></div>
    <h1 class="big">{e(t.title or t.title_fr)}</h1>
    <div class="mono small muted">Ref {e(t.ref)}{(' · Sol. ' + e(t.solicitation)) if t.solicitation and t.solicitation != t.ref else ''}</div>
  </div>

  <div class="detail-grid">
    <div class="stack">
      <section class="panel"><h2>In plain terms</h2><p class="prose">{e(t.summary) or 'No description in the notice.'}</p></section>

      <section class="panel"><h2>Key dates</h2>
        <ol class="timeline">
          <li><div class="small muted">Published</div><b>{e(fmt_date(t.published))}</b></li>
          {f'<li><div class="small muted">Last amended</div><b>{e(fmt_date(t.amended))}</b></li>' if t.amended else ''}
          <li class="end"><div class="small muted">Bids close</div><b>{e(fmt_date(t.closes, True))}</b></li>
          {f'<li><div class="small muted">Contract period</div><b>{e(fmt_date(t.contract_start))} – {e(fmt_date(t.contract_end))}</b></li>' if t.contract_start else ''}
        </ol>
      </section>

      <section class="panel"><h2>Can you bid?</h2>
        <dl class="kv">
          {dl_row('Notice type', t.notice_type)}
          {dl_row('Procurement method', t.method)}
          {dl_row('Limited tendering reason', t.limited_reason)}
          {dl_row('Evaluation', t.selection)}
          {dl_row('Trade agreements', trade)}
          {dl_row('Delivery region', regions_d)}
          {dl_row('Suppliers from', regions_o)}
          {dl_row('Category', t.category)}
          {dl_row('UNSPSC', unspsc, mono=True)}
        </dl>
      </section>

      <section class="panel"><h2>Full description</h2>
        <details><summary>Show the notice text</summary><div class="prose"><p>{desc or 'Not provided.'}</p></div></details>
      </section>

      <section class="panel"><h2>Documents</h2><ul class="docs">{docs}</ul></section>
    </div>

    <aside class="stack">
      <div class="panel dark">
        <div class="small soft">Bids close in</div>
        <div class="countdown" data-closes="{e(t.closes)}">—</div>
        <div class="small soft">{e(fmt_date(t.closes, True))}</div>
        {open_btn}
        <div class="row">
          <button type="button" class="btn btn-ghost save-wide" data-ref="{e(t.ref)}" aria-pressed="false">Save</button>
          {cal_btn}
        </div>
      </div>
      <div class="panel"><h2 class="h3">Why this matched</h2><ul class="reasons">{reasons}</ul></div>
      <div class="panel"><h2 class="h3">Contracting authority</h2>{contact}
        <div class="small muted">Questions go to this contact only, in writing.</div></div>
      <div class="panel"><label class="h3" for="notes">My notes</label>
        <textarea id="notes" rows="5" data-ref="{e(t.ref)}" placeholder="Fit, teaming partners, go / no-go…"></textarea>
        <div class="small muted">Saved in this browser only.</div></div>
    </aside>
  </div>
  <footer class="foot">Summary taken from the notice text. The official notice on CanadaBuys is the binding version.</footer>
</main>"""
    return page(f"{t.title} — {cfg['site']['title']}", body, cfg, depth=1)


# --------------------------------------------------------------------------- main

def build(open_csv: Path, new_csv: Path | None, cfg: dict, out: Path, state: Path,
          now: datetime | None = None) -> list[Tender]:
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(EASTERN_STD).date()
    matcher = Matcher(cfg)

    by_ref: dict[str, Tender] = {t.ref: t for t in read_tenders(open_csv)}
    new_refs: set[str] = set()
    if new_csv and new_csv.exists():
        for t in read_tenders(new_csv):
            new_refs.add(t.ref)
            by_ref.setdefault(t.ref, t)

    statuses: dict[str, int] = {}
    for t in by_ref.values():
        statuses[t.status or "(blank)"] = statuses.get(t.status or "(blank)", 0) + 1
    with_desc = sum(1 for t in by_ref.values() if t.description or t.description_fr)
    print(f"Read {len(by_ref)} notices ({with_desc} with a description); status counts: {statuses}")

    matches = []
    for t in by_ref.values():
        if t.status and t.status.lower() not in ("open", "active"):
            continue
        if t.closes and datetime.fromisoformat(t.closes) < now:
            continue
        matcher.score(t)
        if matcher.is_match(t):
            t.summary = summarise(t.description) or summarise(t.description_fr)
            matches.append(t)

    update_seen(matches, new_refs, state, cfg["site"].get("new_days", 3), today)
    matches.sort(key=lambda t: t.closes or "9999")

    if out.exists():
        shutil.rmtree(out)
    (out / "t").mkdir(parents=True)
    shutil.copytree(ROOT / "assets", out / "assets")
    (out / "index.html").write_text(render_index(matches, matcher, cfg, now), encoding="utf-8")
    for t in matches:
        (out / "t" / f"{t.slug}.html").write_text(render_detail(t, cfg), encoding="utf-8")
        ics = ics_for(t, cfg)
        if ics:
            (out / "t" / f"{t.slug}.ics").write_text(ics, encoding="utf-8")
    (out / "data.json").write_text(json.dumps(
        {"built": now.isoformat(), "count": len(matches), "tenders": [asdict(t) for t in matches]},
        ensure_ascii=False, indent=1), encoding="utf-8")
    (out / ".nojekyll").write_text("")
    return matches


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=ROOT / "config.toml")
    ap.add_argument("--open", dest="open_csv", type=Path, help="local open-tenders CSV (skip download)")
    ap.add_argument("--new", dest="new_csv", type=Path, help="local new-tenders CSV (skip download)")
    ap.add_argument("--out", type=Path, default=ROOT / "site")
    ap.add_argument("--state", type=Path, default=ROOT / "data" / "seen.json")
    args = ap.parse_args()
    cfg = load_config(args.config)

    open_csv, new_csv = args.open_csv, args.new_csv
    if not open_csv:
        raw = ROOT / "data" / "raw"
        print("Downloading open tender notices…")
        open_csv = download(cfg["source"]["open_url"], raw / "open.csv")
        try:
            print("Downloading new tender notices…")
            new_csv = download(cfg["source"]["new_url"], raw / "new.csv")
        except Exception as exc:  # the open file alone is enough to build
            print(f"  (skipped: {exc})")

    matches = build(open_csv, new_csv, cfg, args.out, args.state)
    print(f"Built {args.out} with {len(matches)} matching open tenders.")
    for t in matches[:25]:
        print(f"  [{t.score:>2}] {fmt_date(t.closes):>13}  {t.title[:70]}")
        for r in t.reasons:
            print(f"         - {r}")


if __name__ == "__main__":
    main()
