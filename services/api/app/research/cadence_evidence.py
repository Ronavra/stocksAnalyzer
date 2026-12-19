"""Unbiased forward-only cadence comparisons with exact next-session closes.

No backfilled daily decisions; ignore missing observations rather than guessing.
All returns are equal-weight, non-compounded, and quoted net of an assumed
20-bp stock round trip, with SPY gross as the stricter comparison.
"""
from math import isfinite
from statistics import mean

from app.research.weekly_rank_metrics import execution_dates, executed_return, ROUND_TRIP_COST


def _positive(value):
    try:
        value=float(value)
        return value if isfinite(value) and value>0 else None
    except (TypeError,ValueError):
        return None


def score_cohort(signal_date,picks,calendar,prices,horizon):
    """Returns None for immature or partially observed sessions (fail closed).

    prices maps company id to {YYYY-MM-DD: close}; 'SPY' is the benchmark key.
    A genuine cash week gets zero return and zero trading costs.
    """
    dates=execution_dates(calendar,signal_date,horizon)
    if dates is None:
        return None
    spy=executed_return(prices.get("SPY",{}),dates)
    if spy is None:
        return None
    returns=[]
    ids=set()
    for p in picks:
        cid=p["company_id"]
        if cid in ids:
            return None
        ids.add(cid)
        r=executed_return(prices.get(cid,{}),dates)
        if r is None:
            return None
        returns.append(r)
    gross=mean(returns) if returns else 0.
    net=gross-(ROUND_TRIP_COST if returns else 0.)
    return {"signal_date":signal_date,"horizon_days":horizon,
            "picks":len(returns),"entry_date":dates[0],"exit_date":dates[1],
            "gross_return":gross,"net_return":net,"spy_return":spy,
            "net_excess_vs_spy":net-spy}


def summarize(mode,cohorts,calendar,prices,horizon=5):
    complete=[]; pending=[]
    for c in sorted(cohorts,key=lambda x:x["signal_date"]):
        outcome=score_cohort(c["signal_date"],c["picks"],calendar,prices,horizon)
        if outcome is None:
            pending.append(c["signal_date"])
        else:
            complete.append(outcome)
    out={"mode":mode,"horizon_days":horizon,"recorded_cohorts":len(cohorts),
         "completed_cohorts":len(complete),"pending_cohorts":len(pending),
         "pending_dates":pending,
         "assumed_stock_round_trip_cost":ROUND_TRIP_COST,
         "benchmark_cost":0.,"entry_policy":"next_session_close",
         "sample_unit":"signal_date",
         "independent_observations":False if mode=="daily_shadow" else None,
         "validated_outperformance":False,
         "minimum_cohorts_for_initial_review":26,
         "per_cohort":complete}
    if complete:
        excess=[x["net_excess_vs_spy"] for x in complete]
        out.update({"mean_net_return":mean(x["net_return"] for x in complete),
                    "mean_spy_return":mean(x["spy_return"] for x in complete),
                    "mean_net_excess_vs_spy":mean(excess),
                    "beat_spy_rate":mean(x>0 for x in excess),
                    "worst_net_excess_vs_spy":min(excess),
                    "eligible_for_initial_review":len(complete)>=26})
    else:
        out.update({"mean_net_return":None,"mean_spy_return":None,
                    "mean_net_excess_vs_spy":None,"beat_spy_rate":None,
                    "worst_net_excess_vs_spy":None,
                    "eligible_for_initial_review":False})
    return out
