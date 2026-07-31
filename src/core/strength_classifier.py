"""Classificação pré-jogo de força, favorito e azarão.

Este módulo não escolhe mercados e não usa odds. Ele transforma somente dados
anteriores à partida em uma leitura do confronto. A separação evita o erro de
atribuir um handicap positivo ao favorito apenas porque a probabilidade bruta
do mercado parece alta.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Set


MIN_STRENGTH_RELIABILITY = 0.52
HOME_ADVANTAGE_POINTS = 2.5

HOME_HANDICAPS = {
    2: "HOME_HANDICAP_PLUS_2",
    3: "HOME_HANDICAP_PLUS_3",
    4: "HOME_HANDICAP_PLUS_4",
}
AWAY_HANDICAPS = {
    2: "AWAY_HANDICAP_PLUS_2",
    3: "AWAY_HANDICAP_PLUS_3",
    4: "AWAY_HANDICAP_PLUS_4",
}
HOME_DOUBLE_CHANCE = "HOME_OR_DRAW"
AWAY_DOUBLE_CHANCE = "AWAY_OR_DRAW"


def _clamp(value: float, minimum: float = 0.0, maximum: float = 1.0) -> float:
    return max(minimum, min(maximum, float(value)))


def _weighted_mean(values: Iterable[float], decay: float = 0.88) -> float:
    clean = [float(value) for value in values if value is not None]
    if not clean:
        return 0.0
    weights = [decay ** index for index in range(len(clean))]
    return sum(value * weight for value, weight in zip(clean, weights)) / sum(weights)


def _result_points(item: Dict[str, Any]) -> int:
    scored = int(item.get("scored", 0))
    conceded = int(item.get("conceded", 0))
    if scored > conceded:
        return 3
    if scored == conceded:
        return 1
    return 0


def _centered_index(value: float, scale: float) -> float:
    """Converte uma diferença aberta em índice estável entre zero e um."""

    return _clamp(0.5 + 0.5 * math.tanh(float(value) / scale))


def _optional_float(value: Any) -> float | None:
    """Converte uma métrica opcional sem transformar ausência em zero."""

    if value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def team_strength_score(
    profile: Dict[str, Any],
    *,
    scoring_prior: float,
    conceding_prior: float,
    desired_home: bool,
) -> Dict[str, Any]:
    """Calcula força em escala 0–100 com pesos redistribuídos por cobertura.

    Componentes ausentes não recebem zero: o peso deles é redistribuído entre
    os dados realmente disponíveis. Assim, novas estatísticas enriquecem a
    análise sem prejudicar artificialmente times cujo histórico antigo é mais
    simples.
    """

    history: List[Dict[str, Any]] = list(profile.get("history") or [])
    components: List[Dict[str, Any]] = []

    def add(name: str, value: float, weight: float, available: bool = True) -> None:
        if available:
            components.append(
                {
                    "name": name,
                    "value": _clamp(value),
                    "weight": float(weight),
                }
            )

    def add_optional_centered(
        name: str,
        raw_value: Any,
        *,
        baseline: float,
        scale: float,
        weight: float,
    ) -> None:
        parsed = _optional_float(raw_value)
        if parsed is not None:
            add(
                name,
                _centered_index(parsed - baseline, scale),
                weight,
            )

    def add_optional_difference(
        name: str,
        first: Any,
        second: Any,
        *,
        scale: float,
        weight: float,
    ) -> None:
        parsed_first = _optional_float(first)
        parsed_second = _optional_float(second)
        if parsed_first is not None and parsed_second is not None:
            add(
                name,
                _centered_index(parsed_first - parsed_second, scale),
                weight,
            )

    points = [_result_points(item) for item in history]
    goal_balances = [
        int(item.get("scored", 0)) - int(item.get("conceded", 0))
        for item in history
    ]
    add("recent_results", _weighted_mean(points) / 3.0, 0.30, bool(history))
    add(
        "goal_balance",
        _centered_index(_weighted_mean(goal_balances), 1.30),
        0.21,
        bool(history),
    )

    avg_scored = float(profile.get("avg_scored_context") or 0.0)
    avg_conceded = float(profile.get("avg_conceded_context") or 0.0)
    add(
        "attack",
        _centered_index(avg_scored - scoring_prior, 1.10),
        0.13,
        bool(history),
    )
    add(
        "defense",
        _centered_index(conceding_prior - avg_conceded, 1.10),
        0.13,
        bool(history),
    )

    venue_history = [
        item
        for item in history
        if bool(item.get("played_home")) is bool(desired_home)
    ]
    venue_points = [_result_points(item) for item in venue_history]
    add(
        "venue_form",
        _weighted_mean(venue_points) / 3.0,
        0.08,
        len(venue_history) >= 3,
    )

    xg_for = profile.get("xg_for")
    xg_against = profile.get("xg_against")
    add_optional_difference(
        "xg_balance",
        xg_for,
        xg_against,
        scale=1.10,
        weight=0.06,
    )

    advanced = profile.get("advanced") or {}
    shots_on_target = advanced.get("shots_on_target")
    possession = advanced.get("possession")
    pass_accuracy = advanced.get("pass_accuracy")
    add_optional_centered(
        "shots_on_target",
        shots_on_target,
        baseline=4.5,
        scale=3.0,
        weight=0.035,
    )
    add_optional_centered(
        "possession",
        possession,
        baseline=50.0,
        scale=18.0,
        weight=0.02,
    )
    add_optional_centered(
        "pass_accuracy",
        pass_accuracy,
        baseline=78.0,
        scale=15.0,
        weight=0.015,
    )

    standing = profile.get("standing") or {}
    standing_games = int(standing.get("played") or 0)
    if standing_games >= 3:
        points_per_game = float(standing.get("points_per_game") or 0.0)
        goal_difference_per_game = float(
            standing.get("goal_difference_per_game") or 0.0
        )
        standing_index = (
            0.68 * _clamp(points_per_game / 3.0)
            + 0.32 * _centered_index(goal_difference_per_game, 1.20)
        )
        add("standing", standing_index, 0.10)

    total_weight = sum(component["weight"] for component in components)
    if total_weight <= 0:
        return {"score": 50.0, "components": {}, "coverage": 0.0}

    normalized_components = {
        component["name"]: round(component["value"], 4)
        for component in components
    }
    score = (
        sum(
            component["value"] * component["weight"]
            for component in components
        )
        / total_weight
    )
    theoretical_weight = 1.085
    return {
        "score": round(score * 100.0, 2),
        "components": normalized_components,
        "coverage": round(_clamp(total_weight / theoretical_weight), 3),
    }


def allowed_positive_handicaps(
    favorite_side: str,
    dominance: str,
) -> Set[str]:
    """Retorna apenas linhas positivas comercialmente coerentes."""

    if dominance == "UNCERTAIN":
        return set()

    if dominance == "BALANCED":
        return {
            HOME_HANDICAPS[2],
            HOME_HANDICAPS[3],
            AWAY_HANDICAPS[2],
            AWAY_HANDICAPS[3],
        }

    underdog_markets = (
        AWAY_HANDICAPS if favorite_side == "HOME" else HOME_HANDICAPS
    )
    if dominance == "SLIGHT":
        lines = (2, 3)
    else:
        # Em confrontos claramente desequilibrados a linha +3 pode existir,
        # porém pode pagar alto. A +4 é avaliada para reproduzir a linha mais
        # protegida que costuma aparecer para o azarão.
        lines = (3, 4)
    return {underdog_markets[line] for line in lines}


def allowed_double_chance_markets(
    favorite_side: str,
    dominance: str,
) -> Set[str]:
    """Dupla chance acompanha o favorito; em equilíbrio avalia ambos os lados."""

    if dominance == "UNCERTAIN":
        return set()
    if dominance == "BALANCED":
        return {HOME_DOUBLE_CHANCE, AWAY_DOUBLE_CHANCE}
    if favorite_side == "HOME":
        return {HOME_DOUBLE_CHANCE}
    if favorite_side == "AWAY":
        return {AWAY_DOUBLE_CHANCE}
    return set()


def classify_matchup(
    home_profile: Dict[str, Any],
    away_profile: Dict[str, Any],
    *,
    league_home_goals: float,
    league_away_goals: float,
    expected_home: float,
    expected_away: float,
    analysis_quality: float,
    h2h_home_index: float = 0.5,
    h2h_matches: int = 0,
) -> Dict[str, Any]:
    """Compara as equipes e classifica o equilíbrio do confronto."""

    home_strength = team_strength_score(
        home_profile,
        scoring_prior=league_home_goals,
        conceding_prior=league_away_goals,
        desired_home=True,
    )
    away_strength = team_strength_score(
        away_profile,
        scoring_prior=league_away_goals,
        conceding_prior=league_home_goals,
        desired_home=False,
    )

    minimum_games = min(
        int(home_profile.get("games") or 0),
        int(away_profile.get("games") or 0),
    )
    volume_reliability = _clamp(minimum_games / 10.0)
    coverage = min(home_strength["coverage"], away_strength["coverage"])
    reliability = (
        0.62 * _clamp(analysis_quality)
        + 0.23 * volume_reliability
        + 0.15 * coverage
    )

    expected_goal_adjustment = 7.0 * math.tanh(
        (float(expected_home) - float(expected_away)) / 1.40
    )
    h2h_reliability = min(1.0, max(0, int(h2h_matches)) / 5.0)
    h2h_adjustment = (
        (2.0 * _clamp(h2h_home_index) - 1.0)
        * 4.5
        * h2h_reliability
    )

    effective_home = (
        home_strength["score"]
        + HOME_ADVANTAGE_POINTS
        + expected_goal_adjustment / 2.0
        + h2h_adjustment / 2.0
    )
    effective_away = (
        away_strength["score"]
        - expected_goal_adjustment / 2.0
        - h2h_adjustment / 2.0
    )
    signed_gap = effective_home - effective_away
    absolute_gap = abs(signed_gap)

    if reliability < MIN_STRENGTH_RELIABILITY:
        favorite_side = "UNKNOWN"
        dominance = "UNCERTAIN"
    elif absolute_gap < 5.0:
        favorite_side = "BALANCED"
        dominance = "BALANCED"
    else:
        favorite_side = "HOME" if signed_gap > 0 else "AWAY"
        if absolute_gap < 12.0:
            dominance = "SLIGHT"
        elif absolute_gap < 22.0:
            dominance = "CLEAR"
        else:
            dominance = "STRONG"

    allowed = allowed_positive_handicaps(favorite_side, dominance)
    allowed_double_chance = allowed_double_chance_markets(
        favorite_side,
        dominance,
    )
    return {
        "home_score": round(home_strength["score"], 2),
        "away_score": round(away_strength["score"], 2),
        "effective_home_score": round(effective_home, 2),
        "effective_away_score": round(effective_away, 2),
        "favorite_side": favorite_side,
        "dominance": dominance,
        "strength_gap": round(absolute_gap, 2),
        "reliability": round(_clamp(reliability), 3),
        "h2h_matches": int(h2h_matches),
        "h2h_home_index": round(_clamp(h2h_home_index), 3),
        "allowed_handicap_markets": sorted(allowed),
        "allowed_double_chance_markets": sorted(allowed_double_chance),
        "home_components": home_strength["components"],
        "away_components": away_strength["components"],
    }
