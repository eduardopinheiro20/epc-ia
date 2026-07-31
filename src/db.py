from sqlalchemy import (
    Boolean, create_engine, Column, Integer, String, DateTime, ForeignKey,
    Float, Text, UniqueConstraint
)
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship
from sqlalchemy.sql import func
import os
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError("Defina DATABASE_URL no arquivo .env")

engine = create_engine(DATABASE_URL, echo=False, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()

# ============================================================
# LEAGUE
# ============================================================

class League(Base):
    __tablename__ = "leagues"
    id = Column(Integer, primary_key=True)
    api_id = Column(Integer, unique=True, index=True)
    name = Column(String)
    country = Column(String)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(),
                        onupdate=func.now())


# ============================================================
# TEAM
# ============================================================

class Team(Base):
    __tablename__ = "teams"
    id = Column(Integer, primary_key=True)
    api_id = Column(Integer, unique=True, index=True)
    name = Column(String)
    country = Column(String)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(),
                        onupdate=func.now())


# ============================================================
# FIXTURE — AGORA COMPLETO COM ESTATÍSTICAS
# ============================================================

class Fixture(Base):
    __tablename__ = "fixtures"

    id = Column(Integer, primary_key=True)
    api_id = Column(Integer, unique=True, index=True)

    league_id = Column(Integer, ForeignKey("leagues.id"))
    date = Column(DateTime(timezone=True))

    home_team_id = Column(Integer, ForeignKey("teams.id"))
    away_team_id = Column(Integer, ForeignKey("teams.id"))

    status = Column(String)
    home_goals = Column(Integer)
    away_goals = Column(Integer)

    # ------------ ESTATÍSTICAS EXISTENTES ------------
    home_avg_scored = Column(Float)
    home_avg_conceded = Column(Float)
    home_recent_for = Column(JSON)
    home_recent_against = Column(JSON)

    away_avg_scored = Column(Float)
    away_avg_conceded = Column(Float)
    away_recent_for = Column(JSON)
    away_recent_against = Column(JSON)

    # Finalizações
    home_shots_total = Column(Integer, nullable=True)
    away_shots_total = Column(Integer, nullable=True)

    home_shots_on_target = Column(Integer, nullable=True)
    away_shots_on_target = Column(Integer, nullable=True)

    # Escanteios
    home_corners = Column(Integer, nullable=True)
    away_corners = Column(Integer, nullable=True)

    # Cartões
    home_yellow = Column(Integer, nullable=True)
    away_yellow = Column(Integer, nullable=True)

    home_red = Column(Integer, nullable=True)
    away_red = Column(Integer, nullable=True)

    # Posse de bola
    home_possession = Column(Float, nullable=True)
    away_possession = Column(Float, nullable=True)

    # Passes (opcional – pode enriquecer mais tarde)
    home_pass_accuracy = Column(Float, nullable=True)
    away_pass_accuracy = Column(Float, nullable=True)

    # Assistências (caso a API disponibilize)
    home_assists = Column(Integer, nullable=True)
    away_assists = Column(Integer, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(),
                        onupdate=func.now())

    # ------------ RELACIONAMENTOS ------------
    league = relationship("League")
    home_team = relationship("Team", foreign_keys=[home_team_id])
    away_team = relationship("Team", foreign_keys=[away_team_id])


# ============================================================
# STANDING
# ============================================================

class Standing(Base):
    __tablename__ = "standings"
    id = Column(Integer, primary_key=True)
    league_id = Column(Integer, ForeignKey("leagues.id"))
    team_id = Column(Integer, ForeignKey("teams.id"))
    season = Column(String)
    position = Column(Integer)
    points = Column(Integer)
    played = Column(Integer)
    won = Column(Integer)
    draw = Column(Integer)
    lost = Column(Integer)
    gf = Column(Integer)
    ga = Column(Integer)
    gd = Column(Integer)
    updated_at = Column(DateTime(timezone=True), server_default=func.now())


# ============================================================
# AUDIT
# ============================================================

