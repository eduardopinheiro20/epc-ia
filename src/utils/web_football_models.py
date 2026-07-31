"""Contratos de dados do coletor web do EPC-IA.

Os modelos são deliberadamente independentes da API-Football. Eles representam
o conteúdo que foi confirmado na web antes de o coletor convertê-lo para os
modelos SQLAlchemy existentes em ``src.db``.
"""

from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field


class StrictModel(BaseModel):
    class Config:
        extra = "forbid"


class FixtureStatus(str, Enum):
    NOT_STARTED = "NS"
    TO_BE_DEFINED = "TBD"
    LIVE = "LIVE"
    FINISHED = "FT"
    AFTER_EXTRA_TIME = "AET"
    AFTER_PENALTIES = "PEN"
    POSTPONED = "PST"
    CANCELLED = "CANC"
    ABANDONED = "ABD"


class WebTeam(StrictModel):
    name: str = Field(min_length=2, max_length=160)
    country: Optional[str] = None


class WebTeamMatchStats(StrictModel):
    shots_total: Optional[int] = Field(default=None, ge=0)
    shots_on_goal: Optional[int] = Field(default=None, ge=0)
    shots_off_goal: Optional[int] = Field(default=None, ge=0)
    blocked_shots: Optional[int] = Field(default=None, ge=0)
    shots_inside_box: Optional[int] = Field(default=None, ge=0)
    shots_outside_box: Optional[int] = Field(default=None, ge=0)
    possession: Optional[float] = Field(default=None, ge=0, le=100)
    corners: Optional[int] = Field(default=None, ge=0)
    fouls: Optional[int] = Field(default=None, ge=0)
    yellow_cards: Optional[int] = Field(default=None, ge=0)
    red_cards: Optional[int] = Field(default=None, ge=0)
    saves: Optional[int] = Field(default=None, ge=0)
    total_passes: Optional[int] = Field(default=None, ge=0)
    accurate_passes: Optional[int] = Field(default=None, ge=0)
    pass_accuracy: Optional[float] = Field(default=None, ge=0, le=100)
    expected_goals: Optional[float] = Field(default=None, ge=0)
    dangerous_attacks: Optional[int] = Field(default=None, ge=0)
    assists: Optional[int] = Field(default=None, ge=0)


class WebFixture(StrictModel):
    competition_name: str = Field(min_length=2, max_length=160)
    competition_country: Optional[str] = None
    season: Optional[int] = Field(default=None, ge=1900, le=2200)
    kickoff_at: str = Field(
        description="Data e hora ISO 8601 com fuso, por exemplo 2026-07-29T19:30:00-03:00"
    )
    status: FixtureStatus
    home_team: WebTeam
    away_team: WebTeam
    home_goals: Optional[int] = Field(default=None, ge=0)
    away_goals: Optional[int] = Field(default=None, ge=0)
    home_stats: Optional[WebTeamMatchStats] = None
    away_stats: Optional[WebTeamMatchStats] = None
    source_urls: List[str] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1)


class FixtureBatch(StrictModel):
    fixtures: List[WebFixture] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)

