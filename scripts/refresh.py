"""Refresh data/rates.json and data/news.json from official public sources.

Rules (same as the Claude-hosted version of this page):
- Copy every value exactly as the source publishes it, with its as-of date and the pull time.
- Never estimate, interpolate or invent a number or headline.
- If a source fails, keep its previous values and dates so the page shows their real age.
- Panels marked "off" (not connected) are never touched.
Standard library only. No API keys.
"""
import csv, datetime as dt, html, io, json, os, re, sys, urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RATES = os.path.join(ROOT, "data", "rates.json")
NEWS = os.path.join(ROOT, "data", "news.json")
UA = "cre-desk-refresh/1.0 (scheduled GitHub Action; reads public feeds once a day)"
TSY_COLS = ["1M", "1.5M", "2M", "3M", "4M", "6M", "1Y", "2Y", "3Y", "5Y", "7Y", "10Y", "20Y", "30Y"]
FEED_COUNTS = {"bisnow": 8, "co": 5, "realdeal": 8, "wsj": 6, "fed": 6}
FEED_SORT_BY_DATE = {"wsj"}            # this feed is not published in date order
FEED_STRIP_QUERY = {"wsj"}             # drop ?mod=rss tracking, as before
FEED_SKIP_SPONSORED = {"bisnow", "co"}

def now_utc():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)

def iso(d):
    return d.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def get(url, timeout=40):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

# ---------- Treasury par yield curve ----------
def tsy_col(header):
    m = re.match(r"\s*([\d.]+)\s*(mo|month|yr|year)", header.strip().lower())
    if not m:
        return None
    n = m.group(1)
    n = n[:-2] if n.endswith(".0") else n
    return n + ("M" if m.group(2).startswith("mo") else "Y")

def tsy_month(yyyymm):
    url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
           f"daily-treasury-rates.csv/all/{yyyymm}?type=daily_treasury_yield_curve"
           f"&field_tdr_date_value_month={yyyymm}&page&_format=csv")
    text = get(url).decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return {}
    head = rows[0]
    idx = {}
    for i, h in enumerate(head[1:], start=1):
        c = tsy_col(h)
        if c in TSY_COLS:
            idx[c] = i
    missing = [c for c in TSY_COLS if c not in idx]
    if missing:
        raise ValueError(f"Treasury CSV header missing {missing}: {head}")
    out = {}
    for r in rows[1:]:
        if not r or not r[0].strip():
            continue
        d = dt.datetime.strptime(r[0].strip(), "%m/%d/%Y").date().isoformat()
        cells = [r[idx[c]].strip() for c in TSY_COLS]
        if any(x == "" for x in cells):
            raise ValueError(f"Treasury row {d} has an empty cell")
        out[d] = [d] + [float(x) for x in cells]
    return out

def refresh_treasury(t, pulled):
    today = pulled.date()
    this_m = today.strftime("%Y%m")
    first = today.replace(day=1)
    prev_m = (first - dt.timedelta(days=1)).strftime("%Y%m")
    src = {}
    src.update(tsy_month(prev_m))
    src.update(tsy_month(this_m))
    if not src:
        raise ValueError("Treasury returned no rows")
    merged = {r[0]: r for r in t["rows"]}
    merged.update(src)                      # source values win
    latest = max(merged)
    cutoff = (dt.date.fromisoformat(latest) - dt.timedelta(days=36)).isoformat()
    rows = [merged[d] for d in sorted(merged) if d >= cutoff]
    for v in rows:
        for x in v[1:]:
            if not (0 <= x < 25):
                raise ValueError(f"Treasury value out of range on {v[0]}: {x}")
    t["rows"] = rows
    t["cols"] = TSY_COLS
    t["url"] = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
                f"TextView?type=daily_treasury_yield_curve&field_tdr_date_value_month={this_m}")
    t["pulledAt"] = iso(pulled)
    return src   # for read-back

