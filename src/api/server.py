# src/api/server.py

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from datetime import datetime, timedelta, timezone
from sqlalchemy import func, or_
from sqlalchemy.orm import aliased
from sqlalchemy.orm import joinedload, aliased
from src.db import (
    SessionLocal,
    Fixture,
    Team,
    Ticket,
    TicketSelection,
    League,
    Bankroll,
    MarketOdd,
    engine,
)
from src.core.generator import find_ticket_for_target
from src.core.market_catalog import MARKETS, market_label
import json
import hashlib

app = FastAPI(title="EPC-IA Betting AI")

# ===== CORS =====
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ===== HEALTH =====
@app.get("/health")
def health():
    return {"status": "ok", "time": datetime.now()}


@app.on_event("startup")
def ensure_ticket_generation_tables():
    """Cria somente tabelas novas; não altera nem apaga dados existentes."""

    MarketOdd.__table__.create(bind=engine, checkfirst=True)


# ====================================================================
#  BILHETE DO DIA 
# ====================================================================
@app.get("/bilhete-do-dia")
def bilhete_do_dia(
    mode: int = 1,
    days: int = 7,
    target_odd: float = 1.15,
    target_odd_max: float = 1.20,
):
    return find_ticket_for_target(
        days=days,
        target_odd=target_odd,
        target_odd_max=target_odd_max,
    )


class BetanoOddItem(BaseModel):
    fixture_id: int
    market_code: str
    odd: float = Field(gt=1.0, le=2.0)
    captured_at: datetime | None = None
    source_url: str | None = None


class BetanoOddsRequest(BaseModel):
    odds: list[BetanoOddItem]


@app.post("/odds-betano")
def save_betano_odds(request: BetanoOddsRequest):
    """Salva ou atualiza cotações copiadas da Betano."""

    if not request.odds:
        raise HTTPException(status_code=400, detail="Nenhuma odd foi informada.")

    db = SessionLocal()
    try:
        fixture_ids = {item.fixture_id for item in request.odds}
        fixtures = (
            db.query(Fixture)
            .options(joinedload(Fixture.home_team), joinedload(Fixture.away_team))
            .filter(Fixture.id.in_(fixture_ids))
            .all()
        )
        fixtures_by_id = {fixture.id: fixture for fixture in fixtures}

        saved = 0
        for item in request.odds:
            fixture = fixtures_by_id.get(item.fixture_id)
            if fixture is None:
                raise HTTPException(
                    status_code=400,
                    detail=f"Partida {item.fixture_id} não encontrada.",
                )
            if fixture.status not in {"NS", "TBD"}:
                raise HTTPException(
                    status_code=400,
                    detail=f"A partida {item.fixture_id} não está aberta para pré-jogo.",
                )
            fixture_date = fixture.date
            if fixture_date is not None:
                if fixture_date.tzinfo is None:
                    fixture_date = fixture_date.replace(tzinfo=timezone.utc)
                if fixture_date <= datetime.now(timezone.utc):
                    raise HTTPException(
                        status_code=400,
                        detail=f"A partida {item.fixture_id} já começou.",
                    )
            if item.market_code not in MARKETS:
                raise HTTPException(
                    status_code=400,
                    detail=f"Mercado não suportado: {item.market_code}.",
                )

            captured_at = item.captured_at or datetime.now(timezone.utc)
            label = market_label(
                item.market_code,
                fixture.home_team.name,
                fixture.away_team.name,
            )
            row = (
                db.query(MarketOdd)
                .filter_by(
                    fixture_id=item.fixture_id,
                    bookmaker="BETANO",
                    market_code=item.market_code,
                )
                .first()
            )
            if row is None:
                row = MarketOdd(
                    fixture_id=item.fixture_id,
                    bookmaker="BETANO",
                    market_code=item.market_code,
                )
                db.add(row)

            row.market_label = label
            row.odd = float(item.odd)
            row.captured_at = captured_at
            row.source_url = item.source_url
            row.active = True
            saved += 1

        db.commit()
        return {
            "saved": True,
            "bookmaker": "BETANO",
            "odds_updated": saved,
        }
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail=f"Erro ao salvar odds da Betano: {exc}",
        ) from exc
    finally:
        db.close()



