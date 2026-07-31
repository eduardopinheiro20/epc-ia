"""Geração automática de bilhetes com odds comerciais estimadas.

O motor estatístico calcula a probabilidade de cada mercado usando o histórico
disponível. A partir dessa probabilidade, este módulo estima uma cotação
conservadora parecida com a praticada por casas como Betano e Bet365.

As odds são estimativas pré-jogo, não cotações ao vivo. O usuário não precisa
digitar odds: o sistema entrega o bilhete pronto ou informa que nenhuma
combinação segura atingiu a faixa desejada.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Sequence

from sqlalchemy.orm import joinedload

from src.core.market_catalog import MARKETS, market_label
from src.core.odds_estimator import estimated_odd_from_probability
from src.core.stats_engine import MIN_HISTORY_GAMES, analyze_fixture
from src.core.ticket_optimizer import (
    MAX_SELECTIONS,
    TARGET_ODD_MAX,
    TARGET_ODD_MIN,
    candidate_score,
    compute_combined_prob,
    compute_risk_score,
    select_best_combination,
)
from src.db import Fixture, SessionLocal


logger = logging.getLogger("generator")

MIN_ANALYSIS_QUALITY = 0.55
SUPPORTED_FIXTURE_STATUSES = ("NS", "TBD")
ODD_SOURCE = "IA - estimada"


def _build_market_candidates(
    fixtures: Sequence[Fixture],
    db,
) -> tuple[List[Dict[str, Any]], Dict[str, int]]:
    candidates: List[Dict[str, Any]] = []
    counters = {
        "fixtures_analyzed": 0,
        "fixtures_without_history": 0,
        "markets_statistically_approved": 0,
        "handicaps_rejected_by_strength": 0,
        "double_chance_rejected_by_strength": 0,
        "markets_with_estimated_odd": 0,
        "fixtures_failed_analysis": 0,
    }
    team_cache: Dict = {}
    league_cache: Dict = {}

    for fixture in fixtures:
        try:
            analysis = analyze_fixture(
                fixture,
                db,
                team_cache=team_cache,
                league_cache=league_cache,
            )
        except Exception:
            counters["fixtures_failed_analysis"] += 1
            logger.exception(
                "[FIND] falha ao analisar fixture %s",
                getattr(fixture, "id", "?"),
            )
            continue

        counters["fixtures_analyzed"] += 1
        if not analysis["eligible_history"]:
            counters["fixtures_without_history"] += 1
            logger.info(
                "[FIND] fixture=%s histórico insuficiente home=%s away=%s",
                fixture.id,
                analysis["games_home"],
                analysis["games_away"],
            )
            continue
        if analysis["analysis_quality"] < MIN_ANALYSIS_QUALITY:
            logger.info(
                "[FIND] fixture=%s qualidade insuficiente %.3f",
                fixture.id,
                analysis["analysis_quality"],
            )
            continue

        home_name = fixture.home_team.name
        away_name = fixture.away_team.name
        matchup = analysis["matchup"]
        allowed_handicaps = set(analysis["allowed_handicap_markets"])
        allowed_double_chance = set(
            analysis["allowed_double_chance_markets"]
        )
        for code, definition in MARKETS.items():
            if "HANDICAP_PLUS" in code and code not in allowed_handicaps:
                counters["handicaps_rejected_by_strength"] += 1
                continue
            if (
                code in {"HOME_OR_DRAW", "AWAY_OR_DRAW"}
                and code not in allowed_double_chance
            ):
                counters["double_chance_rejected_by_strength"] += 1
                continue

            probability = analysis["market_probabilities"].get(code)
            if probability is None:
                continue
            if probability < definition.minimum_probability:
                continue

            counters["markets_statistically_approved"] += 1
            estimated_odd = estimated_odd_from_probability(probability, code)
            candidates.append(
                {
                    "fixture": fixture,
                    "fixture_id": fixture.id,
                    "market_code": code,
                    "market": market_label(code, home_name, away_name),
                    "market_group": definition.group,
                    "prob": float(probability),
                    "odd": estimated_odd,
                    "odd_source": ODD_SOURCE,
                    "priority": definition.priority,
                    "analysis_quality": analysis["analysis_quality"],
                    "games_home": analysis["games_home"],
                    "games_away": analysis["games_away"],
                    "expected_total": analysis["expected_total"],
                    "expected_home": analysis["expected_home"],
                    "expected_away": analysis["expected_away"],
                    "favorite_side": matchup["favorite_side"],
                    "dominance": matchup["dominance"],
                    "strength_gap": matchup["strength_gap"],
                    "strength_reliability": matchup["reliability"],
                    "home_strength": matchup["home_score"],
                    "away_strength": matchup["away_score"],
                    "goal_context": analysis["goal_context"],
                }
            )
            counters["markets_with_estimated_odd"] += 1

    candidates.sort(key=candidate_score, reverse=True)
    return candidates, counters


def _ticket_response(
    selections: Sequence[Dict[str, Any]],
    target_min: float,
    target_max: float,
    calculated_at: datetime,
) -> Dict[str, Any]:
    final_odd = math.prod(float(selection["odd"]) for selection in selections)
    combined_probability = compute_combined_prob(selections)
    geometric_confidence = combined_probability ** (1.0 / len(selections))
    risk_score = compute_risk_score(selections)

    selections_out = []
    explanations = []
    for selection in selections:
        fixture = selection["fixture"]
        favorite_side = selection["favorite_side"]
        dominance_labels = {
            "SLIGHT": "leve",
            "CLEAR": "claro",
            "STRONG": "forte",
        }
        dominance_label = dominance_labels.get(
            selection["dominance"],
            selection["dominance"].lower(),
        )
        if favorite_side == "HOME":
            matchup_text = (
                f"{fixture.home_team.name} classificado como favorito "
                f"{dominance_label}"
            )
        elif favorite_side == "AWAY":
            matchup_text = (
                f"{fixture.away_team.name} classificado como favorito "
                f"{dominance_label}"
            )
        elif favorite_side == "BALANCED":
            matchup_text = "confronto classificado como equilibrado"
        else:
            matchup_text = "favoritismo não confirmado por dados suficientes"

        goal_detail = ""
        if selection["market_code"] == "TOTAL_OVER_0_5":
            goal_context = selection["goal_context"]
            goal_detail = (
                f" O mandante está há "
                f"{goal_context['home_without_0_0']} jogos sem 0x0 e o "
                f"visitante há {goal_context['away_without_0_0']}."
            )
            if goal_context["h2h_over_0_5_rate"] is not None:
                goal_detail += (
                    " Nos confrontos diretos analisados, "
                    f"{goal_context['h2h_over_0_5_rate'] * 100:.0f}% "
                    "tiveram pelo menos um gol."
                )

        explanation = (
            f"{selection['market']}: probabilidade estimada "
            f"{selection['prob'] * 100:.1f}%, qualidade da análise "
            f"{selection['analysis_quality'] * 100:.0f}% e histórico de "
            f"{selection['games_home']} jogos do mandante e "
            f"{selection['games_away']} do visitante; {matchup_text}, "
            f"com forças {selection['home_strength']:.1f} x "
            f"{selection['away_strength']:.1f}.{goal_detail}"
        )
        explanations.append(explanation)
        selections_out.append(
            {
                "fixture_id": fixture.id,
                "home": fixture.home_team.name,
                "away": fixture.away_team.name,
                "date": fixture.date.isoformat() if fixture.date else None,
                "market_code": selection["market_code"],
                "market": selection["market"],
                "market_group": selection["market_group"],
                "prob": round(float(selection["prob"]), 4),
                "odd": round(float(selection["odd"]), 2),
                "odd_source": ODD_SOURCE,
                "odd_captured_at": calculated_at.isoformat(),
                "analysis_quality": round(
                    float(selection["analysis_quality"]), 3
                ),
                "favorite_side": selection["favorite_side"],
                "dominance": selection["dominance"],
                "strength_gap": round(
                    float(selection["strength_gap"]), 2
                ),
                "strength_reliability": round(
                    float(selection["strength_reliability"]), 3
                ),
                "home_strength": round(
                    float(selection["home_strength"]), 2
                ),
                "away_strength": round(
                    float(selection["away_strength"]), 2
                ),
                "explain": explanation,
            }
        )

    recommendation = (
        "Boa aderência aos critérios estatísticos"
        if geometric_confidence >= 0.92
        else "Aderência moderada — revisar a cotação real antes de apostar"
    )
    return {
        "target_odd": target_min,
        "target_odd_max": target_max,
        "final_odd": round(final_odd, 3),
        "selections": selections_out,
        "combined_prob": round(combined_probability, 6),
        "confidence_formatted": f"{combined_probability * 100:.1f}%",
        "geometric_confidence": round(geometric_confidence, 4),
        "risk_score": risk_score,
        "system_recommendation": recommendation,
        "explanation": explanations,
        "mode": 1,
        "odd_source": ODD_SOURCE,
    }


def find_ticket_for_target(
    days: int = 7,
    target_odd: float = TARGET_ODD_MIN,
    target_odd_max: float = TARGET_ODD_MAX,
    max_selections: int = MAX_SELECTIONS,
) -> Dict[str, Any]:
    """Analisa os jogos e devolve um bilhete pronto com odds estimadas."""

    now = datetime.now(timezone.utc)
    end = now + timedelta(days=max(0, days) + 1)
    max_selections = max(1, min(MAX_SELECTIONS, int(max_selections)))
    db = SessionLocal()
    try:
        fixtures = (
            db.query(Fixture)
            .options(
                joinedload(Fixture.home_team),
                joinedload(Fixture.away_team),
                joinedload(Fixture.league),
            )
            .filter(
                Fixture.status.in_(SUPPORTED_FIXTURE_STATUSES),
                Fixture.date >= now,
                Fixture.date < end,
            )
            .order_by(Fixture.date.asc())
            .all()
        )

        logger.info(
            "[FIND] janela %s .. %s -> %s fixtures",
            now.date(),
            end.date(),
            len(fixtures),
        )
        if not fixtures:
            return {
                "found": False,
                "reason": "NO_UPCOMING_FIXTURES",
                "message": "Não há jogos futuros cadastrados na janela analisada.",
                "odds_required": [],
                "diagnostics": {"fixtures_found": 0},
            }

        candidates, counters = _build_market_candidates(fixtures, db)
        diagnostics = {
            "fixtures_found": len(fixtures),
            **counters,
            "target_odd_min": target_odd,
            "target_odd_max": target_odd_max,
            "minimum_history_games": MIN_HISTORY_GAMES,
            "maximum_selections": max_selections,
            "odd_source": ODD_SOURCE,
        }

        if not candidates:
            if counters["fixtures_failed_analysis"] == len(fixtures):
                return {
                    "found": False,
                    "reason": "ANALYSIS_ERROR",
                    "message": (
                        "A análise falhou para todos os jogos da janela. "
                        "Consulte o terminal do Python; isto é um erro técnico, "
                        "não ausência de oportunidade."
                    ),
                    "odds_required": [],
                    "diagnostics": diagnostics,
                }
            return {
                "found": False,
                "reason": "NO_SAFE_OPPORTUNITY",
                "message": (
                    "Nenhum mercado atingiu os critérios mínimos de histórico, "
                    "qualidade e probabilidade."
                ),
                "odds_required": [],
                "diagnostics": diagnostics,
            }

        best = select_best_combination(
            candidates,
            target_min=target_odd,
            target_max=target_odd_max,
            max_selections=max_selections,
        )
        if best is None:
            return {
                "found": False,
                "reason": "NO_ODD_COMBINATION",
                "message": (
                    "Há mercados seguros, mas nenhuma combinação automática "
                    f"de 1 a {max_selections} seleções ficou entre "
                    f"{target_odd:.2f} e {target_odd_max:.2f}."
                ),
                "odds_required": [],
                "diagnostics": {
                    **diagnostics,
                    "eligible_markets": len(candidates),
                },
            }

        ticket = _ticket_response(
            best,
            target_odd,
            target_odd_max,
            calculated_at=now,
        )
        logger.info(
            "[FIND] bilhete gerado odd=%.3f prob=%.4f seleções=%s",
            ticket["final_odd"],
            ticket["combined_prob"],
            len(ticket["selections"]),
        )
        return {
            "found": True,
            "ticket": ticket,
            "diagnostics": {
                **diagnostics,
                "eligible_markets": len(candidates),
            },
        }
    finally:
        db.close()


def debug_find_ticket_for_target(
    days: int = 7,
    target_odd: float = TARGET_ODD_MIN,
) -> Dict[str, Any]:
    return find_ticket_for_target(days=days, target_odd=target_odd)
