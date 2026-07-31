"""Funções matemáticas puras, sem dependência de banco de dados."""

from __future__ import annotations

import math
from typing import Callable, List


MAX_POISSON_GOALS = 12


def poisson(lmbda: float, goals: int) -> float:
    if lmbda <= 0 or goals < 0:
        return 0.0
    return (lmbda ** goals) * math.exp(-lmbda) / math.factorial(goals)


def score_matrix(expected_home: float, expected_away: float) -> List[List[float]]:
    matrix: List[List[float]] = []
    total_probability = 0.0
    for home_goals in range(MAX_POISSON_GOALS + 1):
        row: List[float] = []
        for away_goals in range(MAX_POISSON_GOALS + 1):
            probability = poisson(expected_home, home_goals) * poisson(
                expected_away, away_goals
            )
            row.append(probability)
            total_probability += probability
        matrix.append(row)

    if total_probability > 0:
        matrix = [
            [probability / total_probability for probability in row]
            for row in matrix
        ]
    return matrix


def probability_from_matrix(
    matrix: List[List[float]],
    predicate: Callable[[int, int], bool],
) -> float:
    probability = 0.0
    for home_goals, row in enumerate(matrix):
        for away_goals, cell_probability in enumerate(row):
            if predicate(home_goals, away_goals):
                probability += cell_probability
    return max(0.0, min(1.0, probability))