# ====================================================================
#  SALVAR BILHETE — Chamado pelo SPRING QUANDO O USUÁRIO CLICA “SALVAR”
# ====================================================================

@app.post("/salvar-bilhete")
def save_ticket(data: dict):
    db = SessionLocal()

    try:
        t = data.get("ticket")
        if not t:
            raise HTTPException(status_code=400, detail="Ticket ausente.")

        selections = t.get("selections", [])
        final_odd = t.get("final_odd")
        combined_prob = t.get("combined_prob")

        # ---- CALCULA A ASSINATURA AQUI DENTRO ----
        signature_items = sorted(
            [
                {
                    "fixture_id": selection.get("fixture_id"),
                    "market_code": selection.get("market_code")
                    or selection.get("market"),
                }
                for selection in selections
            ],
            key=lambda item: (str(item["fixture_id"]), str(item["market_code"])),
        )
        signature_raw = json.dumps(signature_items, sort_keys=True)
        signature = hashlib.md5(signature_raw.encode()).hexdigest()

        # Verifica duplicata ANTES de salvar
        existing = db.query(Ticket).filter_by(signature=signature).first()
        if existing:
            return {"saved": True, "ticket_id": existing.id, "duplicate": True}

        meta = {
            "explanation": t.get("explanation"),
            "system_recommendation": t.get("system_recommendation"),
            "confidence_formatted": t.get("confidence_formatted"),
        }

        # Cria Ticket
        ticket = Ticket(
            created_by="SYSTEM",
            status="PENDING",
            final_odd=final_odd,
            combined_prob=combined_prob,
            applied_to_bankroll=False,
            bankroll_id=None,
            meta=meta,
            signature=signature
        )
        db.add(ticket)
        db.flush()  # obter ticket.id

        # Criar selections
        for s in selections:
            ts = TicketSelection(
                ticket_id=ticket.id,
                fixture_id=s["fixture_id"],
                market=s["market"],
                market_code=s.get("market_code"),
                odd=s["odd"],
                odd_source=s.get("odd_source"),
                odd_captured_at=(
                    datetime.fromisoformat(s["odd_captured_at"])
                    if s.get("odd_captured_at")
                    else None
                ),
                prob=s["prob"],
                home_name=s["home"],
                away_name=s["away"]
            )
            db.add(ts)

        db.commit()

        return {"saved": True, "ticket_id": ticket.id}

    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        print("Erro ao salvar ticket:", e)
        raise HTTPException(status_code=500, detail="Erro ao salvar ticket.")

    finally:
        db.close()

# ====================================================================
#  HISTÓRICO DE TICKETS 

