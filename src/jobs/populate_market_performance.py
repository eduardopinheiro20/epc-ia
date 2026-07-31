# src/jobs/populate_market_performance.py

from collections import defaultdict
from datetime import datetime, timedelta
from src.db import (
    SessionLocal,
    Ticket,
    TicketSelection,
    Fixture,
    MarketPerformance
)
from src.core.market_catalog import settle_market

MIN_SAMPLE = 3


def normalize_market(market: str) -> str:
    if "(" in market:
        return market.split("(")[0].strip()
    return market.strip()


def market_won(
    market: str,
    fixture: Fixture,
    market_code: str = None,
) -> bool:
    hg = fixture.home_goals
    ag = fixture.away_goals

    if hg is None or ag is None:
        return False

    total = hg + ag

    if market_code:
        settled = settle_market(market_code, int(hg), int(ag))
        if settled is not None:
            return settled

    # Compatibilidade apenas para seleções antigas, anteriores ao market_code.
    if market.startswith("Under 3.5"):
        return total <= 3
    if market.startswith("Under 4.5"):
        return total <= 4
    if market.startswith("Under 5.5"):
        return total <= 5
    if market.startswith("Over 0.5"):
        return total >= 1
    if "Handicap +3" in market:
        return (hg - ag) <= 2
    if "Handicap +2.5" in market:
        return (hg - ag) <= 2
    if "Under 2.5" in market:
        return ag <= 2

    return False


def run_cutover():
    db = SessionLocal()

    print("[JOB][MARKET] Iniciando cálculo de MarketPerformance")

    agg = defaultdict(lambda: {
        "total": 0,
        "greens": 0,
        "reds": 0
    })

    selections = (
        db.query(TicketSelection)
        .join(Ticket, Ticket.id == TicketSelection.ticket_id)
        .filter(Ticket.result.in_(["GREEN", "RED"]))
        .all()
    )

    for sel in selections:
        fixture = db.get(Fixture, sel.fixture_id)
        if not fixture:
            continue

        market = normalize_market(sel.market)
        key = (market, fixture.league_id)

        agg[key]["total"] += 1

        if market_won(market, fixture, sel.market_code):
            agg[key]["greens"] += 1
        else:
            agg[key]["reds"] += 1

    updated = 0

    for (market, league_id), data in agg.items():
        total = data["total"]

        if total < MIN_SAMPLE:
            continue

        greens = data["greens"]
        reds = data["reds"]

        hit_rate = greens / total if total > 0 else 0.0

        # confiança adaptativa
        confidence_factor = max(0.75, min(1.10, hit_rate / 0.85))

        mp = (
            db.query(MarketPerformance)
            .filter_by(
                market=market,
                league_id=league_id
            )
            .first()
        )

        if not mp:
            mp = MarketPerformance(
                market=market,
                league_id=league_id
            )
            db.add(mp)

        mp.total_bets = total
        mp.greens = greens
        mp.reds = reds
        mp.hit_rate = round(hit_rate, 4)
        mp.confidence_factor = round(confidence_factor, 3)

        updated += 1

    db.commit()
    db.close()

    print(f"[JOB][MARKET] MarketPerformance atualizado para {updated} mercados")
    print("[JOB][MARKET] Finalizado com sucesso")


if __name__ == "__main__":
    run_cutover()

#python -m src.jobs.populate_market_performance
