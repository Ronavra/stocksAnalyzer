"""Read-only, equal-capital simulator for prospective weekly vs daily signals.

A portfolio starts EMPTY on the first daily shadow signal close. Both
strategies start with the same cash and see only cohorts frozen on/before
the session that schedules an entry. No leverage, no fractional slot
reinvestment, no invented fills, no future price carry-forward.
"""
from math import isfinite

from .weekly_rank_metrics import ROUND_TRIP_COST

INITIAL_CAPITAL = 10000.0
MAX_POSITIONS = 5
FEE_PER_SIDE = ROUND_TRIP_COST / 2.0


def _positive(value):
    try:
        result = float(value)
        return result if isfinite(result) and result > 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def simulate(cohorts, calendar, prices, start_date, horizon=5,
             initial_capital=INITIAL_CAPITAL, max_positions=MAX_POSITIONS):
    """Evaluate the *actual deployability* of signal frequency with fixed cash.

    'prices' is {company_id: {session_date: verified close}, 'SPY': {...}}.
    Each slot uses at most initial_cash/max_positions dollars of shares
    (plus entry fee). Exits happen exactly 'horizon' NYSE sessions after
    an assumed next-session-close entry. A signal cannot reuse full capital
    while earlier positions are open.

    If any required close for a held or newly bought ticker is absent,
    fail closed and return an incomplete result. No forward filling.
    """
    if horizon not in (5, 10, 20) or max_positions < 1 or initial_capital <= 0:
        raise ValueError("Invalid portfolio parameters")
    if sorted(set(calendar)) != calendar or start_date not in calendar:
        raise ValueError("Market calendar must be sorted, unique, and contain start date")
    if any(c.get("signal_date") is None for c in cohorts):
        raise ValueError("All cohorts require signal_date")

    initial_cash=float(initial_capital)
    cash=initial_cash
    spy=prices.get("SPY",{})
    first_index=calendar.index(start_date)
    first_spy=_positive(spy.get(start_date))
    if first_spy is None:
        return {"status":"missing_price","ticker":"SPY","date":start_date}
    scheduled={}
    index={day:i for i,day in enumerate(calendar)}
    observed_signal_dates=set()
    for cohort in cohorts:
        day=cohort["signal_date"]
        if day<start_date:
            continue
        if day in observed_signal_dates:
            raise ValueError("Duplicate frozen signal date")
        observed_signal_dates.add(day)
        if day not in index:
            raise ValueError(f"Signal date is not an observed NYSE session: {day}")
        entry_index=index[day]+1
        if entry_index>=len(calendar):
            continue
        picks=cohort["picks"]
        ids=[p["company_id"] for p in picks]
        if len(ids)!=len(set(ids)) or len(ids)>MAX_POSITIONS:
            raise ValueError("Invalid or duplicate recommendations")
        sorted_picks=sorted(picks,key=lambda p:(int(p.get("rank",99)),str(p["company_id"])))
        scheduled[entry_index]=sorted_picks

    positions={}
    fees=0.
    fills=[]
    skipped_for_capacity=0
    skipped_held=0
    invested_share_total=0.
    measured_sessions=0
    maximum_positions=0
    for session_index in range(first_index,len(calendar)):
        day=calendar[session_index]
        last_spy=_positive(spy.get(day))
        if last_spy is None:
            return {"status":"missing_price","ticker":"SPY","date":day}
        # Exit first at the same close, then use freed slot/cash for a
        # previously scheduled new entry; no use of later session prices.
        for cid,position in list(positions.items()):
            if position["exit_index"]!=session_index:
                continue
            price=_positive((prices.get(cid) or {}).get(day))
            if price is None:
                return {"status":"missing_price","company_id":cid,"date":day}
            gross=position["shares"]*price
            exit_fee=gross*FEE_PER_SIDE
            fees+=exit_fee
            cash+=gross-exit_fee
            fills.append({"company_id":cid,"action":"sell","date":day,
                          "price":price,"fee":exit_fee})
            del positions[cid]

        for pick in scheduled.get(session_index,[]):
            cid=pick["company_id"]
            if cid in positions:
                skipped_held+=1
                continue
            if len(positions)>=max_positions:
                skipped_for_capacity+=1
                continue
            price=_positive((prices.get(cid) or {}).get(day))
            if price is None:
                return {"status":"missing_price","company_id":cid,"date":day}
            target_notional=initial_cash/max_positions
            notional=min(target_notional,cash/(1+FEE_PER_SIDE))
            if notional<=1e-8:
                skipped_for_capacity+=1
                continue
            entry_fee=notional*FEE_PER_SIDE
            cash-=notional+entry_fee
            fees+=entry_fee
            positions[cid]={"shares":notional/price,
                            "exit_index":session_index+horizon,
                            "entry_index":session_index}
            fills.append({"company_id":cid,"action":"buy","date":day,
                          "price":price,"fee":entry_fee})

        market_value=0.
        for cid,position in positions.items():
            close=_positive((prices.get(cid) or {}).get(day))
            if close is None:
                return {"status":"missing_price","company_id":cid,"date":day}
            market_value+=position["shares"]*close
        equity=cash+market_value
        if equity<=0 or cash < -1e-6:
            raise RuntimeError("Invalid cash/equity accounting in paper simulation")
        invested_share_total+=market_value/equity
        measured_sessions+=1
        maximum_positions=max(maximum_positions,len(positions))

    final_spy=_positive(spy.get(calendar[-1]))
    benchmark_return=final_spy/first_spy-1
    net_return=equity/initial_cash-1
    closed=sum(x["action"]=="sell" for x in fills)
    return {"status":"provisional","start_date":start_date,
            "last_price_date":calendar[-1],"horizon_days":horizon,
            "initial_capital":initial_cash,"ending_equity":equity,
            "net_return":net_return,"spy_buy_hold_return":benchmark_return,
            "net_excess_vs_spy":net_return-benchmark_return,
            "total_fees":fees,
            "entry_fills":sum(x["action"]=="buy" for x in fills),
            "closed_trades":closed,
            "open_positions":len(positions),
            "skipped_due_to_slots":skipped_for_capacity,
            "skipped_already_held":skipped_held,
            "max_open_positions":maximum_positions,
            "average_stock_exposure":invested_share_total/measured_sessions,
            "idle_cash":cash,
            "source_cohorts":len(observed_signal_dates),
            "validated_outperformance":False,
            "limit_notes":[
                "Research only: synthetic next-session CLOSE fills, not broker executions.",
                "Five fixed-dollar capacity slots; no margin or reinvestment of profits.",
                "One-tenth percent per-side stock fee (20 bps round trip); SPY gross.",
                "Exit after exact trading sessions; no stops or mid-session exits.",
                "Positions held at the last observed close remain provisional.",
                "The first daily-shadow date is the shared start with both accounts initially in cash.",
                "Does not establish that daily trading beats weekly after real spread, tax or FX costs.",
            ]}
