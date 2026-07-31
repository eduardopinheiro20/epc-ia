"""Otimizador puro de combinações de mercados."""

from __future__ import annotations

import itertools
import math
from typing import Any, Dict, List, Optional, Sequence


TARGET_ODD_MIN = 1.15
TARGET_ODD_MAX = 1.20
MIN_SELECTIONS = 1
MAX_SELECTIONS = 4
MIN_GEOMETRIC_CONFIDENCE = 0.88
MIN_SELECTION_PROBABILITY = 0.86
MAX_COMBINATIONS = 50_000


def candidate_score(candidate: Dict[str, Any]) -> float:
    probability = float(candidate["prob"])
    quality = float(candidate["analysis_quality"])
    priority = float(candidate["priority"])
    edge = float(candidate.get("model_edge", 0.0))
    normalized_edge = max(-0.05, min(0.08, edge))
    return (
        0.52 * probability
        + 0.20 * quality
        + 0.20 * priority
        + 0.08 * ((normalized_edge + 0.05) / 0.13)
    )


def combination_metrics(combo: Sequence[Dict[str, Any]]) -> Dict[str, float]:
    odd = math.prod(float(candidate["odd"]) for candidate in combo)
    combined_probability = math.prod(float(candidate["prob"]) for candidate in combo)
    geometric_confidence = combined_probability ** (1.0 / len(combo))
    minimum_probability = min(float(candidate["prob"]) for candidate in combo)
    average_quality = sum(
        float(candidate["analysis_quality"]) for candidate in combo
    ) / len(combo)
    average_priority = sum(float(candidate["priority"]) for candidate in combo) / len(
        combo
    )
    return {
        "odd": odd,
        "combined_probability": combined_probability,
        "geometric_confidence": geometric_confidence,
        "minimum_probability": minimum_probability,
        "average_quality": average_quality,
        "average_priority": average_priority,
    }


def select_best_combination(
    candidates: Sequence[Dict[str, Any]],
    target_min: float = TARGET_ODD_MIN,
    target_max: float = TARGET_ODD_MAX,
    min_selections: int = MIN_SELECTIONS,
    max_selections: int = MAX_SELECTIONS,
) -> Optional[List[Dict[str, Any]]]:
    # Mantém variedade de partidas e de grupos de mercado. Guardar apenas os
    # dois maiores scores de cada jogo poderia deixar +3 e +4 ocuparem ambas
    # as vagas, impedindo dupla chance e gols de participar da comparação.
    by_fixture: Dict[Any, List[Dict[str, Any]]] = {}
    for candidate in candidates:
        by_fixture.setdefault(candidate["fixture_id"], []).append(candidate)
    diverse_pool: List[Dict[str, Any]] = []
    for fixture_candidates in by_fixture.values():
        best_by_group: Dict[str, Dict[str, Any]] = {}
        for candidate in fixture_candidates:
            group = str(
                candidate.get("market_group")
                or candidate.get("market_code")
                or "OUTRO"
            )
            current = best_by_group.get(group)
            if current is None or candidate_score(candidate) > candidate_score(
                current
            ):
                best_by_group[group] = candidate
        diverse_pool.extend(
            sorted(
                best_by_group.values(),
                key=candidate_score,
                reverse=True,
            )[:4]
        )
    ordered = sorted(diverse_pool, key=candidate_score, reverse=True)[:40]
    midpoint = (target_min + target_max) / 2.0
    checked = 0

    for size in range(min_selections, max_selections + 1):
        best_for_size: Optional[List[Dict[str, Any]]] = None
        best_score_for_size = float("-inf")
        for combo_tuple in itertools.combinations(ordered, size):
            checked += 1
            if checked > MAX_COMBINATIONS:
                return best_for_size

            fixture_ids = {candidate["fixture_id"] for candidate in combo_tuple}
            if len(fixture_ids) != size:
                continue

            metrics = combination_metrics(combo_tuple)
            if not target_min <= metrics["odd"] <= target_max:
                continue
            if metrics["geometric_confidence"] < MIN_GEOMETRIC_CONFIDENCE:
                continue
            if metrics["minimum_probability"] < MIN_SELECTION_PROBABILITY:
                continue

            odd_distance = abs(metrics["odd"] - midpoint) / (target_max - target_min)
            score = (
                0.42 * metrics["geometric_confidence"]
                + 0.22 * metrics["minimum_probability"]
                + 0.18 * metrics["average_quality"]
                + 0.12 * metrics["average_priority"]
                - 0.02 * odd_distance
            )
            if score > best_score_for_size:
                best_score_for_size = score
                best_for_size = list(combo_tuple)

        # Usa a menor quantidade possível de jogos. Uma simples segura tem
        # preferência sobre uma dupla; uma dupla, sobre uma tripla; e assim
        # por diante até o limite de quatro seleções.
        if best_for_size is not None:
            return best_for_size

    return None


def compute_combined_prob(selections: Sequence[Dict[str, Any]]) -> float:
    return math.prod(float(selection.get("prob", 0.0)) for selection in selections)


def compute_risk_score(selections: Sequence[Dict[str, Any]]) -> float:
    if not selections:
        return 1.0
    combined = compute_combined_prob(selections)
    geometric_confidence = combined ** (1.0 / len(selections))
    return round(max(0.0, min(1.0, 1.0 - geometric_confidence)), 4)
