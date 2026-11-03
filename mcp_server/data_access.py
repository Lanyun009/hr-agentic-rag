"""Read/write access to mock_data/*.json.

This is intentionally simple — flat JSON files read fresh on every call (no caching of
mutable state) and a single in-process lock around the one write path (ticket creation).
That's appropriate for a single-process mock-data demo; it is explicitly not a concurrent
database and the docstrings here say so rather than implying otherwise.
"""
from __future__ import annotations

import json
from pathlib import Path
from threading import Lock
from typing import Any

from . import config

_ticket_write_lock = Lock()


def _load_json(path: Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_json(path: Path, data: dict[str, Any]) -> None:
    # Write to a temp file then atomically replace, so a crash mid-write can't leave
    # tickets.json truncated or invalid.
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    tmp_path.replace(path)


def load_employees() -> list[dict[str, Any]]:
    return _load_json(config.MOCK_DATA_DIR / "employees.json")["employees"]


def load_pto_balances() -> list[dict[str, Any]]:
    return _load_json(config.MOCK_DATA_DIR / "pto_balances.json")["balances"]


def load_benefits_enrollments() -> list[dict[str, Any]]:
    return _load_json(config.MOCK_DATA_DIR / "benefits_enrollment.json")["enrollments"]


def load_tickets_doc() -> dict[str, Any]:
    return _load_json(config.MOCK_DATA_DIR / "tickets.json")


def find_employee(employee_id: str) -> dict[str, Any] | None:
    return next((e for e in load_employees() if e.get("employee_id") == employee_id), None)


def find_pto_balance(employee_id: str) -> dict[str, Any] | None:
    return next((b for b in load_pto_balances() if b.get("employee_id") == employee_id), None)


def find_benefits(employee_id: str) -> dict[str, Any] | None:
    return next((b for b in load_benefits_enrollments() if b.get("employee_id") == employee_id), None)


def next_ticket_id(doc: dict[str, Any] | None = None) -> str:
    doc = doc if doc is not None else load_tickets_doc()
    nums = []
    for t in doc.get("tickets", []):
        tid = t.get("ticket_id", "")
        if tid.startswith("TICKET-") and tid[7:].isdigit():
            nums.append(int(tid[7:]))
    return f"TICKET-{(max(nums) + 1) if nums else 1:04d}"


def append_ticket(ticket: dict[str, Any]) -> dict[str, Any]:
    """Append a new ticket to mock_data/tickets.json. Callers are responsible for all
    validation (confirmation, category, employee existence) before calling this — it just
    persists.
    """
    path = config.MOCK_DATA_DIR / "tickets.json"
    with _ticket_write_lock:
        doc = _load_json(path)
        doc["tickets"].append(ticket)
        _save_json(path, doc)
    return ticket