class Audit(Base):
    __tablename__ = "audit"
    id = Column(Integer, primary_key=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    fixture_id = Column(Integer, ForeignKey("fixtures.id"))
    selection = Column(String)
    prob = Column(Float)
    odd = Column(Float)
    mode = Column(Integer)
    reason = Column(Text)

# ============================================================
# MatchStatistics
# ============================================================

class MatchStatistics(Base):
    __tablename__ = "match_statistics"

    id = Column(Integer, primary_key=True)
    fixture_id = Column(Integer, ForeignKey("fixtures.id"), nullable=False)
    team_id = Column(Integer, ForeignKey("teams.id"), nullable=False)

    shots_total = Column(Integer)
    shots_on_goal = Column(Integer)
    shots_off_goal = Column(Integer)
    blocked_shots = Column(Integer)
    shots_inside_box = Column(Integer)
    shots_outside_box = Column(Integer)

    possession = Column(Float)
    corners = Column(Integer)
    fouls = Column(Integer)

    yellow_cards = Column(Integer)
    red_cards = Column(Integer)

    saves = Column(Integer)
    total_passes = Column(Integer)
    accurate_passes = Column(Integer)
    pass_accuracy = Column(Float)

    expected_goals = Column(Float)
    dangerous_attacks = Column(Integer)

    created_at = Column(DateTime(timezone=True), server_default=func.now())

    fixture = relationship("Fixture")
    team = relationship("Team")

# ============================================================
# TeamSeasonStats
# ============================================================

class TeamSeasonStats(Base):
    __tablename__ = "team_season_stats"

    id = Column(Integer, primary_key=True)
    team_id = Column(Integer, ForeignKey("teams.id"), nullable=False)
    league_id = Column(Integer, ForeignKey("leagues.id"), nullable=False)
    season = Column(Integer, nullable=False)

    avg_goals_for = Column(Float)
    avg_goals_against = Column(Float)
    avg_corners = Column(Float)
    avg_cards = Column(Float)

    clean_sheets = Column(Integer)
    failed_to_score = Column(Integer)

    avg_shots = Column(Float)
    avg_shots_on_target = Column(Float)

    over_25_percentage = Column(Float)
    under_25_percentage = Column(Float)
    btts_percentage = Column(Float)

    form = Column(String)  # ex. "WDDWL"

    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    team = relationship("Team")
    league = relationship("League")
 
# ============================================================
# H2HStats
# ============================================================   
    
class H2HStats(Base):
    __tablename__ = "h2h_stats"

    id = Column(Integer, primary_key=True)
    home_team_id = Column(Integer, ForeignKey("teams.id"), nullable=False)
    away_team_id = Column(Integer, ForeignKey("teams.id"), nullable=False)

    matches = Column(Integer)
    home_wins = Column(Integer)
    away_wins = Column(Integer)
    draws = Column(Integer)

    avg_goals = Column(Float)
    avg_cards = Column(Float)
    avg_corners = Column(Float)

    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    home_team = relationship("Team", foreign_keys=[home_team_id])
    away_team = relationship("Team", foreign_keys=[away_team_id])
 
# ============================================================
# StatsLog
# ============================================================   

class StatsLog(Base):
    __tablename__ = "stats_log"

    id = Column(Integer, primary_key=True)
    fixture_id = Column(Integer, nullable=True)
    team_id = Column(Integer, nullable=True)
    endpoint = Column(String)
    status = Column(String)  # SUCCESS / ERROR
    message = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


# ============================================================
# TICKET
# ============================================================

class Ticket(Base):
    __tablename__ = "tickets"
    id = Column(Integer, primary_key=True)
    created_by = Column(String, nullable=True)   # opcional: user/email
    saved_at = Column(DateTime(timezone=True), server_default=func.now())
    status = Column(String, default="PENDING")   # PENDING, FINISHED
    result = Column(String, nullable=True)        # GREEN, RED, UNKNOWN
    final_odd = Column(Float, nullable=False)
    combined_prob = Column(Float, nullable=True)
    applied_to_bankroll = Column(Boolean, default=False)  # se já foi aplicada na banca
    bankroll_id = Column(Integer, ForeignKey("bankrolls.id"), nullable=True)
    meta = Column(JSON, nullable=True)  # extra (motivos, explanation)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    signature = Column(String, unique=True, index=True)  
    bankroll = relationship("Bankroll")

# ============================================================
# TICKET SELECTIONS
# ============================================================    
    
class TicketSelection(Base):
    __tablename__ = "ticket_selections"
    id = Column(Integer, primary_key=True)
    ticket_id = Column(Integer, ForeignKey("tickets.id", ondelete="CASCADE"))
    fixture_id = Column(Integer, ForeignKey("fixtures.id"))
    market = Column(String)
    market_code = Column(String, nullable=True, index=True)
    odd = Column(Float)
    odd_source = Column(String, nullable=True)
    odd_captured_at = Column(DateTime(timezone=True), nullable=True)
    prob = Column(Float)
    home_name = Column(String)
    away_name = Column(String)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    ticket = relationship("Ticket", backref="selections")


# ============================================================
# ODDS OBSERVADAS — COTAÇÕES REAIS INFORMADAS PELO USUÁRIO
# ============================================================

class MarketOdd(Base):
    __tablename__ = "market_odds"

    id = Column(Integer, primary_key=True)
    fixture_id = Column(
        Integer,
        ForeignKey("fixtures.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    bookmaker = Column(String, nullable=False, default="BETANO")
    market_code = Column(String, nullable=False)
    market_label = Column(String, nullable=False)
    odd = Column(Float, nullable=False)
    captured_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    source_url = Column(String, nullable=True)
    active = Column(Boolean, nullable=False, default=True)

    fixture = relationship("Fixture")

    __table_args__ = (
        UniqueConstraint(
            "fixture_id",
            "bookmaker",
            "market_code",
            name="uq_market_odd_fixture_bookmaker_market",
        ),
    )

# ============================================================
# Bankroll
# ============================================================

class Bankroll(Base):
    __tablename__ = "bankrolls"
    id = Column(Integer, primary_key=True)
    name = Column(String, default="Main")
    initial_amount = Column(Float, default=100.0)
    current_amount = Column(Float, default=100.0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


# ============================================================
# MARKET PERFORMANCE (APRENDIZADO POR MERCADO)
# ============================================================

class MarketPerformance(Base):
    __tablename__ = "market_performance"

    id = Column(Integer, primary_key=True)

    market = Column(String, index=True)              # ex: "Under 3.5"
    league_id = Column(Integer, ForeignKey("leagues.id"), nullable=True)

    total_bets = Column(Integer, default=0)
    greens = Column(Integer, default=0)
    reds = Column(Integer, default=0)

    hit_rate = Column(Float)                          # greens / total_bets
    confidence_factor = Column(Float, default=1.0)    # multiplicador da prob

    last_30 = Column(Float, nullable=True)            # performance recente
    last_60 = Column(Float, nullable=True)

    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    league = relationship("League")

    __table_args__ = (
        UniqueConstraint("market", "league_id", name="uq_market_league"),
    )

# ============================================================
# TEAM STRENGTH INDEX (FORÇA REAL DO TIME)
# ============================================================

class TeamStrength(Base):
    __tablename__ = "team_strength"

    id = Column(Integer, primary_key=True)

    team_id = Column(Integer, ForeignKey("teams.id"), nullable=False)
    league_id = Column(Integer, ForeignKey("leagues.id"), nullable=False)
    season = Column(Integer, nullable=False)

    attack_strength = Column(Float)     # poder ofensivo
    defense_strength = Column(Float)    # solidez defensiva
    overall_strength = Column(Float)    # TSI final

    home_strength = Column(Float)        # força em casa
    away_strength = Column(Float)        # força fora

    matches_used = Column(Integer)

    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    team = relationship("Team")
    league = relationship("League")

    __table_args__ = (
        UniqueConstraint("team_id", "league_id", "season", name="uq_team_strength"),
    )

# ============================================================
# AI DECISIONS (MEMÓRIA COGNITIVA)
# ============================================================

class AIDecision(Base):
    __tablename__ = "ai_decisions"

    id = Column(Integer, primary_key=True)

    decision_date = Column(DateTime(timezone=True), server_default=func.now())

    action = Column(String)  
    # BET / SKIP

    reason = Column(Text)  
    # ex: "Confiança insuficiente", "Mercados fracos"

    best_candidate_prob = Column(Float)
    best_candidate_odd = Column(Float)

    markets_analyzed = Column(Integer)
    markets_approved = Column(Integer)

    confidence_threshold = Column(Float)

    created_at = Column(DateTime(timezone=True), server_default=func.now())


# ============================================================
# CREATE TABLES
# ============================================================

def create_tables():
    Base.metadata.create_all(bind=engine)


if __name__ == "__main__":
    print("Criando tabelas...")
    create_tables()
    print("Tabelas criadas com sucesso!")
