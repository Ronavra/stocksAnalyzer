"""Regression checks for incomplete provider responses and workflow ownership."""
from pathlib import Path

from scripts.run_daily_cycle import retry_missing_current_prices


def freshness(missing=(), universe=504):
    return {"missing_prices":list(missing),"universe_companies":universe,
            "ok":not missing}


def test_one_missing_price_gets_small_budget_retry_and_revalidation():
    calls=[]
    def runner(*args):
        calls.append(args)
        return 2.5
    def validate(_db):
        return freshness()
    result,seconds=retry_missing_current_prices(object(),freshness(["WST"]),
                                                  runner=runner,validator=validate)
    assert result["ok"]
    assert seconds==2.5
    assert calls==[("ingest_prices.py","--tickers","WST",
                    "--daily-credit-budget","10")]


def test_retry_is_deterministically_sorted_and_deduplicated():
    calls=[]
    result,_=retry_missing_current_prices(object(),freshness(["Z","A","Z"]),
            runner=lambda *args: calls.append(args) or 0,
            validator=lambda db:freshness(["Z"]))
    assert calls==[("ingest_prices.py","--tickers","A","Z",
                    "--daily-credit-budget","10")]
    # A retry that still has a missing price MUST fail the original quality gate.
    assert not result["ok"]
    assert result["missing_prices"]==["Z"]


def test_no_retry_when_complete_or_a_large_failure():
    def forbid(*args):
        raise AssertionError("provider must not be called")
    for check in (freshness(),freshness([f"S{i}" for i in range(6)]),
                  freshness(["WST"],universe=499)):
        result,elapsed=retry_missing_current_prices(object(),check,runner=forbid,
                    validator=forbid)
        assert result is check
        assert elapsed is None


def test_weekly_publication_does_not_own_portfolio_refresh():
    root=Path(__file__).resolve().parents[3]
    weekly=(root/".github/workflows/weekly-signals.yml").read_text()
    daily=(root/".github/workflows/daily-research.yml").read_text()
    assert "run: python scripts/run_weekly_cycle.py" in weekly
    assert "run: python scripts/refresh_active_portfolio.py" not in weekly
    assert "python scripts/refresh_active_portfolio.py" in daily
