"""Sinais históricos puros usados para mercados de gols."""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def _smoothed_rate(hits: int, total: int, prior: float = 0.90) -> float:
    if total <= 0:
        return prior
    prior_strength = 4.0
    return (hits + prior * prior_strength) / (total + prior_strength)


def matches_since_goalless_draw(history: List[Dict[str, Any]]) -> int:
    count = 0
    for item in history:
        if int(item.get("scored", 0)) == 0 and int(item.get("conceded", 0)) == 0:
            break
        count += 1
    return count


def _over_0_5_rate(history: List[Dict[str, Any]]) -> float:
    hits = sum(
        1
        for item in history
        if int(item.get("scored", 0)) + int(item.get("conceded", 0)) > 0
    )
    return _smoothed_rate(hits, len(history), 0.90)


def goal_context_probability(
    home_history: List[Dict[str, Any]],
    away_history: List[Dict[str, Any]],
    h2h_over_05_rate: Optional[float],
) -> Dict[str, Any]:
    """Combina frequência de gols, sequência sem 0x0 e confronto direto."""

    home_rate = _over_0_5_rate(home_history)
    away_rate = _over_0_5_rate(away_history)
    home_streak = matches_since_goalless_draw(home_history)
    away_streak = matches_since_goalless_draw(away_history)
    minimum_streak = min(home_streak, away_streak)
    streak_signal = min(0.99, 0.90 + 0.009 * min(10, minimum_streak))

    if h2h_over_05_rate is None:
        historical_context = 0.50 * home_rate + 0.50 * away_rate
    else:
        historical_context = (
            0.40 * home_rate
            + 0.40 * away_rate
            + 0.20 * float(h2h_over_05_rate)
        )
    probability = 0.75 * historical_context + 0.25 * streak_signal
    return {
        "probability": max(0.01, min(0.99, probability)),
        "home_without_0_0": home_streak,
        "away_without_0_0": away_streak,
        "home_over_0_5_rate": home_rate,
        "away_over_0_5_rate": away_rate,
        "h2h_over_0_5_rate": h2h_over_05_rate,
    }
