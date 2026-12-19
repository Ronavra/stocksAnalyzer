"""Freeze one daily, research-only Top 5 after an independently validated close.

Uses the existing free data and production ranking *as is*. These are not
trading recommendations or broker orders. Never recreate past observations
from today's restated fundamentals: only new forward signals are stored.
"""
import json
import sys
from pathlib import Path
from datetime import datetime, timezone

from dotenv import load_dotenv

API_DIR=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(API_DIR))
load_dotenv(API_DIR/".env")

from app.db.client import get_supabase
from app.research.earnings_catalysts import recent_earnings, upcoming_earnings
from app.research.financial_ranking import (
    POLICY_VERSION, SIGNAL_VERSION, load_inputs, rank_candidates,
)
from scripts.generate_weekly_signals import current_candidates
from scripts.validate_daily_cycle import latest_expected_market_date, validate

SHADOW_VERSION="daily-shadow-v1"


def freeze_shadow(db, expected_date=None):
    expected_date=expected_date or latest_expected_market_date().isoformat()
    existing=(db.table("daily_shadow_cohorts").select("signal_date")
              .eq("signal_date",expected_date).limit(1).execute().data or [])
    if existing:
        return {"status":"already_frozen","signal_date":expected_date}

    health=validate(db)
    if not health["ok"] or health["expected_market_date"]!=expected_date:
        raise RuntimeError("Daily shadow requires a fully validated current market close")
    rows=db.rpc("research_dashboard_candidates").execute().data or []
    asof,current=current_candidates(rows)
    if asof!=expected_date or not current:
        raise RuntimeError(f"Daily shadow snapshots are stale: expected={expected_date} observed={asof}")
    inputs=load_inputs(db,asof)
    earnings=recent_earnings(db,current)
    upcoming=upcoming_earnings(db,current,asof)
    picks,summary=rank_candidates(current,inputs,asof,earnings,top=5,upcoming=upcoming)
    if len(picks)>5:
        raise RuntimeError("Unexpected number of daily shadow picks")
    observation={
        "signal_date":asof,
        "policy_version":SHADOW_VERSION,
        "ranker_version":SIGNAL_VERSION,
        "status":"paper_only",
        "picks":[{
            "rank":rank,
            "company_id":p["row"]["company_id"],
            "ticker":p["row"]["ticker"],
            "score":p["score"],
            "selection_close":p["row"].get("current_price"),
            "sector":inputs["companies"][p["row"]["company_id"]].get("sector"),
            "financial_coverage":p["financial"]["coverage"],
        } for rank,p in enumerate(picks,1)],
        "metadata":{
            "decision_at":datetime.now(timezone.utc).isoformat(),
            "price_date":asof,
            "ranker_policy":POLICY_VERSION,
            "eligible":summary["ranking_eligible"],
            "weights":summary["weights"],
            "benchmark":"SPY",
            "entry_policy":"next_session_close",
            "evaluation_horizons":[5,10,20],
            "round_trip_cost_scenario":0.002,
            "trading_enabled":False,
            "limitations":[
                "Forward-only research experiment; not a recommendation, order or real fill.",
                "Daily and weekly observations overlap; their apparent returns are not independent.",
                "No historical backfill is permitted because restated data would leak future information.",
            ],
        },
    }
    db.table("daily_shadow_cohorts").upsert(
        observation,on_conflict="signal_date",ignore_duplicates=True
    ).execute()
    return {"status":"frozen","signal_date":asof,"count":len(picks),
            "tickers":[p["ticker"] for p in observation["picks"]]}


def main():
    result=freeze_shadow(get_supabase())
    print(json.dumps(result,ensure_ascii=False),flush=True)


if __name__=="__main__":
    main()
