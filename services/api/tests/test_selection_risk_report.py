"""Read-only integration checks: frozen companies, exact-date price features."""
import pytest

from scripts.report_selection_risk import report


class Query:
    def __init__(self,db,table):
        self.db=db
        self.table=table
        self.predicates=[]
        self.sort=None
        self.max_rows=None
    def select(self,*args):
        return self
    def eq(self,column,value):
        self.predicates.append((column,value))
        return self
    def in_(self,column,values):
        self.predicates.append((column,set(values)))
        return self
    def order(self,column,desc=False):
        self.sort=(column,desc)
        return self
    def limit(self,n):
        self.max_rows=n
        return self
    def execute(self):
        self.db.reads.append((self.table,list(self.predicates)))
        rows=list(self.db.tables[self.table])
        for col,val in self.predicates:
            if isinstance(val,set):
                rows=[r for r in rows if r.get(col) in val]
            else:
                rows=[r for r in rows if r.get(col)==val]
        if self.sort:
            col,desc=self.sort
            rows.sort(key=lambda r:r[col],reverse=desc)
        if self.max_rows is not None:
            rows=rows[:self.max_rows]
        return type("Response",(),{"data":rows})()


class Db:
    def __init__(self):
        self.reads=[]
        self.tables={
            "companies":[{"id":999,"ticker":"SPY"}],
            "recommendation_cohorts":[{
                "signal_date":"2026-12-11","status":"published","expected_picks":1,
                "metadata":{"picks":[{"company_id":11,"ticker":"WK","score":72,
                          "financial":{"coverage":.9},
                          "contributions":{"financial":33.,"technical":24.}}]},
            }],
            "research_predictions":[{
                "company_id":11,"rank":1,"signal_date":"2026-12-11",
                "horizon_days":5,
                "model_diagnostics":{"selection_context":{"sector":"Materials"}},
            }],
            "daily_shadow_cohorts":[{
                "signal_date":"2026-12-18","status":"paper_only",
                "picks":[{"company_id":21,"rank":1,"ticker":"DY","score":65.,
                          "sector":"Energy","financial_coverage":.9}],
            }],
            "price_features":[
                {"company_id":999,"feature_date":"2026-12-11",
                 "volatility_20d":.3,"drawdown_60d":-.02,"momentum_20d":.01},
                {"company_id":11,"feature_date":"2026-12-11",
                 "volatility_20d":.7,"drawdown_60d":-.25,"momentum_20d":-.11},
                {"company_id":999,"feature_date":"2026-12-18",
                 "volatility_20d":.3,"drawdown_60d":-.05,"momentum_20d":.02},
                {"company_id":21,"feature_date":"2026-12-18",
                 "volatility_20d":.2,"drawdown_60d":-.04,"momentum_20d":.03},
                # A future observation must NEVER influence Dec 11's review.
                {"company_id":11,"feature_date":"2026-12-18",
                 "volatility_20d":.1,"drawdown_60d":0,"momentum_20d":.25},
            ],
        }
    def table(self,name):
        return Query(self,name)


def test_report_uses_only_exact_signal_date_and_frozen_sector():
    db=Db()
    result=report(db)
    weekly=result["comparisons"]["weekly"]
    daily=result["comparisons"]["daily_shadow"]
    assert weekly["signal_date"]=="2026-12-11"
    assert daily["signal_date"]=="2026-12-18"
    assert weekly["company_flags"][0]["sector"]=="Materials"
    assert weekly["company_flags"][0]["observed_flags"]==[
        "volatility_at_least_2x_spy",
        "drawdown_at_least_20pct",
        "momentum_20d_below_minus_10pct",
    ]
    assert daily["company_flags"][0]["review_status"]=="no_threshold_flag"
    assert daily["company_flags"][0]["documented_rank_contributors"]==[]
    assert result["trading_enabled"] is False
    assert result["validated_predictive_risk"] is False
    risk_reads=[dict(filters) for table,filters in db.reads if table=="price_features"]
    assert {x["feature_date"] for x in risk_reads}=={"2026-12-11","2026-12-18"}
    assert len(risk_reads)==2


def test_missing_asof_record_is_unknown_not_safely_imputed():
    db=Db()
    db.tables["price_features"]=[r for r in db.tables["price_features"]
                                 if not(r["company_id"]==11 and r["feature_date"]=="2026-12-11")]
    result=report(db)
    weekly=result["comparisons"]["weekly"]
    assert weekly["company_flags"][0]["review_status"]=="unknown"
    assert "volatility_20d" in weekly["company_flags"][0]["missing_inputs"]
    assert weekly["company_flags"][0]["observed_flags"]==[]


def test_inconsistent_frozen_weekly_prediction_count_fails_closed():
    db=Db()
    db.tables["research_predictions"]=[]
    with pytest.raises(RuntimeError,match="diagnostics incomplete"):
        report(db)