# ---------- NY Fed SOFR ----------
def refresh_sofr(s, pulled):
    j = json.loads(get("https://markets.newyorkfed.org/api/rates/secured/sofr/last/70.json"))
    refs = sorted(j["refRates"], key=lambda r: r["effectiveDate"])
    series = [[r["effectiveDate"], float(r["percentRate"])] for r in refs]
    if len(series) < 20:
        raise ValueError("SOFR returned too few rows")
    last = refs[-1]
    a = json.loads(get("https://markets.newyorkfed.org/api/rates/secured/sofrai/last/1.json"))["refRates"][0]
    s["series"] = series
    s["volumeLatest"] = {"date": last["effectiveDate"], "billions": last["volumeInBillions"]}
    s["averages"].update({
        "asOf": a["effectiveDate"], "d30": float(a["average30day"]), "d90": float(a["average90day"]),
        "d180": float(a["average180day"]), "index": float(a["index"]),
    })
    s["pulledAt"] = iso(pulled)
    return {"series": series, "last": last, "avg": a}

# ---------- Headline feeds ----------
def text(el, tag):
    x = el.find(tag)
    return (x.text or "").strip() if x is not None and x.text else ""

def is_sponsored(item):
    t = text(item, "title").lower()
    cats = " ".join((c.text or "") for c in item.findall("category")).lower()
    link = text(item, "link").lower()
    return t.startswith("sponsored") or "sponsored" in cats or "/sponsored" in link or "partner content" in cats

def refresh_feed(f, pulled):
    fid = f["id"]
    root = ET.fromstring(get(f["url"]))
    items = []
    for it in root.iter("item"):
        if fid in FEED_SKIP_SPONSORED and is_sponsored(it):
            continue
        title = html.unescape(text(it, "title"))
        link = text(it, "link")
        pub = text(it, "pubDate")
        if not (title and link and pub):
            continue
        if fid in FEED_STRIP_QUERY:
            link = link.split("?")[0]
        if not link.startswith("https://"):
            continue
        items.append({"t": title, "link": link, "at": iso(parsedate_to_datetime(pub))})
    if fid in FEED_SORT_BY_DATE:
        items.sort(key=lambda x: x["at"], reverse=True)
    items = items[:FEED_COUNTS[fid]]
    if not items:
        raise ValueError("feed had no usable items")
    f["items"] = items
    f["pulledAt"] = iso(pulled)
    return items

# ---------- main ----------
def main():
    rates = json.load(open(RATES))
    news = json.load(open(NEWS))
    ok, failed, checks = [], [], []

    def run(name, fn, *args):
        pulled = now_utc()
        try:
            checks.append((name, fn(*args, pulled)))
            ok.append(name)
        except Exception as e:  # keep previous values
            failed.append(f"{name}: {type(e).__name__}: {e}")

    run("treasury", refresh_treasury, rates["treasury"])
    run("sofr", refresh_sofr, rates["sofr"])
    for f in news["feeds"]:
        if f.get("status") == "live" and f["id"] in FEED_COUNTS:
            run(f["id"], refresh_feed, f)
    if any(n in ok for n in FEED_COUNTS):
        news["pulledAt"] = iso(now_utc())

    with open(RATES, "w") as fh:
        json.dump(rates, fh, ensure_ascii=False, indent=1); fh.write("\n")
    with open(NEWS, "w") as fh:
        json.dump(news, fh, ensure_ascii=False, indent=1); fh.write("\n")

    # Read back what was written and check it against what the sources returned.
    R2, N2 = json.load(open(RATES)), json.load(open(NEWS))
    mism = []
    feeds2 = {f["id"]: f for f in N2["feeds"]}
    tsy2 = {r[0]: r for r in R2["treasury"]["rows"]}
    for name, got in checks:
        if name == "treasury":
            for d, row in got.items():
                if d in tsy2 and tsy2[d] != row:
                    mism.append(f"treasury {d}")
        elif name == "sofr":
            if R2["sofr"]["series"] != got["series"]:
                mism.append("sofr series")
            if R2["sofr"]["averages"]["d30"] != float(got["avg"]["average30day"]):
                mism.append("sofr d30")
        elif feeds2[name]["items"] != got:
            mism.append(name)

    off = [f["id"] for f in N2["feeds"] if f.get("status") != "live"]
    lines = [f"Refreshed: {', '.join(ok) or 'none'}",
             f"Failed (previous values kept): {'; '.join(failed) or 'none'}",
             f"Read-back mismatches: {', '.join(mism) or 'none'}",
             f"Not connected (untouched): {', '.join(off)}"]
    print("\n".join(lines))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as fh:
            fh.write("\n\n".join(lines) + "\n")
    return 1 if (failed or mism) else 0

if __name__ == "__main__":
    sys.exit(main())
