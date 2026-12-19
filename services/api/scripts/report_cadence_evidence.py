"""Read-only 5/10/20-session prospective cadence report versus SPY.

Uses frozen, published weekly picks and forward-only daily shadow snapshots.
Never writes recommendations, trades or backfills historical daily selections.
"""
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

from dotenv import load_dotenv

API_DIR=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(API_DIR))
load_dotenv(API_DIR/".env")

from app.db.client import get_supabase
from app.research.cadence_evidence import summarize
from app.research.cadence_capital import simulate
from app.research.price_window import canonical_prices

LOOKBACK_DAYS=210


def paged(factory):
    rows=[]
    for start in range(0,1000000,1000):
        page=factory(start,start+999).execute().data or []
        rows.extend(page)
        if len(page)<1000:
            return rows
    raise RuntimeError("Prospective performance page limit exceeded")


def fetch_prices(db,company_ids,since):
    values={}
    # Stay within conservative URL/query sizes and Supabase's 1000-row pages.
    for start in range(0,len(company_ids),25):
        batch=company_ids[start:start+25]
        rows=paged(lambda low,high: db.table("price_history")
                   .select("company_id,price_date,close,source")
                   .in_("company_id",batch).gte("price_date",since)
                   .order("company_id").order("price_date").order("source")
                   .range(low,high))
        for r in canonical_prices(rows):
            values.setdefault(r["company_id"],{})[r["price_date"]]=r.get("close")
    return values


def report(db):
    spy=(db.table("companies").select("id").eq("ticker","SPY")
         .limit(1).execute().data or [])
    if not spy:
        raise RuntimeError("Missing SPY benchmark")
    spy_id=spy[0]["id"]
    latest=(db.table("price_history").select("price_date").eq("company_id",spy_id)
            .order("price_date",desc=True).limit(1).execute().data or [])
    if not latest:
        raise RuntimeError("No SPY sessions available")
    last=latest[0]["price_date"]
    since=(date.fromisoformat(last)-timedelta(days=LOOKBACK_DAYS)).isoformat()
    weekly_rows=paged(lambda a,b:db.table("recommendation_cohorts")
                       .select("signal_date,status,expected_picks")
                       .gte("signal_date",since).order("signal_date").range(a,b))
    daily_rows=paged(lambda a,b:db.table("daily_shadow_cohorts")
                      .select("signal_date,picks")
                      .gte("signal_date",since).order("signal_date").range(a,b))
    predictions=paged(lambda a,b:db.table("research_predictions")
                       .select("signal_date,company_id,horizon_days,rank")
                       .gte("signal_date",since).in_("horizon_days",[5,10,20])
                       .order("signal_date").order("horizon_days").order("rank")
                       .range(a,b))
    predictions_by_date={}
    for p in predictions:
        predictions_by_date.setdefault((p["signal_date"],p["horizon_days"]),[]).append(p)

    ids={spy_id}
    for row in daily_rows:
        ids.update(p["company_id"] for p in row["picks"])
    for p in predictions:
        ids.add(p["company_id"])
    # Fetch only sessions available AFTER the anchor dates, without ever
    # projecting later fundamental filings into historical daily picks.
    prices=fetch_prices(db,sorted(ids),since)
    spy_closes=prices.pop(spy_id,{})
    if not spy_closes:
        raise RuntimeError("No benchmark close window for report")
    calendar=sorted(spy_closes)
    prices["SPY"]=spy_closes
    results={}
    # A fair common-capital comparison starts both paper accounts EMPTY at
    # the first actually observed daily-shadow signal close.
    common_start=min((r["signal_date"] for r in daily_rows),default=None)
    if common_start and common_start not in calendar:
        raise RuntimeError("First daily shadow date is absent from SPY calendar")
    for horizon in (5,10,20):
        weekly=[]
        for row in weekly_rows:
            if row["status"] not in ("published","no_picks"):
                continue
            picks=predictions_by_date.get((row["signal_date"],horizon),[])
            expected=row["expected_picks"]
            if len(picks)!=expected or len({p["company_id"] for p in picks})!=expected:
                # Fail closed: do not treat partially written cohorts as good.
                picks=[{"company_id":"INCOMPLETE_COHORT"}]
            weekly.append({"signal_date":row["signal_date"],"picks":picks})
        daily=[{"signal_date":row["signal_date"],"picks":row["picks"]}
               for row in daily_rows]
        matched={"status":"awaiting_first_daily_shadow","validated_outperformance":False}
        if common_start is not None:
            weekly_account=simulate(weekly,calendar,prices,common_start,horizon)
            daily_account=simulate(daily,calendar,prices,common_start,horizon)
            complete=(weekly_account["status"]=="provisional"
                      and daily_account["status"]=="provisional")
            matched={
                "status":"provisional" if complete else "data_incomplete",
                "common_start":common_start,
                "last_price_date":calendar[-1],
                "same_initial_capital":10000.,
                "max_positions_per_strategy":5,
                "weekly":weekly_account,
                "daily_shadow":daily_account,
                "daily_minus_weekly_net_return":(
                    daily_account["net_return"]-weekly_account["net_return"]
                    if complete else None),
                "validated_outperformance":False,
            }
        results[str(horizon)]={
            "weekly":summarize("weekly",weekly,calendar,prices,horizon),
            "daily_shadow":summarize("daily_shadow",daily,calendar,prices,horizon),
            "matched_capital":matched,
        }
    return {
        "as_of_price_date":last,"lookback_days":LOOKBACK_DAYS,
        "policy":"research_only_no_auto_trades",
        "matched_capital_policy":"same_10000_usd_start_5_slots_fixed_notional_cash_included",
        "method":"Immutable selections, next NYSE session close entry, exact 5/10/20 session exit, equal weights, 20bp hypothetical stock round trip; SPY gross",
        "limitations":[
            "This is descriptive forward evidence, NOT a fitted or validated predictive model.",
            "Daily signals overlap; naive average and win rate are not independent trade performance.",
            "Per-cohort returns ignore overlap; matched_capital models five capacity slots and idle cash.",
            "Matched-capital models cash, turnover and 20bp assumed costs but not bid/ask variability, taxes, FX or real fills.",
            "A daily-versus-weekly decision needs matched cash, exposure and trading-cost simulations plus walk-forward/out-of-sample periods.",
            "Missing price sessions and incomplete cohorts remain pending rather than being forward-filled.",
            "Daily shadow has no backfilled history; results accumulate only from actual capture dates.",
            "Matched-capital starts BOTH strategies in cash at the first daily-shadow close; no preexisting weekly positions are assumed.",
        ],
        "horizons":results,
    }


