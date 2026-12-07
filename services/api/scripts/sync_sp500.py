"""Observe S&P 500 membership changes without rewriting past snapshots.

Dates in index_memberships are first/last observation dates from this source,
not the official effective dates of earlier index announcements.
"""

import csv
import io
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

API_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_DIR))
load_dotenv(API_DIR / ".env")

from app.db.client import get_supabase

SOURCE = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"

# Issuer-confirmed symbol change; never infer a rename from a missing price.
SYMBOL_CHANGES = [{"old":"PSKY","new":"SKYD","cik":"2041610","effective":"2026-10-06",
    "source_url":"https://www.sec.gov/Archives/edgar/data/2041610/000110465926113913/tm2626659d7_8k.htm"}]


# Confirmed completed acquisition, NOT a guessed absence of market data.
# Kenvue stopped NYSE trading at the 2026-11-02 open. The upstream
# S&P constituent CSV can lag the official issuer/SEC corporate event.
CONFIRMED_CEASED_TRADING = {
    "KVUE": {
        "cik": "1944048",
        "effective": "2026-11-02",
        "source_url": "https://www.sec.gov/Archives/edgar/data/55785/000110465926120990/tm2628636d1_8k.htm",
    },
    # Bio-Techne's acquisition by Merck KGaA closed December 2, 2026;
    # Nasdaq suspended TECH before that day's regular session. Its last
    # legitimate daily close is December 1. The lagging constituent feed
    # cannot override the issuer-confirmed SEC 8-K.
    "TECH": {
        "cik": "842023",
        "effective": "2026-12-02",
        "source_url": "https://www.sec.gov/Archives/edgar/data/842023/000114036126046493/ef20086889_8k.htm",
    },
}


def normalize_ticker(ticker):
    return str(ticker or "").strip().upper().replace(".", "-")


def parse_constituents(csv_text, current_tickers=()):
    reader = csv.DictReader(io.StringIO(csv_text))
    if not reader.fieldnames or not {"Symbol", "Security"}.issubset(reader.fieldnames):
        raise ValueError("Constituent source is missing required columns")
    companies = {}
    for row in reader:
        ticker = normalize_ticker(row.get("Symbol"))
        if not ticker or ticker in companies:
            raise ValueError(f"Missing or duplicate constituent ticker: {ticker!r}")
        companies[ticker] = {"ticker": ticker, "name": row.get("Security") or ticker,
                             "sector": row.get("GICS Sector"),
                             "industry": row.get("GICS Sub-Industry"),
                             "is_sp500": True, "active": True}
        cik=str(row.get("CIK") or "").strip()
        if cik:
            if not cik.isdigit():
                raise ValueError(f"Invalid CIK for {ticker}")
            companies[ticker]["cik"]=str(int(cik))
    if not 490 <= len(companies) <= 550:
        raise ValueError(f"Unexpected constituent count: {len(companies)}")
    current = set(current_tickers)
    if current and (len(current - companies.keys()) > 10 or len(companies.keys() - current) > 10):
        raise ValueError("Too many constituent changes for one sync; review source before changing membership")
    return companies


def sync(db, csv_text, observed_at):
    today = observed_at.date().isoformat()
    current = db.table("companies").select("id,ticker,name,sector,industry,cik,is_sp500,active").eq("is_sp500", True).execute().data or []
    constituents = parse_constituents(csv_text, [c["ticker"] for c in current])
    # Corporate-action events outrank a lagging scraped membership feed.
    # Fail closed on an unexpected issuer identity before modifying any rows.
    excluded = set()
    for ticker, event in CONFIRMED_CEASED_TRADING.items():
        if today < event["effective"]:
            continue
        found = constituents.get(ticker)
        old = next((c for c in current if c["ticker"] == ticker), None)
        for item in (found, old):
            if item and str(item.get("cik") or "").lstrip("0") != event["cik"]:
                raise ValueError(f"Confirmed cessation issuer CIK mismatch: {ticker}")
        if found:
            constituents.pop(ticker)
        excluded.add(ticker)
    current_by_ticker={c["ticker"]:c for c in current}
    for change in SYMBOL_CHANGES:
        old=current_by_ticker.get(change["old"])
        new=constituents.get(change["new"])
        if old and new and change["old"] not in constituents and today>=change["effective"]:
            if str(old.get("cik") or "").lstrip("0")!=change["cik"] or new.get("cik")!=change["cik"]:
                raise ValueError("Confirmed symbol change does not match issuer CIK")
            collision=db.table("companies").select("id").eq("ticker",change["new"]).execute().data or []
            if collision:
                raise ValueError("Symbol change requires explicit recovery of duplicate issuer records")
            db.table("companies").update(new).eq("id",old["id"]).execute()
            old.update(new)
            current_by_ticker.pop(change["old"])
            current_by_ticker[change["new"]]=old
    open_rows = (db.table("index_memberships")
                 .select("id,company_id,effective_from")
                 .eq("index_code", "SP500").is_("effective_to", "null").execute().data or [])
    open_by_company = {r["company_id"]: r for r in open_rows}
    captured_at = observed_at.isoformat()
    active_ids = set()
    added = 0
    for payload in constituents.values():
        old=current_by_ticker.get(payload["ticker"])
        saved = [old] if old and all(old.get(k)==v for k,v in payload.items()) else (
            db.table("companies").upsert(payload, on_conflict="ticker").execute().data or [])
        if not saved:
            raise RuntimeError(f"Company upsert returned no id for {payload['ticker']}")
        cid = saved[0]["id"]
        active_ids.add(cid)
        if cid not in open_by_company:
            db.table("index_memberships").upsert({
                "company_id": cid, "index_code": "SP500", "effective_from": today,
                "effective_to": None, "source": "datasets/s-and-p-500-companies",
                "source_url": SOURCE, "captured_at": captured_at,
            }, on_conflict="company_id,index_code,effective_from").execute()
            added += 1

    removed = 0
    for cid, membership in open_by_company.items():
        if cid not in active_ids:
            # Half-open interval: effective_to is the first observed day out.
            db.table("index_memberships").update({"effective_to": today}).eq("id", membership["id"]).execute()
            removed += 1
    for company in current:
        if company["id"] not in active_ids:
            patch={"is_sp500":False}
            # Preserve the issuer and its past price/decision history.
            # Stop asking for nonexistent closes after a documented delisting.
            if company["ticker"] in excluded:
                patch["active"]=False
            if company["ticker"]=="WBD" and str(company.get("cik") or "").lstrip("0")=="1437107" and today>="2026-10-06":
                patch["active"]=False
            db.table("companies").update(patch).eq("id", company["id"]).execute()
    print(f"S&P 500 observed {today}: active={len(active_ids)} added={added} removed={removed}")
    return {"active": len(active_ids), "added": added, "removed": removed}


def main():
    response = httpx.get(SOURCE, timeout=30, follow_redirects=True)
    response.raise_for_status()
    sync(get_supabase(), response.text, datetime.now(timezone.utc))


if __name__ == "__main__":
    main()
