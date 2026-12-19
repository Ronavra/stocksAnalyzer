"""Non-trading risk flags and grounded explanations for frozen selections.

These are explanatory *screening flags*, not calibrated probabilities,
position sizing, model ranks, stop-loss levels or trading instructions.
Never mutate selection records based on these observations.
"""
from collections import Counter
from math import isfinite

RISK_REPORT_VERSION = "risk-observability-v1"
VOLATILITY_VS_SPY_REVIEW = 2.0
DRAWDOWN_REVIEW = -0.20
MOMENTUM_REVIEW = -0.10
SECTOR_LIMIT = 2


def numeric(value):
    try:
        result=float(value)
        return result if isfinite(result) else None
    except (ValueError, TypeError, OverflowError):
        return None


def screen_pick(pick, feature, spy_feature):
    """Flag only measured, same-date evidence; unknown != safe."""
    feature=feature or {}
    spy_feature=spy_feature or {}
    volatility=numeric(feature.get("volatility_20d"))
    benchmark_vol=numeric(spy_feature.get("volatility_20d"))
    drawdown=numeric(feature.get("drawdown_60d"))
    momentum=numeric(feature.get("momentum_20d"))
    coverage=numeric(pick.get("financial_coverage"))
    missing=[]
    flags=[]
    if volatility is None or volatility<0:
        missing.append("volatility_20d")
    if benchmark_vol is None or benchmark_vol<=0:
        missing.append("spy_volatility_20d")
    ratio=(volatility/benchmark_vol if volatility is not None and volatility>=0
           and benchmark_vol is not None and benchmark_vol>0 else None)
    if ratio is not None and ratio>=VOLATILITY_VS_SPY_REVIEW:
        flags.append("volatility_at_least_2x_spy")
    if drawdown is None:
        missing.append("drawdown_60d")
    elif drawdown<=DRAWDOWN_REVIEW:
        flags.append("drawdown_at_least_20pct")
    if momentum is None:
        missing.append("momentum_20d")
    elif momentum<=MOMENTUM_REVIEW:
        flags.append("momentum_20d_below_minus_10pct")
    if coverage is None:
        missing.append("financial_factor_coverage")
    elif not 0<=coverage<=1:
        missing.append("valid_financial_factor_coverage")
    elif coverage<0.8:
        flags.append("financial_factor_coverage_below_80pct")

    contributions=pick.get("contributions") or {}
    valid_contributions=[
        (str(factor),float(numeric(value)))
        for factor,value in contributions.items() if numeric(value) is not None]
    main_drivers=[{"factor":k,"points":v} for k,v in
                  sorted(valid_contributions,key=lambda pair:(-pair[1],pair[0]))[:3]]
    return {
        "company_id":pick["company_id"],
        "ticker":pick.get("ticker"),
        "rank":pick.get("rank"),
        "sector":pick.get("sector"),
        "selection_score":numeric(pick.get("score")),
        "financial_factor_coverage":coverage,
        "measured":{
            # A relative comparison avoids mislabeling the unverified unit of
            # the provider's raw 20-day volatility statistic.
            "volatility_vs_spy_20d":round(ratio,4) if ratio is not None else None,
            "drawdown_60d":drawdown,
            "momentum_20d":momentum,
        },
        "observed_flags":flags,
        "missing_inputs":missing,
        "review_status":"unknown" if missing else "review" if flags else "no_threshold_flag",
        "documented_rank_contributors":main_drivers,
    }


def screen_selection(picks,features,spy_feature,signal_date,kind):
    if kind not in ("weekly","daily_shadow"):
        raise ValueError("Unrecognized research selection type")
    if len(picks)>5 or len({p["company_id"] for p in picks})!=len(picks):
        raise ValueError("Selection has over five or duplicate companies")
    if any(p.get("rank") is None for p in picks):
        raise ValueError("Each pick needs its frozen selection rank")
    sorted_picks=sorted(picks,key=lambda p:(int(p["rank"]),str(p["company_id"])))
    item_risks=[screen_pick(p,features.get(p["company_id"]),spy_feature)
                for p in sorted_picks]
    sectors=Counter(p["sector"] for p in sorted_picks if p.get("sector"))
    crowded={s:n for s,n in sectors.items() if n>SECTOR_LIMIT}
    unavailable_sector=sum(not p.get("sector") for p in sorted_picks)
    return {
        "kind":kind,"signal_date":signal_date,
        "picks_count":len(sorted_picks),
        "company_flags":item_risks,
        "sector_counts":dict(sorted(sectors.items())),
        "sector_concentration_flags":crowded,
        "missing_sector_count":unavailable_sector,
        "needs_risk_review":bool(crowded or unavailable_sector or any(
            p["review_status"]!="no_threshold_flag" for p in item_risks)),
        "warning":"Risk review only; not a prediction or an instruction to buy or sell.",
        "thresholds":{
            "relative_volatility_vs_spy_20d":VOLATILITY_VS_SPY_REVIEW,
            "drawdown_60d":DRAWDOWN_REVIEW,
            "momentum_20d":MOMENTUM_REVIEW,
            "sector_max_without_flag":SECTOR_LIMIT,
        },
    }
