"""AEGIS Primary Supervised Detection Engine & Champion/Challenger Selection."""
from ml.supervised.champion import (
    CHAMPION_ACCEPTANCE_CRITERIA,
    ChampionDetector,
    train_and_select_champion,
)

__all__ = [
    "CHAMPION_ACCEPTANCE_CRITERIA",
    "ChampionDetector",
    "train_and_select_champion",
]
