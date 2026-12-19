import pytest

from app.research.cadence_evidence import score_cohort, summarize

CALENDAR=["2026-12-18","2026-12-21","2026-12-22","2026-12-23",
          "2026-12-24","2026-12-28","2026-12-29","2026-12-30"]


def closes():
    return {
        "SPY":{"2026-12-21":200,"2026-12-29":204},
        1:{"2026-12-21":100,"2026-12-29":110},
        2:{"2026-12-21":100,"2026-12-29":100},
    }


def test_five_sessions_next_close_and_costs_match_spy():
    row=score_cohort("2026-12-18",[{"company_id":1},{"company_id":2}],
                     CALENDAR,closes(),5)
    assert (row["entry_date"],row["exit_date"])==("2026-12-21","2026-12-29")
    assert row["gross_return"]==pytest.approx(.05)
    assert row["net_return"]==pytest.approx(.048)
    assert row["spy_return"]==pytest.approx(.02)
    assert row["net_excess_vs_spy"]==pytest.approx(.028)


def test_incomplete_or_wrong_session_remains_pending():
    price=closes()
    assert score_cohort("2026-12-18",[{"company_id":1}],CALENDAR[:-2],price,5) is None
    assert score_cohort("2026-12-18",[{"company_id":1},{"company_id":3}],CALENDAR,price,5) is None
    assert score_cohort("2026-12-18",[{"company_id":1},{"company_id":1}],CALENDAR,price,5) is None
    assert score_cohort("2026-12-17",[{"company_id":1}],CALENDAR,price,5) is None
    price["SPY"].pop("2026-12-29")
    assert score_cohort("2026-12-18",[{"company_id":1}],CALENDAR,price,5) is None


def test_no_picks_is_cash_and_does_not_pay_stock_trade_costs():
    result=score_cohort("2026-12-18",[],CALENDAR,closes(),5)
    assert result["net_return"]==0.
    assert result["net_excess_vs_spy"]==pytest.approx(-.02)


def test_scorecard_no_claim_without_26_complete_forward_cohorts():
    rows=[{"signal_date":"2026-12-18","picks":[{"company_id":1}]},
          {"signal_date":"2026-12-30","picks":[{"company_id":1}]}]
    result=summarize("daily_shadow",rows,CALENDAR,closes(),5)
    assert result["recorded_cohorts"]==2
    assert result["completed_cohorts"]==1
    assert result["pending_dates"]==["2026-12-30"]
    assert result["mean_net_excess_vs_spy"]==pytest.approx(.078)
    assert result["eligible_for_initial_review"] is False
    assert result["validated_outperformance"] is False
    assert result["independent_observations"] is False


def test_empty_cohort_history_never_implies_outperformance():
    x=summarize("weekly",[],CALENDAR,closes(),5)
    assert x["completed_cohorts"]==0
    assert x["mean_net_excess_vs_spy"] is None
    assert x["validated_outperformance"] is False