@app.get("/historico-tickets")
def historico_tickets(
    page: int = 1,
    size: int = 20,
    start: str | None = None,
    end: str | None = None
):
    db = SessionLocal()

    try:
        query = (
            db.query(Ticket)
            .options(joinedload(Ticket.selections))
        )

        if start:
            try:
                dt = datetime.fromisoformat(start)
                query = query.filter(Ticket.saved_at >= dt)
            except:
                pass

        if end:
            try:
                dt = datetime.fromisoformat(end)
                query = query.filter(Ticket.saved_at <= dt)
            except:
                pass

        total = query.count()

        tickets = (
            query.order_by(Ticket.saved_at.desc())
            .offset((page - 1) * size)
            .limit(size)
            .all()
        )

        # ---------------------------------------------------------
        # CARREGAR DATAS DOS FIXTURES EM LOTE
        # ---------------------------------------------------------
        fixture_ids = set()
        for t in tickets:
            for s in getattr(t, "selections", []):
                if s.fixture_id:
                    fixture_ids.add(s.fixture_id)

        fixture_dates = {}
        if fixture_ids:
            rows = (
                db.query(Fixture.id, Fixture.date)
                .filter(Fixture.id.in_(list(fixture_ids)))
                .all()
            )
            fixture_dates = {
                row.id: (row.date.isoformat() if row.date else None)
                for row in rows
            }

        items = []

        for t in tickets:

            saved_at = (
                t.saved_at.isoformat()
                if getattr(t, "saved_at", None)
                else None
            )

            final_odd = float(t.final_odd) if t.final_odd else None

            combined_prob = (
                float(t.combined_prob)
                if t.combined_prob is not None
                else None
            )

            # ------------------------------
            # CONSTRUIR SELEÇÕES COM DATA
            # ------------------------------
            selections = []
            for s in getattr(t, "selections", []):
                selections.append({
                    "id": s.id,
                    "fixture_id": s.fixture_id,
                    "home": s.home_name,
                    "away": s.away_name,
                    "market": s.market,
                    "odd": float(s.odd),
                    "prob": float(s.prob),
                    "date": fixture_dates.get(s.fixture_id)
                })

            items.append({
                "id": t.id,
                "saved_at": saved_at,
                "status": t.status,
                "result": t.result,
                "final_odd": final_odd,
                "combined_prob": combined_prob,
                "selections": selections,
                "meta": t.meta
            })

        return {
            "total": total,
            "page": page,
            "size": size,
            "pages": (total + size - 1) // size,
            "items": items
        }

    finally:
        db.close()



# ====================================================================
#  SIMULAÇÃO DE BANCA (Monte Carlo)
# ====================================================================
class SimRequest(BaseModel):
    bankroll: float = 100.0
    stake: float = 0.02
    mode: int = 1
    target_odd: float = 1.15
    days: int = 30


@app.post("/simular-banca")
def simular_banca(req: SimRequest):
    bank = req.bankroll
    history = []

    for _ in range(req.days):

        response = find_ticket_for_target(target_odd=req.target_odd, days=1)

        if not response.get("found"):
            history.append({"bank": bank, "msg": "Sem ticket no dia"})
            continue

        ticket = response["ticket"]

        p = ticket["combined_prob"]
        o = ticket["final_odd"]
        stake = bank * req.stake

        bank = bank - stake + (stake * p * o)

        history.append({
            "ticket": ticket,
            "bank": bank
        })

    return {"final_bankroll": bank, "history": history}
    

@app.get("/jogos-futuros")
def jogos_futuros():
    db = SessionLocal()

    agora = datetime.now()

    fixtures = (
        db.query(Fixture)
        .options(
            joinedload(Fixture.league),
            joinedload(Fixture.home_team),
            joinedload(Fixture.away_team)
        )
        .filter(Fixture.status == "NS")
        .filter(Fixture.date >= agora)
        .order_by(Fixture.date.asc())
        .all()
    )

    response = []

    for fx in fixtures:
        response.append({
            "id": fx.id,
            "league": fx.league.name if fx.league else None,
            "league_id": fx.league.api_id if fx.league else None,

            "date": fx.date,
            "status": fx.status,

            "home": fx.home_team.name if fx.home_team else None,
            "home_id": fx.home_team.api_id if fx.home_team else None,

            "away": fx.away_team.name if fx.away_team else None,
            "away_id": fx.away_team.api_id if fx.away_team else None,

            # estatísticas opcionais
            "home_avg_scored": fx.home_avg_scored,
            "home_avg_conceded": fx.home_avg_conceded,
            "away_avg_scored": fx.away_avg_scored,
            "away_avg_conceded": fx.away_avg_conceded,
        })

    return {
        "total": len(response),
        "items": response
    }
    
