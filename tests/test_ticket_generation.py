import os
import unittest


os.environ.setdefault(
    "DATABASE_URL",
    "postgresql://postgres:postgres@localhost:5432/epc_ia_test",
)

from src.core.market_catalog import market_label, settle_market
from src.core.match_context import (
    goal_context_probability,
    matches_since_goalless_draw,
)
from src.core.odds_estimator import estimated_odd_from_probability
from src.core.probability_math import probability_from_matrix, score_matrix
from src.core.strength_classifier import classify_matchup
from src.core.ticket_optimizer import select_best_combination


def candidate(
    fixture_id: int,
    odd: float,
    probability: float,
    code: str = "AWAY_HANDICAP_PLUS_3",
    priority: float = 1.0,
    group: str = "Handicap - Resultado Final",
):
    return {
        "fixture_id": fixture_id,
        "odd": odd,
        "prob": probability,
        "market_code": code,
        "market_group": group,
        "analysis_quality": 0.82,
        "priority": priority,
        "model_edge": 0.02,
    }


class HandicapSettlementTest(unittest.TestCase):
    def test_plus_three_wins_when_team_loses_by_two(self):
        self.assertTrue(settle_market("AWAY_HANDICAP_PLUS_3", 2, 0))

    def test_plus_three_does_not_win_on_virtual_draw(self):
        self.assertFalse(settle_market("AWAY_HANDICAP_PLUS_3", 3, 0))

    def test_plus_two_does_not_win_on_virtual_draw(self):
        self.assertFalse(settle_market("HOME_HANDICAP_PLUS_2", 0, 2))

    def test_plus_four_does_not_win_on_virtual_draw(self):
        self.assertFalse(settle_market("AWAY_HANDICAP_PLUS_4", 4, 0))

    def test_double_chance_includes_draw(self):
        self.assertTrue(settle_market("HOME_OR_DRAW", 1, 1))
        self.assertTrue(settle_market("AWAY_OR_DRAW", 1, 1))

    def test_betano_label_is_explicit(self):
        self.assertEqual(
            market_label("AWAY_HANDICAP_PLUS_3", "Cruzeiro", "Remo"),
            "Remo +3",
        )


class CombinationTest(unittest.TestCase):
    def test_prefers_single_when_it_is_already_in_target_range(self):
        result = select_best_combination(
            [
                candidate(100, 1.17, 0.90),
                candidate(101, 1.08, 0.94),
                candidate(102, 1.08, 0.93),
            ]
        )
        self.assertIsNotNone(result)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["fixture_id"], 100)

    def test_selects_two_distinct_fixtures_in_target_range(self):
        result = select_best_combination(
            [
                candidate(101, 1.08, 0.94),
                candidate(102, 1.08, 0.93),
                candidate(103, 1.03, 0.97, "TOTAL_UNDER_6_5", 0.62),
            ]
        )
        self.assertIsNotNone(result)
        self.assertEqual({item["fixture_id"] for item in result}, {101, 102})

    def test_never_combines_two_markets_from_same_fixture(self):
        result = select_best_combination(
            [
                candidate(101, 1.08, 0.95),
                candidate(101, 1.08, 0.94, "TOTAL_OVER_0_5", 0.94),
            ]
        )
        self.assertIsNone(result)

    def test_uses_three_legs_when_two_do_not_reach_target(self):
        result = select_best_combination(
            [
                candidate(101, 1.05, 0.95),
                candidate(102, 1.05, 0.94),
                candidate(103, 1.05, 0.93),
            ]
        )
        self.assertIsNotNone(result)
        self.assertEqual(len(result), 3)

    def test_never_uses_more_than_four_legs(self):
        result = select_best_combination(
            [
                candidate(101, 1.04, 0.95),
                candidate(102, 1.04, 0.95),
                candidate(103, 1.04, 0.95),
                candidate(104, 1.04, 0.95),
                candidate(105, 1.04, 0.95),
            ]
        )
        self.assertIsNotNone(result)
        self.assertEqual(len(result), 4)

    def test_keeps_best_candidate_from_each_market_group(self):
        result = select_best_combination(
            [
                candidate(101, 1.02, 0.98, "AWAY_HANDICAP_PLUS_3", 1.0),
                candidate(101, 1.03, 0.97, "AWAY_HANDICAP_PLUS_4", 0.88),
                candidate(
                    101,
                    1.08,
                    0.94,
                    "HOME_OR_DRAW",
                    0.97,
                    "Dupla Chance",
                ),
                candidate(
                    102,
                    1.08,
                    0.94,
                    "TOTAL_OVER_0_5",
                    0.94,
                    "Total de Gols",
                ),
            ]
        )
        self.assertIsNotNone(result)
        self.assertEqual(
            {item["market_code"] for item in result},
            {"HOME_OR_DRAW", "TOTAL_OVER_0_5"},
        )


