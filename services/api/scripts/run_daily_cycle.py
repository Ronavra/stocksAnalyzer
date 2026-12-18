import subprocess, sys, traceback, time, os
from datetime import datetime, timezone, timedelta
from pathlib import Path
from dotenv import load_dotenv

HERE=Path(__file__).resolve().parent
API_DIR=HERE.parent
sys.path.insert(0,str(API_DIR))
load_dotenv(API_DIR/".env")
from app.db.client import get_supabase
from scripts.validate_daily_cycle import validate

PY=sys.executable
RUN_DEADLINE=time.monotonic()+180*60

def run(name,*args):
    print(f"\n=== {name} ===",flush=True)
    started=time.monotonic()
    remaining=RUN_DEADLINE-time.monotonic()
    if remaining<=0:
        raise TimeoutError("Daily refresh exceeded its 180-minute execution budget")
    subprocess.run([PY,str(HERE/name),*args],check=True,timeout=remaining)
    return round(time.monotonic()-started,2)

def retry_missing_current_prices(db, check, runner=run, validator=validate):
    """One bounded retry for a few provider-omitted current closes.

    Never invent prices or widen the acceptance gate. The initial price pass
    is capped at 550 Twelve Data attempts, and a failed workflow retry uses
    at most 150; the extra 10-attempt budget remains within the free 800/day
    cap even when both passes run.
    """
    missing=sorted(set(check.get("missing_prices") or []))
    if not 1<=len(missing)<=5 or check.get("universe_companies",0)<500:
        return check, None
    print(f"Retrying {len(missing)} unpriced tickers once: {missing}",flush=True)
    duration=runner("ingest_prices.py","--tickers",*missing,
                    "--daily-credit-budget","10")
    return validator(db), duration


if __name__=="__main__":
    db=get_supabase()
    started=datetime.now(timezone.utc).isoformat()
    claim=db.rpc("claim_daily_market_refresh",{"p_force":os.getenv("FORCE_DAILY_REFRESH","false").lower()=="true"}).execute().data or {}
    if not claim.get("run"):
        print("Daily refresh already completed or claimed by another scheduler; skipping.")
        sys.exit(0)
    run_id=claim["id"]
    timings={}
    check=None
    try:
        timings["membership_sync_seconds"]=run("sync_sp500.py")
        timings["ingest_prices_seconds"]=run("ingest_prices.py","--all","--daily-credit-budget",os.getenv("PRICE_CREDIT_BUDGET","550"))
        price_check=validate(db)
        price_check,retry_seconds=retry_missing_current_prices(db,price_check)
        if retry_seconds is not None:
            timings["targeted_price_retry_seconds"]=retry_seconds
        check=price_check
        if price_check["missing_prices"] or price_check["universe_companies"] < 500:
            raise RuntimeError("Price ingestion incomplete for {}: {}/{} companies; missing_prices={}; aborting before features/scan".format(
                price_check["expected_market_date"],price_check["price_companies"],price_check["universe_companies"],price_check["missing_prices"]))
        timings["features_seconds"]=run("build_daily_price_features.py")
        quality=db.rpc("price_session_quality",{"p_since":(datetime.now(timezone.utc).date()-timedelta(days=29)).isoformat()}).execute().data or {}
        if quality.get("incorrect_labels",0):
            raise RuntimeError(f"Incorrect market-session labels: {quality['incorrect_labels']}")
        timings["scan_seconds"]=run("scan_setups.py")
        timings["evaluation_seconds"]=run("evaluate_signals.py")
        check=validate(db)
        metadata={"timings":timings,"missing_prices":check["missing_prices"],"missing_features":check["missing_features"],"price_session_quality":quality}
        update={"finished_at":datetime.now(timezone.utc).isoformat(),"status":"success" if check["ok"] else "error",
                "expected_market_date":check["expected_market_date"],"latest_price_date":check["latest_price_date"],
                "latest_feature_date":check["latest_feature_date"],"price_companies":check["price_companies"],
                "feature_companies":check["feature_companies"],"error_message":check["error_message"],"metadata":metadata}
        if run_id:
            db.table("pipeline_runs").update(update).eq("id",run_id).eq("status","running").execute()
        if not check["ok"]:
            raise RuntimeError(check["error_message"])
        print(f"\nDaily market refresh validated successfully. timings={timings}")
    except Exception as exc:
        if run_id:
            details={key:check.get(key) for key in ("expected_market_date","latest_price_date","latest_feature_date",
                "price_companies","feature_companies")} if check else {}
            db.table("pipeline_runs").update({"finished_at":datetime.now(timezone.utc).isoformat(),"status":"error",
                "error_message":str(exc)[:2000],**details,"metadata":{"timings":timings,
                    "freshness":check}}).eq("id",run_id).eq("status","running").execute()
        traceback.print_exc()
        raise
