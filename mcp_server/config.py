"""Configuration for the MCP server: where mock data lives, and the fixed reference date
used for any "how many days since hire" / "is the notice window satisfied" calculation.

AS_OF_DATE is pinned (not `date.today()`) because mock_data/*.json carries its own
`snapshot_date` (2026-11-02) that every balance and enrollment record is consistent with.
Using the real wall-clock date would silently drift out of sync with that snapshot as time
passes, making every tenure/eligibility calculation wrong without any code change. Override
via MOCK_DATA_AS_OF (YYYY-MM-DD) only for testing a different reference date.
"""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MOCK_DATA_DIR = Path(os.getenv("MOCK_DATA_DIR", PROJECT_ROOT / "mock_data"))

_AS_OF_RAW = os.getenv("MOCK_DATA_AS_OF", "2026-11-02")
AS_OF_DATE: date = date.fromisoformat(_AS_OF_RAW)

SERVER_NAME = "northwind-hr-assistant"
