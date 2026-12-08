# CRE Desk

A one-page morning sheet of CRE headlines, Treasury yields and SOFR. Prototype, private.

## How it works

- `index.html` is the page. It reads `data/rates.json` and `data/news.json` and computes the basis-point changes itself.
- `scripts/refresh.py` pulls the official public sources and rewrites those two files. It copies every value exactly as the source publishes it, with the source's as-of date and the pull time. It never estimates a number or writes a headline. If a source fails, that section keeps its previous values, so the page shows their real age and marks anything over 48 hours as "Needs refresh".
- `.github/workflows/refresh.yml` runs the refresh on weekdays at 7:43 PM ET (00:43 UTC, so 8:43 PM ET during daylight time) and can be run by hand from the Actions tab. A failed source turns the run red; the other sources still update.

## Sources

| Panel | Source |
|---|---|
| Treasury par yields | U.S. Treasury, Daily Treasury Par Yield Curve Rates (CSV) |
| SOFR, 30/90/180-day averages, index | Federal Reserve Bank of New York API |
| CRE headlines | Bisnow, Commercial Observer, The Real Deal (New York) RSS feeds |
| Markets and policy | WSJ Markets RSS, Federal Reserve monetary policy press releases |

Not connected, and labeled that way on the page: SOFR swaps, index snapshot, CoStar, GlobeSt, ConnectCRE, Trepp, NREI, FT, The Economist, BBC, CNBC, MarketWatch. No API keys, sign-ups or paid feeds are used.

## Viewing it

The repo is private and nothing is published. To look at it locally, clone it and run `python3 -m http.server` in this folder, then open http://localhost:8000.