class EstimatedOddTest(unittest.TestCase):
    def test_estimated_odd_looks_like_a_low_commercial_price(self):
        odd = estimated_odd_from_probability(
            0.90, "AWAY_HANDICAP_PLUS_3"
        )
        self.assertGreaterEqual(odd, 1.03)
        self.assertLessEqual(odd, 1.10)

    def test_higher_probability_never_produces_higher_odd(self):
        lower_confidence = estimated_odd_from_probability(
            0.89, "HOME_HANDICAP_PLUS_3"
        )
        higher_confidence = estimated_odd_from_probability(
            0.95, "HOME_HANDICAP_PLUS_3"
        )
        self.assertLessEqual(higher_confidence, lower_confidence)

    def test_odd_is_rounded_to_house_display_precision(self):
        odd = estimated_odd_from_probability(0.9137, "TOTAL_OVER_0_5")
        self.assertEqual(odd, round(odd, 2))

    def test_risky_market_is_not_artificially_capped_at_1_20(self):
        odd = estimated_odd_from_probability(
            0.65, "AWAY_HANDICAP_PLUS_3"
        )
        self.assertGreater(odd, 1.20)

    def test_plus_four_can_represent_safer_underdog_line(self):
        odd = estimated_odd_from_probability(
            0.82, "AWAY_HANDICAP_PLUS_4"
        )
        self.assertGreaterEqual(odd, 1.15)
        self.assertLessEqual(odd, 1.20)


class ProbabilityTest(unittest.TestCase):
    def test_score_matrix_is_normalized(self):
        matrix = score_matrix(1.35, 0.95)
        total = sum(sum(row) for row in matrix)
        self.assertAlmostEqual(total, 1.0, places=8)

    def test_plus_three_probability_excludes_virtual_draw(self):
        matrix = score_matrix(2.5, 0.4)
        strict = probability_from_matrix(matrix, lambda h, a: a + 3 > h)
        non_strict = probability_from_matrix(matrix, lambda h, a: a + 3 >= h)
        self.assertLess(strict, non_strict)


def strength_profile(
    results,
    *,
    avg_scored,
    avg_conceded,
    standing_ppg,
    standing_gd,
    desired_home,
):
    history = [
        {
            "scored": scored,
            "conceded": conceded,
            "played_home": desired_home if index < 5 else not desired_home,
        }
        for index, (scored, conceded) in enumerate(results)
    ]
    return {
        "games": len(history),
        "history": history,
        "avg_scored_context": avg_scored,
        "avg_conceded_context": avg_conceded,
        "xg_for": avg_scored,
        "xg_against": avg_conceded,
        "advanced": {
            "shots_on_target": 4.5 + (avg_scored - avg_conceded),
            "possession": 50 + 5 * (avg_scored - avg_conceded),
            "pass_accuracy": 78 + 3 * (avg_scored - avg_conceded),
        },
        "standing": {
            "played": len(history),
            "points_per_game": standing_ppg,
            "goal_difference_per_game": standing_gd,
        },
    }


