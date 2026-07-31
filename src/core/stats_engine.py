"""Motor estatístico pré-jogo do EPC-IA.

Princípios desta versão:

* somente partidas encerradas e anteriores ao jogo analisado entram no cálculo;
* histórico antigo continua útil, com redução gradual de qualidade por recência;
* quantidade de jogos nunca é confundida com probabilidade de acerto;
* o modelo mistura Poisson, frequência empírica e xG quando ele existe;
* as probabilidades são independentes das odds comerciais.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import func, or_

from src.core.market_catalog import MARKETS
from src.core.match_context import goal_context_probability
from src.core.probability_math import probability_from_matrix, score_matrix
from src.core.strength_classifier import classify_matchup
from src.db import Fixture, League, MatchStatistics, SessionLocal, Standing


FINAL_STATUSES = ("FT", "AET", "PEN")
DEFAULT_MATCH_LIMIT = 12
MIN_HISTORY_GAMES = 5


def _weighted_mean(values: Iterable[float], decay: float = 0.88) -> Optional[float]:
    clean = [float(value) for value in values if value is not None]
    if not clean:
        return None
    weights = [decay ** index for index in range(len(clean))]
    return sum(value * weight for value, weight in zip(clean, weights)) / sum(weights)


def _smoothed_rate(hits: int, total: int, prior: float = 0.90) -> float:
    """Beta smoothing equivalente a quatro observações do prior."""

    if total <= 0:
        return prior
    prior_strength = 4.0
    return (hits + prior * prior_strength) / (total + prior_strength)


def _shrink(raw: float, prior: float, games: int, strength: float = 5.0) -> float:
    weight = games / (games + strength)
    return raw * weight + prior * (1.0 - weight)


def _ensure_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _fixture_values(fixture: Fixture, team_id: int) -> Tuple[int, int, bool]:
    if fixture.home_team_id == team_id:
        return int(fixture.home_goals), int(fixture.away_goals), True
    return int(fixture.away_goals), int(fixture.home_goals), False


def _fixture_side_stat(
    fixture: Fixture,
    team_id: int,
    field: str,
) -> Optional[float]:
    side = "home" if fixture.home_team_id == team_id else "away"
    value = getattr(fixture, f"{side}_{field}", None)
    return float(value) if value is not None else None


def _history_for_team(
    db,
    team_id: int,
    before: datetime,
    matches_limit: int,
) -> List[Fixture]:
    return (
        db.query(Fixture)
        .filter(
            or_(Fixture.home_team_id == team_id, Fixture.away_team_id == team_id),
            Fixture.status.in_(FINAL_STATUSES),
            Fixture.home_goals.isnot(None),
            Fixture.away_goals.isnot(None),
            Fixture.date < before,
        )
        .order_by(Fixture.date.desc())
        .limit(matches_limit)
        .all()
    )


def _xg_profile(
    db,
    team_id: int,
    history: List[Fixture],
) -> Tuple[Optional[float], Optional[float], int]:
    fixture_ids = [fixture.id for fixture in history]
    if not fixture_ids:
        return None, None, 0

    rows = (
        db.query(MatchStatistics)
        .filter(MatchStatistics.fixture_id.in_(fixture_ids))
        .all()
    )
    by_fixture_team = {
        (row.fixture_id, row.team_id): row.expected_goals
        for row in rows
        if row.expected_goals is not None
    }

    xg_for: List[float] = []
    xg_against: List[float] = []
    for fixture in history:
        own = by_fixture_team.get((fixture.id, team_id))
        opponent_id = (
            fixture.away_team_id
            if fixture.home_team_id == team_id
            else fixture.home_team_id
        )
        opponent = by_fixture_team.get((fixture.id, opponent_id))
        if own is not None:
            xg_for.append(float(own))
        if opponent is not None:
            xg_against.append(float(opponent))

    return _weighted_mean(xg_for), _weighted_mean(xg_against), len(xg_for)


def _team_profile(
    db,
    team_id: int,
    before: datetime,
    matches_limit: int,
    desired_home: bool,
    cache: Dict[Tuple[int, str, int], Dict[str, Any]],
) -> Dict[str, Any]:
    cache_key = (team_id, before.date().isoformat(), matches_limit)
    base = cache.get(cache_key)

    if base is None:
        history = _history_for_team(db, team_id, before, matches_limit)
        scored: List[int] = []
        conceded: List[int] = []
        total_goals: List[int] = []
        venue_scored: Dict[bool, List[int]] = {True: [], False: []}
        venue_conceded: Dict[bool, List[int]] = {True: [], False: []}
        shots_total: List[float] = []
        shots_on_target: List[float] = []
        possession: List[float] = []
        pass_accuracy: List[float] = []
        results: List[Dict[str, Any]] = []

        for fixture in history:
            goals_for, goals_against, played_home = _fixture_values(fixture, team_id)
            scored.append(goals_for)
            conceded.append(goals_against)
            total_goals.append(goals_for + goals_against)
            venue_scored[played_home].append(goals_for)
            venue_conceded[played_home].append(goals_against)
            results.append(
                {
                    "fixture_id": fixture.id,
                    "date": fixture.date,
                    "scored": goals_for,
                    "conceded": goals_against,
                    "total": goals_for + goals_against,
                    "played_home": played_home,
                }
            )
            fixture_shots_total = _fixture_side_stat(
                fixture, team_id, "shots_total"
            )
            fixture_shots_on_target = _fixture_side_stat(
                fixture, team_id, "shots_on_target"
            )
            fixture_possession = _fixture_side_stat(
                fixture, team_id, "possession"
            )
            fixture_pass_accuracy = _fixture_side_stat(
                fixture, team_id, "pass_accuracy"
            )
            if fixture_shots_total is not None:
                shots_total.append(fixture_shots_total)
            if fixture_shots_on_target is not None:
                shots_on_target.append(fixture_shots_on_target)
            if fixture_possession is not None:
                possession.append(fixture_possession)
            if fixture_pass_accuracy is not None:
                pass_accuracy.append(fixture_pass_accuracy)

        xg_for, xg_against, xg_games = _xg_profile(db, team_id, history)
        last_match = history[0].date if history else None
        base = {
            "games": len(history),
            "history": results,
            "avg_scored": _weighted_mean(scored) or 0.0,
            "avg_conceded": _weighted_mean(conceded) or 0.0,
            "avg_total": _weighted_mean(total_goals) or 0.0,
            "venue_scored": venue_scored,
            "venue_conceded": venue_conceded,
            "xg_for": xg_for,
            "xg_against": xg_against,
            "xg_games": xg_games,
            "last_match": last_match,
            "recent_for": scored,
            "recent_against": conceded,
            "advanced": {
                "shots_total": _weighted_mean(shots_total),
                "shots_on_target": _weighted_mean(shots_on_target),
                "possession": _weighted_mean(possession),
                "pass_accuracy": _weighted_mean(pass_accuracy),
                "games_with_shots": len(shots_on_target),
                "games_with_possession": len(possession),
            },
        }
        cache[cache_key] = base

    venue_scored_values = base["venue_scored"][desired_home]
    venue_conceded_values = base["venue_conceded"][desired_home]
    venue_games = min(len(venue_scored_values), len(venue_conceded_values))

    avg_scored = base["avg_scored"]
    avg_conceded = base["avg_conceded"]
    if venue_games >= 3:
        avg_scored = 0.65 * avg_scored + 0.35 * (_weighted_mean(venue_scored_values) or avg_scored)
        avg_conceded = 0.65 * avg_conceded + 0.35 * (
            _weighted_mean(venue_conceded_values) or avg_conceded
        )

    return {
        **base,
        "avg_scored_context": avg_scored,
        "avg_conceded_context": avg_conceded,
        "venue_games": venue_games,
    }


def _league_baseline(
    db,
    league_id: Optional[int],
    country: Optional[str],
    before: datetime,
    cache: Dict[Tuple[Optional[int], Optional[str], str], Dict[str, float]],
) -> Dict[str, float]:
    cache_key = (league_id, country, before.date().isoformat())
    if cache_key in cache:
        return cache[cache_key]

    query = db.query(Fixture).filter(
        Fixture.status.in_(FINAL_STATUSES),
        Fixture.home_goals.isnot(None),
        Fixture.away_goals.isnot(None),
        Fixture.date < before,
    )
    if league_id is not None:
        league_rows = (
            query.filter(Fixture.league_id == league_id)
            .order_by(Fixture.date.desc())
            .limit(400)
            .all()
        )
    else:
        league_rows = []

    # Copas ou ligas novas podem ainda não possuir volume próprio. Primeiro
    # usa-se o país como prior; só depois existe fallback para o banco inteiro.
    if len(league_rows) < 20:
        country_rows = []
        if country:
            country_rows = (
                query.join(League, League.id == Fixture.league_id)
                .filter(func.lower(League.country) == country.lower())
                .order_by(Fixture.date.desc())
                .limit(600)
                .all()
            )
        league_rows = country_rows or query.order_by(Fixture.date.desc()).limit(600).all()

    if not league_rows:
        result = {"home": 1.30, "away": 1.10, "total": 2.40, "games": 0}
    else:
        home = sum(float(row.home_goals) for row in league_rows) / len(league_rows)
        away = sum(float(row.away_goals) for row in league_rows) / len(league_rows)
        result = {
            "home": home,
            "away": away,
            "total": home + away,
            "games": len(league_rows),
        }

    cache[cache_key] = result
    return result


def _standing_profile(
    db,
    team_id: int,
    preferred_league_id: Optional[int],
    before: datetime,
) -> Dict[str, Any]:
    query = db.query(Standing).filter(
        Standing.team_id == team_id,
        Standing.played.isnot(None),
        Standing.played >= 3,
        or_(Standing.updated_at.is_(None), Standing.updated_at <= before),
    )
    row = None
    if preferred_league_id is not None:
        row = (
            query.filter(Standing.league_id == preferred_league_id)
            .order_by(Standing.updated_at.desc())
            .first()
        )
    if row is None:
        row = query.order_by(Standing.updated_at.desc()).first()
    if row is None:
        return {}

    played = max(1, int(row.played or 0))
    points = int(row.points or 0)
    goal_difference = (
        int(row.gd)
        if row.gd is not None
        else int(row.gf or 0) - int(row.ga or 0)
    )
    return {
        "played": played,
        "points_per_game": points / played,
        "goal_difference_per_game": goal_difference / played,
        "position": row.position,
        "league_id": row.league_id,
        "season": row.season,
    }


def _head_to_head_profile(
    db,
    home_team_id: int,
    away_team_id: int,
    before: datetime,
    limit: int = 8,
) -> Dict[str, Any]:
    rows = (
        db.query(Fixture)
        .filter(
            or_(
                (
                    (Fixture.home_team_id == home_team_id)
                    & (Fixture.away_team_id == away_team_id)
                ),
                (
                    (Fixture.home_team_id == away_team_id)
                    & (Fixture.away_team_id == home_team_id)
                ),
            ),
            Fixture.status.in_(FINAL_STATUSES),
            Fixture.home_goals.isnot(None),
            Fixture.away_goals.isnot(None),
            Fixture.date < before,
        )
        .order_by(Fixture.date.desc())
        .limit(limit)
        .all()
    )
    if not rows:
        return {
            "matches": 0,
            "home_index": 0.5,
            "over_0_5_rate": None,
        }

    points: List[float] = []
    goal_balances: List[float] = []
    matches_with_goal: List[float] = []
    for row in rows:
        goals_for, goals_against, _ = _fixture_values(row, home_team_id)
        points.append(
            3.0
            if goals_for > goals_against
            else 1.0
            if goals_for == goals_against
            else 0.0
        )
        goal_balances.append(float(goals_for - goals_against))
        matches_with_goal.append(
            1.0 if goals_for + goals_against > 0 else 0.0
        )

    result_index = (_weighted_mean(points) or 0.0) / 3.0
    goal_balance = _weighted_mean(goal_balances) or 0.0
    goal_index = 0.5 + 0.5 * math.tanh(goal_balance / 1.5)
    return {
        "matches": len(rows),
        "home_index": max(
            0.0,
            min(1.0, 0.75 * result_index + 0.25 * goal_index),
        ),
        "over_0_5_rate": _weighted_mean(matches_with_goal),
    }


def _empirical_total_probability(
    home_history: List[Dict[str, Any]],
    away_history: List[Dict[str, Any]],
    predicate: Callable[[int], bool],
    prior: float,
) -> float:
    unique: Dict[int, Dict[str, Any]] = {}
    for item in home_history + away_history:
        unique[item["fixture_id"]] = item
    hits = sum(1 for item in unique.values() if predicate(item["total"]))
    return _smoothed_rate(hits, len(unique), prior)


def _empirical_team_probability(
    history: List[Dict[str, Any]],
    predicate: Callable[[int, int], bool],
    prior: float,
) -> float:
    hits = sum(
        1
        for item in history
        if predicate(item["scored"], item["conceded"])
    )
    return _smoothed_rate(hits, len(history), prior)


def _freshness_score(before: datetime, last_dates: Iterable[Optional[datetime]]) -> float:
    ages = []
    before_aware = _ensure_aware(before)
    for value in last_dates:
        if value is None:
            continue
        ages.append(max(0, (_ensure_aware(value) - before_aware).days * -1))
    if not ages:
        return 0.35
    oldest_recent = max(ages)
    if oldest_recent <= 30:
        return 1.0
    if oldest_recent <= 120:
        return 1.0 - ((oldest_recent - 30) / 90.0) * 0.18
    if oldest_recent <= 365:
        return 0.82 - ((oldest_recent - 120) / 245.0) * 0.22
    return 0.55


def _calibrate_probability(probability: float, quality: float) -> float:
    # Qualidade menor contrai a estimativa em direção a 50%, mas não descarta
    # automaticamente o histórico antigo.
    reliability = 0.72 + 0.28 * quality
    calibrated = 0.5 + (probability - 0.5) * reliability
    return max(0.01, min(0.99, calibrated))


def analyze_fixture(
    fixture: Fixture,
    db,
    matches_limit: int = DEFAULT_MATCH_LIMIT,
    team_cache: Optional[Dict[Tuple[int, str, int], Dict[str, Any]]] = None,
    league_cache: Optional[
        Dict[Tuple[Optional[int], Optional[str], str], Dict[str, float]]
    ] = None,
) -> Dict[str, Any]:
    before = fixture.date or datetime.now(timezone.utc)
    team_cache = team_cache if team_cache is not None else {}
    league_cache = league_cache if league_cache is not None else {}

    home = _team_profile(
        db,
        fixture.home_team_id,
        before,
        matches_limit,
        desired_home=True,
        cache=team_cache,
    )
    away = _team_profile(
        db,
        fixture.away_team_id,
        before,
        matches_limit,
        desired_home=False,
        cache=team_cache,
    )
    country = (
        fixture.league.country
        if getattr(fixture, "league", None) is not None
        else None
    )
    league = _league_baseline(
        db,
        fixture.league_id,
        country,
        before,
        league_cache,
    )
    home["standing"] = _standing_profile(
        db,
        fixture.home_team_id,
        fixture.league_id,
        before,
    )
    away["standing"] = _standing_profile(
        db,
        fixture.away_team_id,
        fixture.league_id,
        before,
    )

    home_attack = _shrink(
        home["avg_scored_context"], league["home"], home["games"]
    )
    away_defense = _shrink(
        away["avg_conceded_context"], league["home"], away["games"]
    )
    away_attack = _shrink(
        away["avg_scored_context"], league["away"], away["games"]
    )
    home_defense = _shrink(
        home["avg_conceded_context"], league["away"], home["games"]
    )

    expected_home = max(0.10, (home_attack + away_defense) / 2.0)
    expected_away = max(0.10, (away_attack + home_defense) / 2.0)

    # xG é complementar. A ausência dele não transforma o jogo em inválido.
    if home["xg_for"] is not None and away["xg_against"] is not None:
        xg_home = (home["xg_for"] + away["xg_against"]) / 2.0
        expected_home = 0.78 * expected_home + 0.22 * xg_home
    if away["xg_for"] is not None and home["xg_against"] is not None:
        xg_away = (away["xg_for"] + home["xg_against"]) / 2.0
        expected_away = 0.78 * expected_away + 0.22 * xg_away

    expected_home = min(4.5, expected_home)
    expected_away = min(4.5, expected_away)
    matrix = score_matrix(expected_home, expected_away)

    volume_score = min(1.0, min(home["games"], away["games"]) / 10.0)
    freshness = _freshness_score(before, [home["last_match"], away["last_match"]])
    xg_coverage = min(1.0, (home["xg_games"] + away["xg_games"]) / 12.0)
    analysis_quality = 0.58 * volume_score + 0.30 * freshness + 0.12 * xg_coverage
    head_to_head = _head_to_head_profile(
        db,
        fixture.home_team_id,
        fixture.away_team_id,
        before,
    )
    goal_context = goal_context_probability(
        home["history"],
        away["history"],
        head_to_head["over_0_5_rate"],
    )

    model_probabilities = {
        "TOTAL_OVER_0_5": probability_from_matrix(
            matrix, lambda h, a: h + a > 0
        ),
        "TOTAL_UNDER_5_5": probability_from_matrix(
            matrix, lambda h, a: h + a <= 5
        ),
        "TOTAL_UNDER_6_5": probability_from_matrix(
            matrix, lambda h, a: h + a <= 6
        ),
        "HOME_TEAM_UNDER_2_5": probability_from_matrix(
            matrix, lambda h, a: h <= 2
        ),
        "AWAY_TEAM_UNDER_2_5": probability_from_matrix(
            matrix, lambda h, a: a <= 2
        ),
        "HOME_HANDICAP_PLUS_3": probability_from_matrix(
            matrix, lambda h, a: h + 3 > a
        ),
        "AWAY_HANDICAP_PLUS_3": probability_from_matrix(
            matrix, lambda h, a: a + 3 > h
        ),
        "HOME_HANDICAP_PLUS_2": probability_from_matrix(
            matrix, lambda h, a: h + 2 > a
        ),
        "AWAY_HANDICAP_PLUS_2": probability_from_matrix(
            matrix, lambda h, a: a + 2 > h
        ),
        "HOME_HANDICAP_PLUS_4": probability_from_matrix(
            matrix, lambda h, a: h + 4 > a
        ),
        "AWAY_HANDICAP_PLUS_4": probability_from_matrix(
            matrix, lambda h, a: a + 4 > h
        ),
        "HOME_OR_DRAW": probability_from_matrix(
            matrix, lambda h, a: h >= a
        ),
        "AWAY_OR_DRAW": probability_from_matrix(
            matrix, lambda h, a: a >= h
        ),
    }

    empirical_probabilities = {
        "TOTAL_OVER_0_5": _empirical_total_probability(
            home["history"], away["history"], lambda total: total > 0, 0.90
        ),
        "TOTAL_UNDER_5_5": _empirical_total_probability(
            home["history"], away["history"], lambda total: total <= 5, 0.94
        ),
        "TOTAL_UNDER_6_5": _empirical_total_probability(
            home["history"], away["history"], lambda total: total <= 6, 0.97
        ),
        "HOME_TEAM_UNDER_2_5": _empirical_team_probability(
            home["history"], lambda scored, conceded: scored <= 2, 0.90
        ),
        "AWAY_TEAM_UNDER_2_5": _empirical_team_probability(
            away["history"], lambda scored, conceded: scored <= 2, 0.90
        ),
        "HOME_HANDICAP_PLUS_3": _empirical_team_probability(
            home["history"], lambda scored, conceded: scored + 3 > conceded, 0.92
        ),
        "AWAY_HANDICAP_PLUS_3": _empirical_team_probability(
            away["history"], lambda scored, conceded: scored + 3 > conceded, 0.92
        ),
        "HOME_HANDICAP_PLUS_2": _empirical_team_probability(
            home["history"], lambda scored, conceded: scored + 2 > conceded, 0.88
        ),
        "AWAY_HANDICAP_PLUS_2": _empirical_team_probability(
            away["history"], lambda scored, conceded: scored + 2 > conceded, 0.88
        ),
        "HOME_HANDICAP_PLUS_4": _empirical_team_probability(
            home["history"], lambda scored, conceded: scored + 4 > conceded, 0.95
        ),
        "AWAY_HANDICAP_PLUS_4": _empirical_team_probability(
            away["history"], lambda scored, conceded: scored + 4 > conceded, 0.95
        ),
        "HOME_OR_DRAW": (
            _empirical_team_probability(
                home["history"],
                lambda scored, conceded: scored >= conceded,
                0.78,
            )
            + _empirical_team_probability(
                away["history"],
                lambda scored, conceded: scored <= conceded,
                0.78,
            )
        )
        / 2.0,
        "AWAY_OR_DRAW": (
            _empirical_team_probability(
                away["history"],
                lambda scored, conceded: scored >= conceded,
                0.78,
            )
            + _empirical_team_probability(
                home["history"],
                lambda scored, conceded: scored <= conceded,
                0.78,
            )
        )
        / 2.0,
    }

    market_probabilities: Dict[str, float] = {}
    for code in MARKETS:
        if code == "TOTAL_OVER_0_5":
            blended = (
                0.60 * model_probabilities[code]
                + 0.25 * empirical_probabilities[code]
                + 0.15 * goal_context["probability"]
            )
        else:
            blended = (
                0.72 * model_probabilities[code]
                + 0.28 * empirical_probabilities[code]
            )
        market_probabilities[code] = round(
            _calibrate_probability(blended, analysis_quality), 4
        )

    p_under_35 = probability_from_matrix(matrix, lambda h, a: h + a <= 3)
    p_under_45 = probability_from_matrix(matrix, lambda h, a: h + a <= 4)
    p_under_25 = probability_from_matrix(matrix, lambda h, a: h + a <= 2)
    matchup = classify_matchup(
        home,
        away,
        league_home_goals=league["home"],
        league_away_goals=league["away"],
        expected_home=expected_home,
        expected_away=expected_away,
        analysis_quality=analysis_quality,
        h2h_home_index=head_to_head["home_index"],
        h2h_matches=head_to_head["matches"],
    )

    return {
        "expected_home": round(expected_home, 3),
        "expected_away": round(expected_away, 3),
        "expected_total": round(expected_home + expected_away, 3),
        "p_under_25": round(p_under_25, 4),
        "p_under_35": round(p_under_35, 4),
        "p_under_45": round(p_under_45, 4),
        "p_over_05": market_probabilities["TOTAL_OVER_0_5"],
        "games_home": home["games"],
        "games_away": away["games"],
        "recent_home": home["recent_for"],
        "recent_away": away["recent_for"],
        "analysis_quality": round(analysis_quality, 3),
        "freshness_score": round(freshness, 3),
        "xg_coverage": round(xg_coverage, 3),
        "market_probabilities": market_probabilities,
        "matchup": matchup,
        "allowed_handicap_markets": matchup["allowed_handicap_markets"],
        "allowed_double_chance_markets": matchup[
            "allowed_double_chance_markets"
        ],
        "goal_context": {
            **goal_context,
            "probability": round(goal_context["probability"], 4),
            "home_over_0_5_rate": round(
                goal_context["home_over_0_5_rate"], 4
            ),
            "away_over_0_5_rate": round(
                goal_context["away_over_0_5_rate"], 4
            ),
            "h2h_over_0_5_rate": (
                round(goal_context["h2h_over_0_5_rate"], 4)
                if goal_context["h2h_over_0_5_rate"] is not None
                else None
            ),
        },
        "eligible_history": (
            home["games"] >= MIN_HISTORY_GAMES
            and away["games"] >= MIN_HISTORY_GAMES
        ),
    }


def analyze_match(
    home_id: int,
    away_id: int,
    matches_limit: int = DEFAULT_MATCH_LIMIT,
    league_id: Optional[int] = None,
    fixture_date: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Compatibilidade com chamadas antigas baseadas apenas nos IDs dos times."""

    db = SessionLocal()
    try:
        before = fixture_date or datetime.now(timezone.utc)
        if league_id is None:
            latest = (
                db.query(Fixture)
                .filter(
                    or_(
                        Fixture.home_team_id == home_id,
                        Fixture.away_team_id == home_id,
                    ),
                    Fixture.status.in_(FINAL_STATUSES),
                )
                .order_by(Fixture.date.desc())
                .first()
            )
            league_id = latest.league_id if latest else None

        fixture = SimpleNamespace(
            home_team_id=home_id,
            away_team_id=away_id,
            league_id=league_id,
            date=before,
        )
        return analyze_fixture(fixture, db, matches_limit=matches_limit)
    finally:
        db.close()
