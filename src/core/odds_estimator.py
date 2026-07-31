"""Conversão pura de probabilidade em odd comercial estimada."""

from __future__ import annotations


# Percentual aproximado da odd justa que volta ao apostador. Mercados muito
# protegidos recebem uma margem um pouco maior. Esses fatores não representam
# uma casa específica e podem ser calibrados futuramente com cotações coletadas.
MARKET_PAYOUT_FACTORS = {
    "HOME_HANDICAP_PLUS_3": 0.965,
    "AWAY_HANDICAP_PLUS_3": 0.965,
    "HOME_HANDICAP_PLUS_2": 0.955,
    "AWAY_HANDICAP_PLUS_2": 0.955,
    "HOME_HANDICAP_PLUS_4": 0.965,
    "AWAY_HANDICAP_PLUS_4": 0.965,
    "HOME_OR_DRAW": 0.955,
    "AWAY_OR_DRAW": 0.955,
    "TOTAL_OVER_0_5": 0.955,
    "HOME_TEAM_UNDER_2_5": 0.950,
    "AWAY_TEAM_UNDER_2_5": 0.950,
    "TOTAL_UNDER_5_5": 0.945,
    "TOTAL_UNDER_6_5": 0.940,
}

# Pisos evitam que probabilidades muito altas produzam 1.00. As diferenças
# pequenas refletem como mercados extremamente protegidos costumam aparecer.
MARKET_ODD_FLOORS = {
    "HOME_HANDICAP_PLUS_3": 1.03,
    "AWAY_HANDICAP_PLUS_3": 1.03,
    "HOME_HANDICAP_PLUS_2": 1.04,
    "AWAY_HANDICAP_PLUS_2": 1.04,
    "HOME_HANDICAP_PLUS_4": 1.02,
    "AWAY_HANDICAP_PLUS_4": 1.02,
    "HOME_OR_DRAW": 1.03,
    "AWAY_OR_DRAW": 1.03,
    "TOTAL_OVER_0_5": 1.03,
    "HOME_TEAM_UNDER_2_5": 1.03,
    "AWAY_TEAM_UNDER_2_5": 1.03,
    "TOTAL_UNDER_5_5": 1.02,
    "TOTAL_UNDER_6_5": 1.01,
}

DEFAULT_PAYOUT_FACTOR = 0.95
DEFAULT_ODD_FLOOR = 1.02
MAX_ESTIMATED_SELECTION_ODD = 5.00


def estimated_odd_from_probability(probability: float, market_code: str) -> float:
    """Converte probabilidade do modelo em uma odd comercial estimada.

    ``1 / probabilidade`` é a odd justa, sem margem. Multiplicar pelo fator de
    pagamento adiciona uma margem conservadora semelhante à da casa. A
    cotação é arredondada para dois centésimos, como normalmente é exibida.
    """

    probability = max(0.01, min(0.999, float(probability)))
    fair_odd = 1.0 / probability
    payout_factor = MARKET_PAYOUT_FACTORS.get(
        market_code, DEFAULT_PAYOUT_FACTOR
    )
    floor = MARKET_ODD_FLOORS.get(market_code, DEFAULT_ODD_FLOOR)
    estimated = fair_odd * payout_factor
    # A cotação não pode ser cortada em 1.20. Esse teto antigo fazia um
    # mercado justo de aproximadamente 1.47 parecer artificialmente seguro.
    # O otimizador já rejeita combinações cuja odd final fica fora do alvo.
    return round(max(floor, min(MAX_ESTIMATED_SELECTION_ODD, estimated)), 2)
