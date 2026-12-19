"""Daily shadow is a prospective non-trading experiment, never a live signal."""
import pytest
from scripts import freeze_daily_shadow as shadow


class Q:
    def __init__(self,db):
        self.db=db
    def select(self,*args):return self
    def eq(self,*args):return self
    def limit(self,*args):return self
    def execute(self):
        return type("Response",(),{"data":[{"signal_date":self.db.existing}] if self.db.existing else []})()
    def upsert(self,row,**kwargs):
        assert kwargs=={"on_conflict":"signal_date","ignore_duplicates":True}
        self.db.saved.append(row)
        return self

class Db:
    def __init__(self,existing=None):
        self.existing=existing;self.saved=[]
    def table(self,name):
        assert name=="daily_shadow_cohorts"
        return Q(self)
    def rpc(self,name):
        assert name=="research_dashboard_candidates"
        return type("Response",(),{"execute":lambda unused:type("Result",(),{"data":[{
            "company_id":3,"ticker":"AAA","price_date":"2026-12-18",
            "as_of_date":"2026-12-18","current_price":100.} ]})()})()


def install_ranking(monkeypatch):
    monkeypatch.setattr(shadow,"validate",lambda db:{
        "ok":True,"expected_market_date":"2026-12-18"})
    monkeypatch.setattr(shadow,"load_inputs",lambda db,asof:{
        "companies":{3:{"sector":"Industrials"}}})
    monkeypatch.setattr(shadow,"recent_earnings",lambda db,rows:{})
    monkeypatch.setattr(shadow,"upcoming_earnings",lambda db,rows,asof:{})
    monkeypatch.setattr(shadow,"rank_candidates",lambda rows,inputs,asof,earnings,top,upcoming:(
        [{"row":rows[0],"score":77.5,"financial":{"coverage":.9}}],
        {"ranking_eligible":1,"weights":{"financial":.45,"technical":.35,"analyst":.10,"earnings":.10}}))


def test_shadow_frozen_once_and_labeled_non_trading(monkeypatch):
    install_ranking(monkeypatch)
    db=Db()
    result=shadow.freeze_shadow(db,"2026-12-18")
    assert result=={"status":"frozen","signal_date":"2026-12-18","count":1,"tickers":["AAA"]}
    assert len(db.saved)==1
    stored=db.saved[0]
    assert stored["status"]=="paper_only"
    assert stored["policy_version"]=="daily-shadow-v1"
    assert stored["picks"]==[{"rank":1,"company_id":3,"ticker":"AAA","score":77.5,
        "selection_close":100.,"sector":"Industrials","financial_coverage":.9}]
    assert not stored["metadata"]["trading_enabled"]
    assert stored["metadata"]["entry_policy"]=="next_session_close"
    db.existing="2026-12-18"
    assert shadow.freeze_shadow(db,"2026-12-18")["status"]=="already_frozen"
    assert len(db.saved)==1


def test_stale_or_incomplete_market_refused(monkeypatch):
    install_ranking(monkeypatch)
    db=Db()
    monkeypatch.setattr(shadow,"current_candidates",lambda rows:("2026-12-17",rows))
    with pytest.raises(RuntimeError,match="snapshots are stale"):
        shadow.freeze_shadow(db,"2026-12-18")
    monkeypatch.setattr(shadow,"validate",lambda db:{
        "ok":False,"expected_market_date":"2026-12-18"})
    with pytest.raises(RuntimeError,match="fully validated"):
        shadow.freeze_shadow(db,"2026-12-18")
    assert not db.saved


def test_no_five_pick_padding(monkeypatch):
    install_ranking(monkeypatch)
    monkeypatch.setattr(shadow,"rank_candidates",lambda *args,**kwargs:(
        [],{"ranking_eligible":0,"weights":{}}))
    db=Db()
    result=shadow.freeze_shadow(db,"2026-12-18")
    assert result["count"]==0
    assert db.saved[0]["picks"]==[]
