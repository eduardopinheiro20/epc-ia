"""Implementação legada do coletor web, preservada apenas como referência.

A rotina executável foi desativada. A entrada oficial de dados agora é a
importação XLSX feita pelo Spring Boot.
"""

if __name__ == "__main__":
    print(
        "Coletor V2 desativado. Gere a planilha diária no ChatGPT e importe-a "
        "pela tela http://localhost:4200/importar."
    )
    raise SystemExit(0)

import argparse
import hashlib
import json
import logging
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from sqlalchemy import func
from sqlalchemy.orm import joinedload

from src.db import (
    Fixture,
    League,
    MatchStatistics,
    SessionLocal,
    StatsLog,
    Team,
    create_tables,
)
from src.utils.web_football_models import (
    FixtureStatus,
    WebFixture,
    WebTeam,
    WebTeamMatchStats,
)
from src.utils.web_football_provider import (
    JsonFootballProvider,
    OpenAIWebFootballProvider,
    RetrievedBatch,
)


load_dotenv()

LOGGER = logging.getLogger("epc.web_collector")
logging.basicConfig(
    level=os.getenv("WEB_COLLECTOR_LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)

DEFAULT_TIMEZONE = os.getenv("WEB_COLLECTOR_TIMEZONE", "America/Sao_Paulo")
DEFAULT_MIN_CONFIDENCE = float(os.getenv("WEB_MIN_CONFIDENCE", "0.72"))
DEFAULT_MAX_ENRICHMENTS = int(os.getenv("WEB_MAX_ENRICHMENTS", "12"))
COMPLETED_STATUSES = {"FT", "AET", "PEN"}
FUTURE_STATUSES = {"NS", "TBD", "PST"}


@dataclass(frozen=True)
class Competition:
    legacy_api_id: int
    name: str
    country: str
    aliases: Tuple[str, ...] = ()

    @property
    def prompt_name(self) -> str:
        return f"{self.name} | {self.country}"


# Mantém a seleção de ligas do coletor antigo e seus IDs da API-Football.
COMPETITIONS: Tuple[Competition, ...] = (
    Competition(39, "Premier League", "England"),
    Competition(40, "Championship", "England", ("EFL Championship",)),
    Competition(41, "League One", "England", ("EFL League One",)),
    Competition(140, "La Liga", "Spain", ("Primera División",)),
    Competition(135, "Serie A", "Italy", ("Italian Serie A",)),
    Competition(136, "Serie B", "Italy", ("Italian Serie B",)),
    Competition(78, "Bundesliga", "Germany"),
    Competition(79, "2. Bundesliga", "Germany", ("Bundesliga 2",)),
    Competition(61, "Ligue 1", "France"),
    Competition(94, "Primeira Liga", "Portugal", ("Liga Portugal",)),
    Competition(144, "Jupiler Pro League", "Belgium", ("Belgian Pro League",)),
    Competition(128, "Liga Profesional Argentina", "Argentina", ("Liga Argentina",)),
    Competition(71, "Brasileirão Série A", "Brazil", ("Brasileirao Serie A", "Série A")),
    Competition(72, "Brasileirão Série B", "Brazil", ("Brasileirao Serie B", "Série B")),
    Competition(75, "Brasileirão Série C", "Brazil", ("Brasileirao Serie C", "Série C")),
    Competition(475, "Campeonato Paulista A1", "Brazil", ("Paulistão",)),
    Competition(307, "Saudi Pro League", "Saudi Arabia"),
    Competition(13, "Copa Libertadores", "South America", ("CONMEBOL Libertadores",)),
    Competition(11, "Copa Sudamericana", "South America", ("Copa Sul-Americana",)),
    Competition(2, "UEFA Champions League", "Europe", ("Champions League",)),
    Competition(3, "UEFA Europa League", "Europe", ("Europa League",)),
    Competition(848, "UEFA Conference League", "Europe", ("Conference League",)),
    Competition(143, "Copa del Rey", "Spain", ("Copa do Rei",)),
    Competition(73, "Copa do Brasil", "Brazil"),
    Competition(137, "Coppa Italia", "Italy"),
)


def normalize_text(value: Optional[str]) -> str:
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", value)
    without_accents = "".join(
        char for char in decomposed if not unicodedata.combining(char)
    )
    return re.sub(r"[^a-z0-9]+", " ", without_accents.lower()).strip()


def normalize_country(value: Optional[str]) -> str:
    normalized = normalize_text(value)
    aliases = {
        "brasil": "brazil",
        "inglaterra": "england",
        "espanha": "spain",
        "italia": "italy",
        "alemanha": "germany",
        "franca": "france",
        "belgica": "belgium",
        "arabia saudita": "saudi arabia",
        "america do sul": "south america",
        "europa": "europe",
    }
    return aliases.get(normalized, normalized)


def resolve_competition(
    name: str,
    country: Optional[str],
) -> Optional[Competition]:
    normalized_name = normalize_text(name)
    normalized_country = normalize_country(country)

    exact: List[Competition] = []
    partial: List[Competition] = []

    for competition in COMPETITIONS:
        names = (competition.name,) + competition.aliases
        normalized_aliases = {normalize_text(item) for item in names}
        country_matches = (
            not normalized_country
            or normalize_country(competition.country) == normalized_country
        )
        if not country_matches:
            continue
        if normalized_name in normalized_aliases:
            exact.append(competition)
        elif any(
            len(alias) >= 8
            and (alias in normalized_name or normalized_name in alias)
            for alias in normalized_aliases
        ):
            partial.append(competition)

    if len(exact) == 1:
        return exact[0]
    if len(partial) == 1:
        return partial[0]
    return None


def stable_negative_id(namespace: str, *parts: object) -> int:
    logical_key = "|".join(
        [namespace] + [normalize_text(str(part)) for part in parts]
    )
    digest = hashlib.sha256(logical_key.encode("utf-8")).digest()
    value = int.from_bytes(digest[:8], "big") % 2_000_000_000
    return -(value + 1)


def parse_kickoff(value: str, timezone_name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"kickoff_at inválido: {value}") from exc

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(timezone_name))
    return parsed


def valid_source_urls(urls: Iterable[str]) -> List[str]:
    result: List[str] = []
    seen = set()
    for raw in urls:
        if not isinstance(raw, str):
            continue
        value = raw.strip()
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            continue
        normalized = value.rstrip("/")
        if normalized not in seen:
            seen.add(normalized)
            result.append(value)
    return result


def validate_fixture(
    fixture: WebFixture,
    consulted_urls: Sequence[str],
    min_confidence: float,
) -> Tuple[Competition, datetime, List[str]]:
    competition = resolve_competition(
        fixture.competition_name,
        fixture.competition_country,
    )
    if competition is None:
        raise ValueError(
            f"competição não permitida ou ambígua: {fixture.competition_name}"
        )

    if normalize_text(fixture.home_team.name) == normalize_text(
        fixture.away_team.name
    ):
        raise ValueError("mandante e visitante são o mesmo time")

    kickoff = parse_kickoff(fixture.kickoff_at, DEFAULT_TIMEZONE)
    status = (
        fixture.status.value
        if isinstance(fixture.status, FixtureStatus)
        else str(fixture.status)
    )

    if fixture.confidence < min_confidence:
        raise ValueError(
            f"confiança {fixture.confidence:.2f} abaixo de {min_confidence:.2f}"
        )

    if status in COMPLETED_STATUSES and (
        fixture.home_goals is None or fixture.away_goals is None
    ):
        raise ValueError("partida encerrada sem placar completo")

    if status in FUTURE_STATUSES and (
        fixture.home_stats is not None or fixture.away_stats is not None
    ):
        raise ValueError("partida futura não pode possuir estatísticas finais")

    declared = valid_source_urls(fixture.source_urls)
    consulted = valid_source_urls(consulted_urls)

    # No modo OpenAI, confirma que os domínios declarados também aparecem nas
    # fontes retornadas pela ferramenta. No modo JSON, ambas as listas são iguais.
    if consulted:
        consulted_domains = {urlparse(url).netloc.lower() for url in consulted}
        matching = [
            url
            for url in declared
            if urlparse(url).netloc.lower() in consulted_domains
        ]
        if matching:
            declared = matching

    required_sources = 2 if status in COMPLETED_STATUSES else 1
    if len({urlparse(url).netloc.lower() for url in declared}) < required_sources:
        raise ValueError(
            f"fontes insuficientes: requer {required_sources} domínio(s) independente(s)"
        )

    return competition, kickoff, declared


def model_values(model) -> Dict[str, object]:
    if hasattr(model, "model_dump"):
        return model.model_dump()
    return model.dict()


def upsert_league(db, competition: Competition) -> League:
    league = (
        db.query(League)
        .filter(League.api_id == competition.legacy_api_id)
        .first()
    )
    if league is None:
        league = (
            db.query(League)
            .filter(func.lower(League.name) == competition.name.lower())
            .first()
        )
    if league is None:
        league = League(api_id=competition.legacy_api_id)
        db.add(league)

    league.name = competition.name
    league.country = competition.country
    db.flush()
    return league


def upsert_team(db, web_team: WebTeam) -> Team:
    normalized_name = normalize_text(web_team.name)
    teams = (
        db.query(Team)
        .filter(func.lower(Team.name) == web_team.name.lower())
        .all()
    )
    team = next(
        (
            item
            for item in teams
            if not web_team.country
            or not item.country
            or normalize_country(item.country) == normalize_country(web_team.country)
        ),
        None,
    )

    if team is None:
        # Resolve diferenças simples de acento, pontuação ou espaços.
        for item in db.query(Team).all():
            if normalize_text(item.name) != normalized_name:
                continue
            if (
                web_team.country
                and item.country
                and normalize_country(item.country)
                != normalize_country(web_team.country)
            ):
                continue
            team = item
            break

    if team is None:
        candidate = stable_negative_id(
            "team",
            web_team.name,
            web_team.country or "",
        )
        while db.query(Team).filter(Team.api_id == candidate).first() is not None:
            candidate -= 1
            if candidate < -2_147_000_000:
                candidate = -1
        team = Team(api_id=candidate)
        db.add(team)

    team.name = web_team.name.strip()
    if web_team.country:
        team.country = web_team.country.strip()
    db.flush()
    return team


def find_or_create_fixture(
    db,
    competition: Competition,
    league: League,
    home_team: Team,
    away_team: Team,
    kickoff: datetime,
) -> Fixture:
    tolerance = timedelta(minutes=5)
    fixture = (
        db.query(Fixture)
        .filter(
            Fixture.league_id == league.id,
            Fixture.home_team_id == home_team.id,
            Fixture.away_team_id == away_team.id,
            Fixture.date >= kickoff - tolerance,
            Fixture.date <= kickoff + tolerance,
        )
        .first()
    )
    if fixture is not None:
        return fixture

    candidate = stable_negative_id(
        "fixture",
        competition.legacy_api_id,
        home_team.name,
        away_team.name,
        kickoff.astimezone(timezone.utc).isoformat(),
    )
    fixture = db.query(Fixture).filter(Fixture.api_id == candidate).first()
    while fixture is not None and (
        fixture.home_team_id != home_team.id
        or fixture.away_team_id != away_team.id
    ):
        candidate -= 1
        fixture = db.query(Fixture).filter(Fixture.api_id == candidate).first()

    if fixture is None:
        fixture = Fixture(api_id=candidate)
        db.add(fixture)
    return fixture


FIXTURE_STATS_MAP = {
    "shots_total": "shots_total",
    "shots_on_goal": "shots_on_target",
    "possession": "possession",
    "corners": "corners",
    "yellow_cards": "yellow",
    "red_cards": "red",
    "pass_accuracy": "pass_accuracy",
    "assists": "assists",
}

MATCH_STATS_FIELDS = (
    "shots_total",
    "shots_on_goal",
    "shots_off_goal",
    "blocked_shots",
    "shots_inside_box",
    "shots_outside_box",
    "possession",
    "corners",
    "fouls",
    "yellow_cards",
    "red_cards",
    "saves",
    "total_passes",
    "accurate_passes",
    "pass_accuracy",
    "expected_goals",
    "dangerous_attacks",
)


def apply_team_stats_to_fixture(
    fixture: Fixture,
    side: str,
    stats: Optional[WebTeamMatchStats],
) -> None:
    if stats is None:
        return
    values = model_values(stats)
    for source_name, fixture_suffix in FIXTURE_STATS_MAP.items():
        value = values.get(source_name)
        if value is not None:
            setattr(fixture, f"{side}_{fixture_suffix}", value)


def upsert_match_statistics(
    db,
    fixture_id: int,
    team_id: int,
    stats: Optional[WebTeamMatchStats],
) -> None:
    if stats is None:
        return
    values = model_values(stats)
    if not any(values.get(field) is not None for field in MATCH_STATS_FIELDS):
        return

    record = (
        db.query(MatchStatistics)
        .filter(
            MatchStatistics.fixture_id == fixture_id,
            MatchStatistics.team_id == team_id,
        )
        .first()
    )
    if record is None:
        record = MatchStatistics(fixture_id=fixture_id, team_id=team_id)
        db.add(record)

    for field in MATCH_STATS_FIELDS:
        value = values.get(field)
        if value is not None:
            setattr(record, field, value)


def save_fixture(
    web_fixture: WebFixture,
    consulted_urls: Sequence[str],
    min_confidence: float = DEFAULT_MIN_CONFIDENCE,
) -> Tuple[int, bool]:
    competition, kickoff, sources = validate_fixture(
        web_fixture,
        consulted_urls,
        min_confidence,
    )
    status = (
        web_fixture.status.value
        if isinstance(web_fixture.status, FixtureStatus)
        else str(web_fixture.status)
    )

    db = SessionLocal()
    try:
        league = upsert_league(db, competition)
        home_team = upsert_team(db, web_fixture.home_team)
        away_team = upsert_team(db, web_fixture.away_team)
        fixture = find_or_create_fixture(
            db,
            competition,
            league,
            home_team,
            away_team,
            kickoff,
        )
        created = fixture.id is None

        fixture.league_id = league.id
        fixture.date = kickoff
        fixture.home_team_id = home_team.id
        fixture.away_team_id = away_team.id
        fixture.status = status

        if web_fixture.home_goals is not None:
            fixture.home_goals = web_fixture.home_goals
        if web_fixture.away_goals is not None:
            fixture.away_goals = web_fixture.away_goals

        apply_team_stats_to_fixture(fixture, "home", web_fixture.home_stats)
        apply_team_stats_to_fixture(fixture, "away", web_fixture.away_stats)
        db.flush()

        upsert_match_statistics(
            db,
            fixture.id,
            home_team.id,
            web_fixture.home_stats,
        )
        upsert_match_statistics(
            db,
            fixture.id,
            away_team.id,
            web_fixture.away_stats,
        )

        audit_message = json.dumps(
            {
                "provider": "web",
                "confidence": web_fixture.confidence,
                "sources": sources,
            },
            ensure_ascii=False,
        )
        db.add(
            StatsLog(
                fixture_id=fixture.id,
                endpoint="web_collector",
                status="SUCCESS",
                message=audit_message,
            )
        )
        db.commit()
        return fixture.id, created
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def reprocessar_estatisticas(limit: int = 10) -> int:
    """Recalcula médias recentes usando apenas resultados salvos no banco."""
    db = SessionLocal()
    updated_teams = 0
    try:
        teams = db.query(Team).all()
        for team in teams:
            fixtures = (
                db.query(Fixture)
                .filter(
                    (Fixture.home_team_id == team.id)
                    | (Fixture.away_team_id == team.id),
                    Fixture.status.in_(COMPLETED_STATUSES),
                    Fixture.home_goals.isnot(None),
                    Fixture.away_goals.isnot(None),
                )
                .order_by(Fixture.date.desc())
                .limit(limit)
                .all()
            )
            if not fixtures:
                continue

            goals_for: List[int] = []
            goals_against: List[int] = []
            for fixture in fixtures:
                if fixture.home_team_id == team.id:
                    goals_for.append(fixture.home_goals)
                    goals_against.append(fixture.away_goals)
                else:
                    goals_for.append(fixture.away_goals)
                    goals_against.append(fixture.home_goals)

            avg_scored = round(sum(goals_for) / len(goals_for), 3)
            avg_conceded = round(sum(goals_against) / len(goals_against), 3)
            recent_for = goals_for[:5]
            recent_against = goals_against[:5]

            related = (
                db.query(Fixture)
                .filter(
                    (Fixture.home_team_id == team.id)
                    | (Fixture.away_team_id == team.id)
                )
                .all()
            )
            for fixture in related:
                if fixture.home_team_id == team.id:
                    fixture.home_avg_scored = avg_scored
                    fixture.home_avg_conceded = avg_conceded
                    fixture.home_recent_for = recent_for
                    fixture.home_recent_against = recent_against
                if fixture.away_team_id == team.id:
                    fixture.away_avg_scored = avg_scored
                    fixture.away_avg_conceded = avg_conceded
                    fixture.away_recent_for = recent_for
                    fixture.away_recent_against = recent_against
            updated_teams += 1

        db.commit()
        LOGGER.info("Médias recentes recalculadas para %s times.", updated_teams)
        return updated_teams
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def date_bounds(target_date: date, timezone_name: str) -> Tuple[datetime, datetime]:
    tz = ZoneInfo(timezone_name)
    start = datetime.combine(target_date, time.min, tzinfo=tz)
    end = start + timedelta(days=1)
    return start, end


def load_enrichment_candidates(
    target_date: date,
    timezone_name: str,
) -> List[WebFixture]:
    start, end = date_bounds(target_date, timezone_name)
    db = SessionLocal()
    try:
        fixtures = (
            db.query(Fixture)
            .options(
                joinedload(Fixture.league),
                joinedload(Fixture.home_team),
                joinedload(Fixture.away_team),
            )
            .filter(
                Fixture.date >= start,
                Fixture.date < end,
                Fixture.status.in_(COMPLETED_STATUSES),
                (
                    Fixture.home_shots_total.is_(None)
                    | Fixture.away_shots_total.is_(None)
                    | Fixture.home_corners.is_(None)
                    | Fixture.away_corners.is_(None)
                ),
            )
            .order_by(Fixture.date.asc())
            .all()
        )
        result: List[WebFixture] = []
        for fixture in fixtures:
            result.append(
                WebFixture(
                    competition_name=fixture.league.name,
                    competition_country=fixture.league.country,
                    season=fixture.date.year,
                    kickoff_at=fixture.date.isoformat(),
                    status=fixture.status,
                    home_team=WebTeam(
                        name=fixture.home_team.name,
                        country=fixture.home_team.country,
                    ),
                    away_team=WebTeam(
                        name=fixture.away_team.name,
                        country=fixture.away_team.country,
                    ),
                    home_goals=fixture.home_goals,
                    away_goals=fixture.away_goals,
                    home_stats=None,
                    away_stats=None,
                    source_urls=[],
                    confidence=1.0,
                )
            )
        return result
    finally:
        db.close()


def choose_enriched_fixture(
    original: WebFixture,
    batch: RetrievedBatch,
) -> Optional[WebFixture]:
    original_home = normalize_text(original.home_team.name)
    original_away = normalize_text(original.away_team.name)
    for item in batch.data.fixtures:
        if (
            normalize_text(item.home_team.name) == original_home
            and normalize_text(item.away_team.name) == original_away
        ):
            return item
    return batch.data.fixtures[0] if len(batch.data.fixtures) == 1 else None


def collect(
    days_back: int = 1,
    days_forward: int = 2,
    provider=None,
    target_dates: Optional[Sequence[date]] = None,
    timezone_name: str = DEFAULT_TIMEZONE,
    min_confidence: float = DEFAULT_MIN_CONFIDENCE,
    enrich: bool = True,
    max_enrichments: int = DEFAULT_MAX_ENRICHMENTS,
    dry_run: bool = False,
) -> Dict[str, int]:
    if provider is None:
        provider = build_provider("auto", None)

    if target_dates is None:
        today = datetime.now(ZoneInfo(timezone_name)).date()
        target_dates = [
            today + timedelta(days=delta)
            for delta in range(-days_back, days_forward + 1)
        ]

    summary = {
        "discovered": 0,
        "saved": 0,
        "created": 0,
        "rejected": 0,
        "enriched": 0,
    }
    prompt_competitions = [item.prompt_name for item in COMPETITIONS]

    for target_date in target_dates:
        LOGGER.info("Pesquisando partidas de %s...", target_date.isoformat())
        batch = provider.discover_date(
            target_date,
            timezone_name,
            prompt_competitions,
        )
        for warning in batch.data.warnings:
            LOGGER.warning("Busca %s: %s", target_date, warning)

        summary["discovered"] += len(batch.data.fixtures)
        for fixture in batch.data.fixtures:
            if dry_run:
                try:
                    validate_fixture(
                        fixture,
                        batch.consulted_urls,
                        min_confidence,
                    )
                    LOGGER.info(
                        "[DRY-RUN VÁLIDO] %s x %s | %s | %s",
                        fixture.home_team.name,
                        fixture.away_team.name,
                        fixture.competition_name,
                        fixture.kickoff_at,
                    )
                except Exception as exc:
                    summary["rejected"] += 1
                    LOGGER.warning(
                        "[DRY-RUN REJEITADO] %s x %s: %s",
                        fixture.home_team.name,
                        fixture.away_team.name,
                        exc,
                    )
                continue
            try:
                fixture_id, created = save_fixture(
                    fixture,
                    batch.consulted_urls,
                    min_confidence,
                )
                summary["saved"] += 1
                summary["created"] += int(created)
                LOGGER.info(
                    "Fixture %s salvo: %s x %s.",
                    fixture_id,
                    fixture.home_team.name,
                    fixture.away_team.name,
                )
            except Exception as exc:
                summary["rejected"] += 1
                LOGGER.warning(
                    "Partida rejeitada (%s x %s): %s",
                    fixture.home_team.name,
                    fixture.away_team.name,
                    exc,
                )

        if dry_run or not enrich or max_enrichments <= summary["enriched"]:
            continue

        candidates = load_enrichment_candidates(target_date, timezone_name)
        remaining = max_enrichments - summary["enriched"]
        for original in candidates[:remaining]:
            try:
                enriched_batch = provider.enrich_fixture(
                    original,
                    timezone_name,
                )
                enriched = choose_enriched_fixture(original, enriched_batch)
                if enriched is None:
                    raise ValueError("a busca não devolveu a partida solicitada")
                save_fixture(
                    enriched,
                    enriched_batch.consulted_urls,
                    min_confidence,
                )
                summary["enriched"] += 1
                LOGGER.info(
                    "Estatísticas confirmadas: %s x %s.",
                    enriched.home_team.name,
                    enriched.away_team.name,
                )
            except Exception as exc:
                summary["rejected"] += 1
                LOGGER.warning(
                    "Estatísticas rejeitadas (%s x %s): %s",
                    original.home_team.name,
                    original.away_team.name,
                    exc,
                )

    if not dry_run:
        reprocessar_estatisticas(limit=10)
    LOGGER.info("Resumo da coleta: %s", summary)
    return summary


def build_provider(provider_name: str, input_json: Optional[str]):
    resolved = provider_name
    if resolved == "auto":
        resolved = "json" if input_json else "openai"
    if resolved == "json":
        if not input_json:
            raise RuntimeError("--input-json é obrigatório com --provider json")
        return JsonFootballProvider(input_json)
    if resolved == "openai":
        return OpenAIWebFootballProvider()
    raise RuntimeError(f"Provedor desconhecido: {provider_name}")


def parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "Use a data no formato AAAA-MM-DD."
        ) from exc


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pesquisa partidas na web e atualiza o banco do EPC-IA."
    )
    parser.add_argument(
        "--provider",
        choices=("auto", "openai", "json"),
        default="auto",
    )
    parser.add_argument("--input-json")
    parser.add_argument(
        "--date",
        action="append",
        type=parse_date,
        dest="dates",
        help="Data exata; pode ser repetida. Sem ela, usa a janela padrão.",
    )
    parser.add_argument("--days-back", type=int, default=1)
    parser.add_argument("--days-forward", type=int, default=2)
    parser.add_argument("--timezone", default=DEFAULT_TIMEZONE)
    parser.add_argument(
        "--min-confidence",
        type=float,
        default=DEFAULT_MIN_CONFIDENCE,
    )
    parser.add_argument(
        "--max-enrichments",
        type=int,
        default=DEFAULT_MAX_ENRICHMENTS,
    )
    parser.add_argument("--no-enrich", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if not 0 <= args.min_confidence <= 1:
        parser.error("--min-confidence deve estar entre 0 e 1")
    if args.days_back < 0 or args.days_forward < 0:
        parser.error("A janela de dias não pode ser negativa")
    if args.max_enrichments < 0:
        parser.error("--max-enrichments não pode ser negativo")

    create_tables()
    provider = build_provider(args.provider, args.input_json)
    collect(
        days_back=args.days_back,
        days_forward=args.days_forward,
        provider=provider,
        target_dates=args.dates,
        timezone_name=args.timezone,
        min_confidence=args.min_confidence,
        enrich=not args.no_enrich,
        max_enrichments=args.max_enrichments,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
