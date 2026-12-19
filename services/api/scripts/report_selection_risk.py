"""Read-only risk observability over latest immutable weekly/daily selections.

Queries *exact* selected signal dates; no latest-date substitutions and no
rewriting selections. Historical price_features can be recomputed, so these
risk observations are explicitly NOT claimed to be immutable PIT snapshots.
"""
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

API_DIR=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(API_DIR))
load_dotenv(API_DIR/".env")

from app.db.client import get_supabase
from app.research.selection_risk import RISK_REPORT_VERSION, screen_selection


def report(db):
    weekly=(db.table("recommendation_cohorts")
            .select("signal_date,status,expected_picks,metadata")
            .eq("status","published").order("signal_date",desc=True).limit(1)
            .execute().data or [])
    shadow=(db.table("daily_shadow_cohorts")
            .select("signal_date,status,picks")
            .eq("status","paper_only").order("signal_date",desc=True).limit(1)
            .execute().data or [])
    benchmark=(db.table("companies").select("id").eq("ticker","SPY")
               .limit(1).execute().data or [])
    if not benchmark:
        raise RuntimeError("SPY reference company missing; cannot compare risk")
    spy_id=benchmark[0]["id"]
    selections=[]
    if weekly:
        item=weekly[0]
        signal_date=item["signal_date"]
        stored_picks=(item.get("metadata") or {}).get("picks") or []
        expected=item.get("expected_picks")
        if len(stored_picks)!=expected:
            raise RuntimeError("Published weekly selection count is inconsistent")
        diagnoses=(db.table("research_predictions")
                   .select("company_id,rank,model_diagnostics")
                   .eq("signal_date",signal_date).eq("horizon_days",5)
                   .execute().data or [])
        if len(diagnoses)!=expected or len({r["company_id"] for r in diagnoses})!=expected:
            raise RuntimeError("Weekly ranking diagnostics incomplete")
        by_id={r["company_id"]:r for r in diagnoses}
        weekly_picks=[]
        for raw in stored_picks:
            cid=raw["company_id"]
            if cid not in by_id:
                raise RuntimeError("Weekly frozen selection/diagnostic company mismatch")
            diag=by_id[cid].get("model_diagnostics") or {}
            context=diag.get("selection_context") or {}
            weekly_picks.append({
                "company_id":cid,"ticker":raw.get("ticker"),
                "rank":by_id[cid]["rank"],"score":raw.get("score"),
                "sector":context.get("sector"),
                "financial_coverage":(raw.get("financial") or {}).get("coverage"),
                "contributions":raw.get("contributions") or {},
            })
        selections.append(("weekly",signal_date,weekly_picks))
    if shadow:
        item=shadow[0]
        picks=item.get("picks") or []
        selections.append(("daily_shadow",item["signal_date"],picks))
    feature_dates=defaultdict(set)
    for _,day,picks in selections:
        feature_dates[day].update([spy_id]+[p["company_id"] for p in picks])
    features_by_date={}
    for day,ids in feature_dates.items():
        rows=(db.table("price_features")
              .select("company_id,feature_date,volatility_20d,drawdown_60d,momentum_20d")
              .eq("feature_date",day).in_("company_id",sorted(ids))
              .execute().data or [])
        if any(r.get("feature_date")!=day for r in rows):
            raise RuntimeError("Cross-date risk features rejected")
        features_by_date[day]={r["company_id"]:r for r in rows}
    results={}
    for kind,day,picks in selections:
        features=features_by_date.get(day,{})
        results[kind]=screen_selection(
            picks,features,features.get(spy_id),day,kind)
    return {
        "risk_report_version":RISK_REPORT_VERSION,
        "observed_at":datetime.now(timezone.utc).isoformat(),
        "selection_types":list(results),
        "comparisons":results,
        "market_data_policy":"strict_matching_feature_date_only",
        "trading_enabled":False,
        "validated_predictive_risk":False,
        "data_lineage_caveat":"Latest selection membership and ranks were frozen at publication. "
                              "The risk overlays re-read historical feature_date rows at report time; "
                              "the database may recompute these rows, so old overlays are NOT "
                              "immutable point-in-time evidence.",
        "limits":[
            "Heuristic thresholds are review prompts, not backtested forecasts or stop levels.",
            "SPY volatility comparison is a ratio of same-source 20d statistics; no assumed annualization.",
            "Missing risk inputs are explicitly unknown, never low risk.",
            "Sector concentration is measured within the five suggestions, not a user's actual holdings.",
            "No earnings-calendar, valuation or liquidity execution guarantee is implied.",
            "The report never updates the production ranker, published predictions or paper cohorts.",
        ],
    }


def main():
    data=report(get_supabase())
    target=API_DIR/"selection_risk_report.json"
    target.write_text(json.dumps(data,indent=2,default=str)+"\n",encoding="utf-8")
    brief={}
    for kind,cohort in data["comparisons"].items():
        brief[kind]={
            "signal_date":cohort["signal_date"],
            "picks":cohort["picks_count"],
            "review":cohort["needs_risk_review"],
            "sector_concentration":cohort["sector_concentration_flags"],
            "pick_flags":{p["ticker"]:p["observed_flags"] for p in cohort["company_flags"]},
            "unknown":{p["ticker"]:p["missing_inputs"] for p in cohort["company_flags"] if p["missing_inputs"]},
        }
    print("Non-trading selection risk:",json.dumps(brief,ensure_ascii=False),flush=True)
    summary=os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary,"a",encoding="utf-8") as f:
            f.write("\n### Frozen-selection risk review (informational only)\n")
            for kind,cohort in data["comparisons"].items():
                f.write(f"- {kind} ({cohort['signal_date']}): "
                        f"{cohort['picks_count']} picks; "
                        f"review={'yes' if cohort['needs_risk_review'] else 'no threshold flag'}; "
                        f"sector crowding={cohort['sector_concentration_flags']}\n")
                for pick in cohort["company_flags"]:
                    details="; ".join(pick["observed_flags"]) or "no measured threshold flag"
                    if pick["missing_inputs"]:
                        details+="; unknown="+",".join(pick["missing_inputs"])
                    f.write(f"  - {pick['ticker']}: {details}\n")
            f.write("No ranking or trades changed; thresholds are not validated risk predictions.\n")


if __name__=="__main__":
    main()
