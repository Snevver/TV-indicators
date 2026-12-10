"""Shared time helpers."""
from __future__ import annotations

import pandas as pd

NY = "America/New_York"


def regular_session(df: pd.DataFrame) -> pd.DataFrame:
    t = df.index.hour * 60 + df.index.minute
    df = df[(t >= 570) & (t < 960) & (df.index.dayofweek < 5)]
    return df[~df.index.duplicated()].sort_index()