class StrengthClassifierTest(unittest.TestCase):
    def test_missing_optional_statistics_do_not_break_classification(self):
        home = strength_profile(
            [(2, 0), (1, 0), (2, 1), (1, 1), (3, 0), (1, 0)],
            avg_scored=1.7,
            avg_conceded=0.5,
            standing_ppg=2.2,
            standing_gd=1.0,
            desired_home=True,
        )
        away = strength_profile(
            [(0, 1), (1, 2), (1, 1), (0, 2), (1, 0), (0, 1)],
            avg_scored=0.5,
            avg_conceded=1.3,
            standing_ppg=0.9,
            standing_gd=-0.7,
            desired_home=False,
        )
        for profile in (home, away):
            profile["xg_for"] = None
            profile["xg_against"] = None
            profile["advanced"] = {
                "shots_on_target": None,
                "possession": None,
                "pass_accuracy": None,
            }

        result = classify_matchup(
            home,
            away,
            league_home_goals=1.35,
            league_away_goals=1.10,
            expected_home=1.8,
            expected_away=0.7,
            analysis_quality=0.82,
        )

        self.assertIn(result["favorite_side"], {"HOME", "AWAY", "BALANCED"})
        self.assertNotIn("xg_balance", result["home_components"])
        self.assertNotIn("possession", result["home_components"])
        self.assertGreater(result["reliability"], 0.0)

    def test_strong_favorite_never_receives_positive_handicap(self):
        home = strength_profile(
            [(3, 0), (2, 0), (3, 1), (2, 1), (4, 0), (2, 0), (1, 0), (3, 1)],
            avg_scored=2.5,
            avg_conceded=0.5,
            standing_ppg=2.7,
            standing_gd=1.8,
            desired_home=True,
        )
        away = strength_profile(
            [(0, 2), (1, 3), (0, 1), (1, 2), (0, 3), (1, 1), (0, 2), (1, 2)],
            avg_scored=0.6,
            avg_conceded=2.0,
            standing_ppg=0.7,
            standing_gd=-1.3,
            desired_home=False,
        )

        result = classify_matchup(
            home,
            away,
            league_home_goals=1.35,
            league_away_goals=1.10,
            expected_home=2.6,
            expected_away=0.55,
            analysis_quality=0.90,
            h2h_home_index=0.90,
            h2h_matches=5,
        )

        self.assertEqual(result["favorite_side"], "HOME")
        self.assertEqual(result["dominance"], "STRONG")
        self.assertNotIn(
            "HOME_HANDICAP_PLUS_3",
            result["allowed_handicap_markets"],
        )
        self.assertIn(
            "AWAY_HANDICAP_PLUS_3",
            result["allowed_handicap_markets"],
        )
        self.assertIn(
            "AWAY_HANDICAP_PLUS_4",
            result["allowed_handicap_markets"],
        )
        self.assertIn(
            "HOME_OR_DRAW",
            result["allowed_double_chance_markets"],
        )
        self.assertNotIn(
            "AWAY_OR_DRAW",
            result["allowed_double_chance_markets"],
        )

    def test_balanced_match_can_evaluate_both_positive_sides(self):
        home = strength_profile(
            [(1, 0), (1, 1), (2, 1), (0, 1), (2, 2), (1, 1), (2, 1), (1, 2)],
            avg_scored=1.25,
            avg_conceded=1.10,
            standing_ppg=1.65,
            standing_gd=0.15,
            desired_home=True,
        )
        away = strength_profile(
            [(1, 0), (2, 1), (1, 1), (1, 2), (2, 2), (1, 0), (0, 1), (2, 1)],
            avg_scored=1.30,
            avg_conceded=1.05,
            standing_ppg=1.70,
            standing_gd=0.18,
            desired_home=False,
        )

        result = classify_matchup(
            home,
            away,
            league_home_goals=1.35,
            league_away_goals=1.10,
            expected_home=1.35,
            expected_away=1.20,
            analysis_quality=0.88,
        )

        self.assertEqual(result["dominance"], "BALANCED")
        self.assertIn(
            "HOME_HANDICAP_PLUS_3",
            result["allowed_handicap_markets"],
        )
        self.assertIn(
            "AWAY_HANDICAP_PLUS_3",
            result["allowed_handicap_markets"],
        )

    def test_low_reliability_does_not_guess_handicap_side(self):
        home = strength_profile(
            [(2, 0), (2, 1)],
            avg_scored=2.0,
            avg_conceded=0.5,
            standing_ppg=2.5,
            standing_gd=1.2,
            desired_home=True,
        )
        away = strength_profile(
            [(0, 2), (1, 2)],
            avg_scored=0.5,
            avg_conceded=2.0,
            standing_ppg=0.5,
            standing_gd=-1.2,
            desired_home=False,
        )

        result = classify_matchup(
            home,
            away,
            league_home_goals=1.35,
            league_away_goals=1.10,
            expected_home=2.4,
            expected_away=0.7,
            analysis_quality=0.35,
        )

        self.assertEqual(result["dominance"], "UNCERTAIN")
        self.assertEqual(result["allowed_handicap_markets"], [])
        self.assertEqual(result["allowed_double_chance_markets"], [])


class GoalContextTest(unittest.TestCase):
    def test_counts_matches_since_last_zero_zero(self):
        history = [
            {"scored": 2, "conceded": 1},
            {"scored": 1, "conceded": 0},
            {"scored": 0, "conceded": 0},
            {"scored": 3, "conceded": 0},
        ]
        self.assertEqual(matches_since_goalless_draw(history), 2)

    def test_goal_rich_context_scores_higher_than_repeated_zero_zero(self):
        goal_rich = [{"scored": 2, "conceded": 1}] * 8
        goalless = [{"scored": 0, "conceded": 0}] * 8

        rich = goal_context_probability(goal_rich, goal_rich, 1.0)
        poor = goal_context_probability(goalless, goalless, 0.0)

        self.assertGreater(rich["probability"], poor["probability"])
        self.assertEqual(rich["home_without_0_0"], 8)
        self.assertEqual(poor["home_without_0_0"], 0)


if __name__ == "__main__":
    unittest.main()
