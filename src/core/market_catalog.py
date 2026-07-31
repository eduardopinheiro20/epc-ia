"""Catálogo único dos mercados usados pelo EPC-IA.

Os códigos são estáveis e independem do texto exibido. Isso evita que o
processamento de um bilhete dependa de comparar nomes de times ou frases.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, Optional


@dataclass(frozen=True)
class MarketDefinition:
    code: str
    group: str
    priority: float
    minimum_probability: float


MARKETS: Dict[str, MarketDefinition] = {
    "HOME_HANDICAP_PLUS_3": MarketDefinition(
        "HOME_HANDICAP_PLUS_3", "Handicap - Resultado Final", 1.00, 0.88
    ),
    "AWAY_HANDICAP_PLUS_3": MarketDefinition(
        "AWAY_HANDICAP_PLUS_3", "Handicap - Resultado Final", 1.00, 0.88
    ),
    "HOME_HANDICAP_PLUS_4": MarketDefinition(
        "HOME_HANDICAP_PLUS_4", "Handicap - Resultado Final", 0.88, 0.86
    ),
    "AWAY_HANDICAP_PLUS_4": MarketDefinition(
        "AWAY_HANDICAP_PLUS_4", "Handicap - Resultado Final", 0.88, 0.86
    ),
    "HOME_OR_DRAW": MarketDefinition(
        "HOME_OR_DRAW", "Dupla Chance", 0.97, 0.86
    ),
    "AWAY_OR_DRAW": MarketDefinition(
        "AWAY_OR_DRAW", "Dupla Chance", 0.97, 0.86
    ),
    "TOTAL_OVER_0_5": MarketDefinition(
        "TOTAL_OVER_0_5", "Total de Gols", 0.94, 0.88
    ),
    "HOME_TEAM_UNDER_2_5": MarketDefinition(
        "HOME_TEAM_UNDER_2_5", "Total de Gols da Equipe", 0.86, 0.88
    ),
    "AWAY_TEAM_UNDER_2_5": MarketDefinition(
        "AWAY_TEAM_UNDER_2_5", "Total de Gols da Equipe", 0.86, 0.88
    ),
    "TOTAL_UNDER_5_5": MarketDefinition(
        "TOTAL_UNDER_5_5", "Total de Gols", 0.82, 0.91
    ),
    "HOME_HANDICAP_PLUS_2": MarketDefinition(
        "HOME_HANDICAP_PLUS_2", "Handicap - Resultado Final", 0.72, 0.90
    ),
    "AWAY_HANDICAP_PLUS_2": MarketDefinition(
        "AWAY_HANDICAP_PLUS_2", "Handicap - Resultado Final", 0.72, 0.90
    ),
    "TOTAL_UNDER_6_5": MarketDefinition(
        "TOTAL_UNDER_6_5", "Total de Gols", 0.62, 0.94
    ),
}


def supported_market_codes() -> Iterable[str]:
    return MARKETS.keys()


def market_label(code: str, home_name: str, away_name: str) -> str:
    labels = {
        "HOME_HANDICAP_PLUS_3": f"{home_name} +3",
        "AWAY_HANDICAP_PLUS_3": f"{away_name} +3",
        "HOME_HANDICAP_PLUS_2": f"{home_name} +2",
        "AWAY_HANDICAP_PLUS_2": f"{away_name} +2",
        "HOME_HANDICAP_PLUS_4": f"{home_name} +4",
        "AWAY_HANDICAP_PLUS_4": f"{away_name} +4",
        "HOME_OR_DRAW": f"{home_name} ou empate (1X)",
        "AWAY_OR_DRAW": f"{away_name} ou empate (X2)",
        "TOTAL_OVER_0_5": "Mais de 0.5 gols",
        "TOTAL_UNDER_5_5": "Menos de 5.5 gols",
        "TOTAL_UNDER_6_5": "Menos de 6.5 gols",
        "HOME_TEAM_UNDER_2_5": f"{home_name} - Menos de 2.5 gols",
        "AWAY_TEAM_UNDER_2_5": f"{away_name} - Menos de 2.5 gols",
    }
    return labels.get(code, code)


def settle_market(
    code: str,
    home_goals: int,
    away_goals: int,
) -> Optional[bool]:
    """Liquida um mercado suportado.

    O handicap é europeu de três vias. Portanto, o time escolhido precisa
    terminar *à frente* após a aplicação do handicap. Igualdade é o resultado
    "empate" do mercado e não vence a seleção do time.
    """

    total = home_goals + away_goals

    if code == "TOTAL_OVER_0_5":
        return total > 0
    if code == "TOTAL_UNDER_5_5":
        return total <= 5
    if code == "TOTAL_UNDER_6_5":
        return total <= 6
    if code == "HOME_TEAM_UNDER_2_5":
        return home_goals <= 2
    if code == "AWAY_TEAM_UNDER_2_5":
        return away_goals <= 2
    if code == "HOME_HANDICAP_PLUS_3":
        return home_goals + 3 > away_goals
    if code == "AWAY_HANDICAP_PLUS_3":
        return away_goals + 3 > home_goals
    if code == "HOME_HANDICAP_PLUS_2":
        return home_goals + 2 > away_goals
    if code == "AWAY_HANDICAP_PLUS_2":
        return away_goals + 2 > home_goals
    if code == "HOME_HANDICAP_PLUS_4":
        return home_goals + 4 > away_goals
    if code == "AWAY_HANDICAP_PLUS_4":
        return away_goals + 4 > home_goals
    if code == "HOME_OR_DRAW":
        return home_goals >= away_goals
    if code == "AWAY_OR_DRAW":
        return away_goals >= home_goals

    return None
