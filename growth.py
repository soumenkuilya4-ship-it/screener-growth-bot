"""Screener.in quarterly growth bot.

Reads symbols.csv, fetches each company's quarterly results table from
Screener.in (consolidated first, standalone if that is empty), and writes
growth.csv with TTM / YoY / QoQ growth for Sales, EPS and operating margin.

Stocks that fail this run keep their figures from the previous growth.csv,
so one bad fetch never blanks the sheet.
"""
import csv
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import requests
from bs4 import BeautifulSoup

BASE = "https://www.screener.in/company/{sym}/{path}"
OUT = "growth.csv"
DELAY = float(os.environ.get("DELAY", "1.2"))
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "en-IN,en;q=0.9",
}
COLS = ["Symbol", "Latest Quarter", "Sales TTM", "Sales YoY", "Sales QoQ",
        "EPS TTM", "EPS YoY", "EPS QoQ", "OPM TTM", "OPM YoY", "OPM QoQ", "Updated"]


def num(text):
    t = re.sub(r"[,%\s]", "", text or "")
    try:
        return float(t)
    except ValueError:
        return None


def parse(html):
    soup = BeautifulSoup(html, "html.parser")
    sec = soup.select_one("section#quarters table")
    if sec is None:
        return None
    hdr = [th.get_text(" ", strip=True) for th in sec.select("thead th")][1:]
    rows = {}
    for tr in sec.select("tbody tr"):
        tds = tr.find_all("td")
        if not tds:
            continue
        label = re.sub(r"[+\s]+$", "", tds[0].get_text(" ", strip=True))
        label = re.sub(r"\s+", " ", label).strip()
        rows[label] = [num(td.get_text(strip=True)) for td in tds[1:]]
    return hdr, rows


def g(new, old):
    if new is None or old is None:
        return None
    if old > 0:
        return new / old - 1
    if old < 0:
        return (new - old) / abs(old)
    return None


def tot(a):
    return None if any(x is None for x in a) else sum(a)


def ratio(a, b):
    return None if a is None or not b else a / b


def metrics(hdr, rows):
    s = rows.get("Sales") or rows.get("Revenue")
    e = rows.get("EPS in Rs")
    o = rows.get("Operating Profit") or rows.get("Financing Profit")
    if not s or not e or not o:
        return None
    n = len(s)
    m = [ratio(o[i], s[i]) if i < len(o) and s[i] else None for i in range(n)]

    def ttm(a):
        return g(tot(a[n - 4:]), tot(a[n - 8:n - 4])) if n >= 8 else None

    ttm_m = None
    if n >= 8:
        ttm_m = g(ratio(tot(o[n - 4:]), tot(s[n - 4:])),
                  ratio(tot(o[n - 8:n - 4]), tot(s[n - 8:n - 4])))
    yoy = (lambda a: g(a[n - 1], a[n - 5]) if n >= 5 else None)
    qoq = (lambda a: g(a[n - 1], a[n - 2]) if n >= 2 else None)
    vals = [ttm(s), yoy(s), qoq(s), ttm(e), yoy(e), qoq(e), ttm_m, yoy(m), qoq(m)]
    if vals[2] is None:
        return None
    q = hdr[-1] if hdr else ""
    q = re.sub(r"\s+", " ", q).strip()
    std = "(S)" in q
    q = q.replace("(S)", "").strip() + " qtr" + (" (standalone)" if std else "")
    return q, vals


def fetch(session, sym):
    for path in ("consolidated/", ""):
        url = BASE.format(sym=requests.utils.quote(sym, safe=""), path=path)
        for attempt in range(3):
            try:
                r = session.get(url, headers=HEADERS, timeout=30)
            except requests.RequestException:
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code == 429:
                time.sleep(30 * (attempt + 1))
                continue
            if r.status_code != 200:
                break
            p = parse(r.text)
            if p:
                res = metrics(*p)
                if res:
                    return res
            break
        time.sleep(DELAY)
    return None


def main():
    with open("symbols.csv", newline="") as f:
        syms = [r["symbol"].strip() for r in csv.DictReader(f) if r["symbol"].strip()]

    old = {}
    if os.path.exists(OUT):
        with open(OUT, newline="") as f:
            for r in csv.DictReader(f):
                old[r["Symbol"]] = r

    ist = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%d-%b-%Y")
    session = requests.Session()
    out, ok, kept, missing = [], 0, 0, []
    for i, sym in enumerate(syms, 1):
        res = fetch(session, sym)
        if res:
            q, vals = res
            out.append([sym, q] + ["" if v is None else round(v, 4) for v in vals] + [ist])
            ok += 1
        elif sym in old:
            out.append([old[sym].get(c, "") for c in COLS])
            kept += 1
        else:
            missing.append(sym)
        if i % 50 == 0:
            print(f"{i}/{len(syms)} done, ok={ok}, kept={kept}, missing={len(missing)}", flush=True)
        time.sleep(DELAY)

    with open(OUT, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLS)
        w.writerows(out)

    print(f"Finished: fetched {ok}, kept old {kept}, missing {len(missing)}")
    if missing:
        print("Missing:", ", ".join(missing))
    if ok == 0:
        sys.exit("No stock fetched; Screener may be blocking. growth.csv kept old data.")


if __name__ == "__main__":
    main()
