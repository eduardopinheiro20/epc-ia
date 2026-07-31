# src/jobs/populate_team_strength.py

from collections import defaultdict
from datetime import datetime, timedelta
from src.db import SessionLocal, Fixture, TeamStrength

MIN_MATCHES_REQUIRED = 5
MAX_MATCHES = 20

# pesos para jogos mais recentes
RECENCY_WEIGHTS = [1.3, 1.25, 1.2, 1.15, 1.1]


def weighted_average(values):
    if not values:
        return 0.0
    weights = (
        RECENCY_WEIGHTS[:len(values)]
        if len(values) <= len(RECENCY_WEIGHTS)
        else [1.0] * len(values)
    )
    return sum(v * w for v, w in zip(values, weights)) / sum(weights)


def run_team_strength(season: int):
    db = SessionLocal()

    print("[JOB][TEAM] Iniciando cálculo de força dos times")

    stats = defaultdict(lambda: {
        "goals_for": [],
        "goals_against": [],
        "home_goals": [],
        "away_goals": [],
        "league_id": None
    })

    fixtures = (
        db.query(Fixture)
        .filter(
            Fixture.status == "FT",
            Fixture.home_goals.isnot(None),
            Fixture.away_goals.isnot(None)
        )
        .order_by(Fixture.date.desc())
        .limit(5000)  # proteção
        .all()
    )

    for f in fixtures:
        hid = f.home_team_id
        aid = f.away_team_id

        stats[hid]["goals_for"].append(f.home_goals)
        stats[hid]["goals_against"].append(f.away_goals)
        stats[hid]["home_goals"].append(f.home_goals)
        stats[hid]["league_id"] = f.league_id

        stats[aid]["goals_for"].append(f.away_goals)
        stats[aid]["goals_against"].append(f.home_goals)
        stats[aid]["away_goals"].append(f.away_goals)
        stats[aid]["league_id"] = f.league_id

    updated = 0

    for team_id, s in stats.items():

        games = len(s["goals_for"])
        if games < MIN_MATCHES_REQUIRED:
            continue

        goals_for = s["goals_for"][:MAX_MATCHES]
        goals_against = s["goals_against"][:MAX_MATCHES]

        attack = weighted_average(goals_for)
        defense = weighted_average(goals_against)
        overall = attack - defense

        home_strength = weighted_average(s["home_goals"])
        away_strength = weighted_average(s["away_goals"])

        existing = (
            db.query(TeamStrength)
            .filter_by(
                team_id=team_id,
                league_id=s["league_id"],
                season=season
            )
            .first()
        )

        if not existing:
            existing = TeamStrength(
                team_id=team_id,
                league_id=s["league_id"],
                season=season
            )
            db.add(existing)

        existing.attack_strength = round(attack, 3)
        existing.defense_strength = round(defense, 3)
        existing.overall_strength = round(overall, 3)
        existing.home_strength = round(home_strength, 3)
        existing.away_strength = round(away_strength, 3)
        existing.matches_used = games

        updated += 1

    db.commit()
    db.close()

    print(f"[JOB][TEAM] TeamStrength atualizado para {updated} times")
    print("[JOB][TEAM] Finalizado com sucesso")


if __name__ == "__main__":
    run_team_strength(season=2025)


# python -m src.jobs.populate_team_strength