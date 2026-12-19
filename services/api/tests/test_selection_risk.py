"""Risk explanations are observational only, never a model promotion gate."""
import pytest

from app.research.selection_risk import screen_pick,screen_selection


def pick(cid=1,sector="Health Care",coverage=.9):
    return {"company_id":cid,"ticker":f"T{cid}","rank":cid,
            "sector":sector,"score":70.,"financial_coverage":coverage,
            "contributions":{"financial":33.,"technical":24.,"analyst":7.,"earnings":6.}}


def observed(vol=.7,drawdown=-.25,momentum=-.12):
    return {"volatility_20d":vol,"drawdown_60d":drawdown,
            "momentum_20d":momentum}


def test_relative_volatility_drawdown_momentum_and_explanation_are_measured():
    result=screen_pick(pick(),observed(),{"volatility_20d":.30})
    assert result["review_status"]=="review"
    assert result["observed_flags"]==[
        "volatility_at_least_2x_spy",
        "drawdown_at_least_20pct",
        "momentum_20d_below_minus_10pct",
    ]
    assert result["measured"]["volatility_vs_spy_20d"]==pytest.approx(2.3333)
    assert [x["factor"] for x in result["documented_rank_contributors"]]==[
        "financial","technical","analyst"]
    assert result["missing_inputs"]==[]


def test_missing_values_never_mean_safety_and_nan_is_rejected():
    result=screen_pick(pick(coverage=None),{"volatility_20d":float("nan"),
        "drawdown_60d":None,"momentum_20d":None},{"volatility_20d":0})
    assert result["review_status"]=="unknown"
    assert result["observed_flags"]==[]
    assert set(result["missing_inputs"])=={
        "volatility_20d","spy_volatility_20d","drawdown_60d",
        "momentum_20d","financial_factor_coverage"}
    assert result["measured"]["volatility_vs_spy_20d"] is None


def test_no_threshold_flags_does_not_claim_model_certification():
    result=screen_pick(pick(),observed(.2,-.05,.03),{"volatility_20d":.3})
    assert result["review_status"]=="no_threshold_flag"
    assert result["observed_flags"]==[]
    assert result["measured"]["drawdown_60d"]==pytest.approx(-.05)


def test_low_factor_coverage_is_a_warning_not_a_changed_rank():
    raw=pick(coverage=.72)
    copy=dict(raw)
    result=screen_pick(raw,observed(.1,-.01,.04),{"volatility_20d":.25})
    assert result["observed_flags"]==["financial_factor_coverage_below_80pct"]
    assert result["rank"]==1
    assert raw==copy


def test_sector_concentration_flag_and_unavailable_sector_are_explicit():
    picks=[pick(1,"Materials"),pick(2,"Materials"),
           pick(3,"Materials"),pick(4,None),pick(5,"Energy")]
    features={p["company_id"]:observed(.2,-.03,.02) for p in picks}
    report=screen_selection(picks,features,{"volatility_20d":.3},
                            "2026-12-18","daily_shadow")
    assert report["sector_concentration_flags"]=={"Materials":3}
    assert report["missing_sector_count"]==1
    assert report["needs_risk_review"] is True
    assert [p["rank"] for p in report["company_flags"]]==[1,2,3,4,5]
    assert report["picks_count"]==5


def test_out_of_range_invalid_selection_fails_closed():
    with pytest.raises(ValueError,match="over five"):
        screen_selection([pick(x) for x in range(1,7)],{},None,"2026-12-18","weekly")
    with pytest.raises(ValueError,match="duplicate"):
        screen_selection([pick(1),pick(1)],{},None,"2026-12-18","weekly")
    with pytest.raises(ValueError,match="Unrecognized"):
        screen_selection([],{},None,"2026-12-18","production_trade")


def test_empty_cash_cohort_uses_no_fake_flags():
    report=screen_selection([],{},None,"2026-12-18","daily_shadow")
    assert report["company_flags"]==[]
    assert report["needs_risk_review"] is False