@app.get("/jogos-historicos")
def jogos_historicos(
    page: int = 1,
    size: int = 20,
    team: str = None,
    league: str = None,
    start: str = None,
    end: str = None,
    sort: str = "asc"
):
    db = SessionLocal()

    agora = datetime.now()
    team = team.strip() if team and team.strip() else None
    league = league.strip() if league and league.strip() else None
    start = start.strip() if start and start.strip() else None
    end = end.strip() if end and end.strip() else None

    start_dt = datetime.fromisoformat(start) if start else None
    end_dt = datetime.fromisoformat(end) if end else agora

    # Sem filtros, mantém a tela inicial limitada aos últimos 7 dias.
    # Ao pesquisar por time ou liga, a ausência de data inicial significa
    # "todo o histórico", e não "somente os últimos 7 dias".
    if start_dt is None and team is None and league is None and end is None:
        start_dt = agora - timedelta(days=7)

    # ALIAS PARA NÃO DUPLICAR JOIN
    HomeTeam = aliased(Team)
    AwayTeam = aliased(Team)
    
    # -------------------------------
    # 1️⃣ BASE SEM JOIN
    # -------------------------------
    base = (
        db.query(Fixture.id)
        .filter(Fixture.status.in_(["FT", "AET", "PEN"]))
    )

    if start_dt is not None:
        base = base.filter(Fixture.date >= start_dt)

    if end_dt is not None:
        base = base.filter(Fixture.date <= end_dt)

    # FILTRO POR TIME — SEM DUPLICAR TABELA
    if team:
        t = f"%{team.lower()}%"
        base = base.filter(
            db.query(HomeTeam.id)
            .filter(HomeTeam.id == Fixture.home_team_id)
            .filter(func.lower(HomeTeam.name).like(t))
            .exists()
            |
            db.query(AwayTeam.id)
            .filter(AwayTeam.id == Fixture.away_team_id)
            .filter(func.lower(AwayTeam.name).like(t))
            .exists()
        )

    # FILTRO POR LIGA — SEM DUPLICAR
    if league:
        l = f"%{league.lower()}%"
        base = base.filter(
            db.query(League.id)
            .filter(League.id == Fixture.league_id)
            .filter(func.lower(League.name).like(l))
            .exists()
        )

    # COUNT SEGURO (SEM JOIN)
    total = base.count()
    pages = max(1, (total + size - 1) // size)

    # -------------------------------
    # 2️⃣ QUERY COMPLETA COM JOINLOADS
    # -------------------------------
    query = (
        db.query(Fixture)
        .options(
            joinedload(Fixture.league),
            joinedload(Fixture.home_team),
            joinedload(Fixture.away_team)
        )
        .filter(Fixture.status.in_(["FT", "AET", "PEN"]))
    )

    if start_dt is not None:
        query = query.filter(Fixture.date >= start_dt)

    if end_dt is not None:
        query = query.filter(Fixture.date <= end_dt)

    # MESMOS FILTROS DE CIMA (AGORA PARA LISTAGEM)
    if team:
        t = f"%{team.lower()}%"
        query = query.join(HomeTeam, HomeTeam.id == Fixture.home_team_id)
        query = query.join(AwayTeam, AwayTeam.id == Fixture.away_team_id)
        query = query.filter(
            func.lower(HomeTeam.name).like(t) |
            func.lower(AwayTeam.name).like(t)
        )

    if league:
        l = f"%{league.lower()}%"
        query = query.join(League, League.id == Fixture.league_id)
        query = query.filter(func.lower(League.name).like(l))

    # Ordenação
    query = query.order_by(Fixture.date.asc() if sort == "asc" else Fixture.date.desc())

    # Paginação
    fixtures = (
        query.offset((page - 1) * size)
             .limit(size)
             .all()
    )

    # Converter resposta
    items = []
    for fx in fixtures:
        items.append({
            "id": fx.id,
            "league": fx.league.name if fx.league else None,
            "league_id": fx.league.api_id if fx.league else None,
            "date": fx.date,
            "status": fx.status,
            "home": fx.home_team.name if fx.home_team else None,
            "away": fx.away_team.name if fx.away_team else None,
            "home_goals": fx.home_goals,
            "away_goals": fx.away_goals
        })

    return {
        "page": page,
        "pages": pages,
        "total": total,
        "items": items
    }
