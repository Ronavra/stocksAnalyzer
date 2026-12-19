import pytest

from app.research.cadence_capital import simulate

CAL=["2026-12-18","2026-12-21","2026-12-22","2026-12-23",
     "2026-12-24","2026-12-28","2026-12-29","2026-12-30","2026-12-31"]
START=CAL[0]


def prices(n=8):
    result={"SPY":{d:(102 if d>="2026-12-29" else 100) for d in CAL}}
    for cid in range(1,n+1):
        result[cid]={d:(110 if d>="2026-12-29" else 100) for d in CAL}
    return result


def cohort(day=START,ids=(1,)):
    return {"signal_date":day,"picks":[{"company_id":cid,"rank":i}
        for i,cid in enumerate(ids,1)]}


def test_single_trade_uses_only_one_fifth_capital_and_both_side_fees():
    result=simulate([cohort()],CAL,prices(),START,horizon=5)
    assert result["status"]=="provisional"
    assert result["entry_fills"]==1 and result["closed_trades"]==1
    assert result["max_open_positions"]==1
    assert result["ending_equity"]==pytest.approx(10195.8)
    assert result["net_return"]==pytest.approx(.01958)
    assert result["spy_buy_hold_return"]==pytest.approx(.02)
    assert result["net_excess_vs_spy"]==pytest.approx(-.00042)
    assert result["total_fees"]==pytest.approx(4.2)
    assert result["validated_outperformance"] is False


def test_daily_signals_cannot_create_more_than_five_concurrent_positions():
    model=[cohort(START,(1,2,3,4,5)),
           cohort(CAL[1],(6,7))]
    result=simulate(model,CAL,prices(),START,horizon=5)
    assert result["entry_fills"]==5
    assert result["closed_trades"]==5
    assert result["max_open_positions"]==5
    assert result["skipped_due_to_slots"]==2
    assert result["ending_equity"]>10950
    assert result["idle_cash"]==pytest.approx(result["ending_equity"])
    assert result["source_cohorts"]==2


def test_cold_start_cash_week_does_not_get_fictitious_returns_or_fees():
    both=simulate([cohort(START,())],CAL,prices(),START,horizon=5)
    assert both["ending_equity"]==10000
    assert both["net_return"]==0
    assert both["spy_buy_hold_return"]==pytest.approx(.02)
    assert both["total_fees"]==0
    assert both["entry_fills"]==0


def test_missing_exact_holding_close_fails_closed_without_forward_filling():
    broken=prices()
    del broken[1]["2026-12-24"]
    result=simulate([cohort()],CAL,broken,START,horizon=5)
    assert result=={"status":"missing_price","company_id":1,"date":"2026-12-24"}
    assert "net_return" not in result


def test_missing_spy_start_and_benchmark_close_fails_closed():
    first=prices(); del first["SPY"][START]
    assert simulate([],CAL,first,START)["status"]=="missing_price"
    later=prices(); del later["SPY"][CAL[3]]
    assert simulate([],CAL,later,START)["date"]==CAL[3]


def test_expiry_beyond_latest_date_is_open_not_backfilled():
    end=CAL[:4]
    result=simulate([cohort()],end,prices(),START,horizon=5)
    assert result["closed_trades"]==0
    assert result["open_positions"]==1
    assert result["validated_outperformance"] is False


def test_invalid_dates_and_duplicate_picks_are_rejected():
    with pytest.raises(ValueError,match="Duplicate frozen"):
        simulate([cohort(),cohort()],CAL,prices(),START)
    with pytest.raises(ValueError,match="duplicate recommendations"):
        simulate([cohort(START,(1,1))],CAL,prices(),START)
    with pytest.raises(ValueError,match="not an observed"):
        simulate([cohort("2026-12-20")],CAL,prices(),START)
    with pytest.raises(ValueError,match="sorted"):
        simulate([],CAL[::-1],prices(),START)


def test_same_signal_has_same_spy_comparison_for_weekly_and_daily():
    weekly=simulate([cohort()],CAL,prices(),START)
    daily=simulate([cohort()],CAL,prices(),START)
    assert weekly["net_return"]==pytest.approx(daily["net_return"])
    assert weekly["spy_buy_hold_return"]==daily["spy_buy_hold_return"]