def main():
    data=report(get_supabase())
    target=API_DIR/"cadence_evidence.json"
    target.write_text(json.dumps(data,indent=2,default=str)+"\n")
    print("Non-trading cadence evidence:",json.dumps({
        "as_of":data["as_of_price_date"],
        "horizons":{h:{
            mode:({k:v for k,v in x.items() if k!="per_cohort"}
                  if mode!="matched_capital" else
                  {k:v for k,v in x.items() if k not in ("weekly","daily_shadow")})
            for mode,x in modes.items()}
            for h,modes in data["horizons"].items()},
    },default=str),flush=True)
    summary=os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary,"a",encoding="utf-8") as f:
            f.write("\n### Daily-versus-weekly research (paper-only)\n")
            f.write("Assumed 20 bps round trip per selected stock; SPY gross; forward cohorts only.\n")
            for h in ("5","10","20"):
                for mode in ("weekly","daily_shadow"):
                    m=data["horizons"][h][mode]
                    v=m["mean_net_excess_vs_spy"]
                    value="n/a" if v is None else f"{100*v:+.2f}%"
                    f.write(f"- {h} sessions, {mode}: {m['completed_cohorts']} complete / {m['recorded_cohorts']} recorded, avg net excess {value}\n")
                matched=data["horizons"][h]["matched_capital"]
                delta=matched.get("daily_minus_weekly_net_return")
                f.write(f"- {h} sessions, SAME $10k / five slots: {matched['status']}; daily minus weekly "
                        + ("n/a" if delta is None else f"{100*delta:+.2f}%")
                        + " (provisional, not validated).\\n")
            f.write("These samples do not authorize a daily trading strategy.\n")


if __name__=="__main__":
    main()
