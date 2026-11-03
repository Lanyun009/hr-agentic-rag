"""Unit tests for the 8 MCP tool functions, called directly (no MCP transport) for speed
and precise coverage of business logic and error paths. The subprocess-level discovery/
call test lives in test_mcp_client.py.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from mcp_server import tools
from mcp_server.config import MOCK_DATA_DIR

TICKETS_PATH = MOCK_DATA_DIR / "tickets.json"


@pytest.fixture
def preserve_tickets_file():
    """Snapshot tickets.json before a test that writes to it and restore it afterward, so
    running the test suite never leaves extra tickets committed in mock_data/.
    """
    original = TICKETS_PATH.read_text(encoding="utf-8")
    try:
        yield
    finally:
        TICKETS_PATH.write_text(original, encoding="utf-8")


# --- search_policy_documents -----------------------------------------------------------------


def test_search_policy_documents_returns_results():
    result = tools.search_policy_documents("How many days of parental leave for primary caregivers?")
    assert "error" not in result
    assert result["count"] > 0
    assert result["results"][0]["doc_id"] == "leave-policy"


def test_search_policy_documents_rejects_empty_query():
    result = tools.search_policy_documents("")
    assert result["error"] == "empty_query"


def test_search_policy_documents_rejects_unknown_doc_id():
    result = tools.search_policy_documents("PTO", doc_id="not-a-real-doc")
    assert result["error"] == "unknown_doc_id"


def test_search_policy_documents_doc_id_filter_restricts_results():
    result = tools.search_policy_documents("holidays", doc_id="pto-policy", k=5)
    assert result["count"] > 0
    assert all(r["doc_id"] == "pto-policy" for r in result["results"])


# --- get_policy_section ------------------------------------------------------------------------


def test_get_policy_section_returns_chunks_for_known_doc():
    result = tools.get_policy_section("pto-policy")
    assert "error" not in result
    assert result["count"] > 0
    assert all(c["doc_id"] == "pto-policy" for c in result["chunks"])


def test_get_policy_section_filters_by_section_substring():
    result = tools.get_policy_section("pto-policy", section="Accrual Cap")
    assert "error" not in result
    assert all("Accrual Cap" in c["section"] for c in result["chunks"])


def test_get_policy_section_rejects_unknown_doc_id():
    result = tools.get_policy_section("not-a-real-doc")
    assert result["error"] == "unknown_doc_id"


def test_get_policy_section_reports_not_found_for_bogus_section():
    result = tools.get_policy_section("pto-policy", section="definitely not a real heading")
    assert result["error"] == "section_not_found"


# --- lookup_employee_profile --------------------------------------------------------------------


def test_lookup_employee_profile_known_employee():
    result = tools.lookup_employee_profile("EMP-1001")
    assert result["employee"]["full_name"] == "Maria Alvarez"


def test_lookup_employee_profile_unknown_employee():
    result = tools.lookup_employee_profile("EMP-9999")
    assert result["error"] == "employee_not_found"


def test_lookup_employee_profile_missing_id():
    result = tools.lookup_employee_profile("")
    assert result["error"] == "missing_employee_id"


# --- check_pto_balance --------------------------------------------------------------------------


def test_check_pto_balance_eligible_employee():
    result = tools.check_pto_balance("EMP-1001")
    assert result["eligible"] is True
    assert result["onboarding_complete"] is True
    assert result["can_use_pto_now"] is True


def test_check_pto_balance_contractor_not_eligible():
    result = tools.check_pto_balance("EMP-1018")
    assert result["eligible"] is False
    assert result["can_use_pto_now"] is False


def test_check_pto_balance_new_hire_onboarding_window():
    # EMP-1003 was hired 2026-09-14; AS_OF_DATE is 2026-11-02, well past the 30-day window.
    result = tools.check_pto_balance("EMP-1003")
    assert result["onboarding_complete"] is True
    assert result["days_since_hire"] == 49


def test_check_pto_balance_unknown_employee():
    result = tools.check_pto_balance("EMP-9999")
    assert result["error"] == "employee_not_found"


# --- lookup_benefits_status ----------------------------------------------------------------------


def test_lookup_benefits_status_known_employee():
    result = tools.lookup_benefits_status("EMP-1002")
    assert result["medical_plan"] == "northwind_core_hdhp"
    assert result["full_name"] == "David Chen"


def test_lookup_benefits_status_unknown_employee():
    result = tools.lookup_benefits_status("EMP-9999")
    assert result["error"] == "employee_not_found"


# --- check_policy_compliance: remote_work_eligibility ---------------------------------------------


def test_remote_eligibility_passes_for_established_eligible_employee():
    # EMP-1005: 6 years tenure, Exceeds Expectations, no PIP, remote-eligible role, CA.
    result = tools.check_policy_compliance("remote_work_eligibility", "EMP-1005")
    assert result["eligible_to_request"] is True
    assert all(c["met"] for c in result["criteria"])


def test_remote_eligibility_fails_for_new_hire_under_90_days():
    # EMP-1003: hired 2026-09-14, only 49 days before AS_OF_DATE.
    result = tools.check_policy_compliance("remote_work_eligibility", "EMP-1003")
    assert result["eligible_to_request"] is False
    tenure_check = next(c for c in result["criteria"] if c["criterion"] == "90_days_tenure")
    assert tenure_check["met"] is False


def test_remote_eligibility_fails_for_active_pip():
    # EMP-1004 is on an active PIP.
    result = tools.check_policy_compliance("remote_work_eligibility", "EMP-1004")
    assert result["eligible_to_request"] is False
    perf_check = next(c for c in result["criteria"] if c["criterion"] == "performance_and_no_active_pip")
    assert perf_check["met"] is False


def test_remote_eligibility_fails_for_non_remote_eligible_role():
    # EMP-1007 is a Hardware Lab Technician; role_remote_eligible is false.
    result = tools.check_policy_compliance("remote_work_eligibility", "EMP-1007")
    assert result["eligible_to_request"] is False
    role_check = next(c for c in result["criteria"] if c["criterion"] == "role_remote_eligible")
    assert role_check["met"] is False


# --- check_policy_compliance: pto_request -----------------------------------------------------


def test_pto_request_compliant_small_request_with_notice():
    # EMP-1001 has 96 hours (12 days) balance; request 2 days starting comfortably later.
    result = tools.check_policy_compliance(
        "pto_request", "EMP-1001", requested_pto_days=2, requested_start_date="2026-11-20"
    )
    assert result["compliant"] is True


def test_pto_request_insufficient_balance():
    # EMP-1017 has only 20 hours (2.5 days) balance; request 10 days.
    result = tools.check_policy_compliance(
        "pto_request", "EMP-1017", requested_pto_days=10, requested_start_date="2026-12-01"
    )
    assert result["compliant"] is False
    balance_check = next(c for c in result["checks"] if c["criterion"] == "sufficient_balance")
    assert balance_check["met"] is False


def test_pto_request_insufficient_notice():
    # 4+ day request requires 14 business days' notice; give only a few days.
    result = tools.check_policy_compliance(
        "pto_request", "EMP-1001", requested_pto_days=5, requested_start_date="2026-11-05"
    )
    assert result["compliant"] is False
    notice_check = next(c for c in result["checks"] if c["criterion"] == "notice_window")
    assert notice_check["met"] is False


def test_pto_request_contractor_not_eligible():
    result = tools.check_policy_compliance("pto_request", "EMP-1018", requested_pto_days=2)
    assert result["error"] == "not_pto_eligible"


def test_pto_request_requires_requested_pto_days():
    result = tools.check_policy_compliance("pto_request", "EMP-1001")
    assert result["error"] == "missing_requested_pto_days"


def test_check_policy_compliance_unknown_check_type():
    result = tools.check_policy_compliance("not_a_real_check", "EMP-1001")  # type: ignore[arg-type]
    assert result["error"] == "unknown_check_type"


# --- create_mock_hr_ticket ----------------------------------------------------------------------


def test_create_ticket_requires_confirmation():
    result = tools.create_mock_hr_ticket(
        employee_id="EMP-1001",
        category="general_hr_question",
        subject="Test",
        description="Test description",
        confirmed=False,
    )
    assert result["error"] == "confirmation_required"


def test_create_ticket_rejects_invalid_category():
    result = tools.create_mock_hr_ticket(
        employee_id="EMP-1001",
        category="not_a_real_category",  # type: ignore[arg-type]
        subject="Test",
        description="Test description",
        confirmed=True,
    )
    assert result["error"] == "invalid_category"


def test_create_ticket_rejects_unknown_employee():
    result = tools.create_mock_hr_ticket(
        employee_id="EMP-9999",
        category="general_hr_question",
        subject="Test",
        description="Test description",
        confirmed=True,
    )
    assert result["error"] == "employee_not_found"


def test_create_ticket_succeeds_when_confirmed(preserve_tickets_file):
    before = json.loads(TICKETS_PATH.read_text(encoding="utf-8"))
    result = tools.create_mock_hr_ticket(
        employee_id="EMP-1001",
        category="general_hr_question",
        subject="Test ticket from pytest",
        description="Created by test_create_ticket_succeeds_when_confirmed.",
        confirmed=True,
    )
    assert "error" not in result
    ticket = result["ticket"]
    assert ticket["employee_id"] == "EMP-1001"
    assert ticket["status"] == "open"
    assert ticket["confirmed_by_user"] is True

    after = json.loads(TICKETS_PATH.read_text(encoding="utf-8"))
    assert len(after["tickets"]) == len(before["tickets"]) + 1
    assert after["tickets"][-1]["ticket_id"] == ticket["ticket_id"]


def test_next_ticket_id_increments_past_existing_ids():
    doc = {"tickets": [{"ticket_id": "TICKET-0001"}, {"ticket_id": "TICKET-0007"}]}
    assert tools.da.next_ticket_id(doc) == "TICKET-0008"


# --- draft_hr_email -----------------------------------------------------------------------------


def test_draft_hr_email_produces_draft_requiring_confirmation():
    result = tools.draft_hr_email(
        employee_id="EMP-1001",
        purpose="pto_request",
        key_points=["Requesting Nov 20-21 off", "Coverage arranged with teammate"],
    )
    assert "error" not in result
    assert result["requires_confirmation"] is True
    assert "Maria" in result["draft"]["body"]
    assert "Nov 20-21" in result["draft"]["body"]


def test_draft_hr_email_rejects_empty_key_points():
    result = tools.draft_hr_email(employee_id="EMP-1001", purpose="general", key_points=[])
    assert result["error"] == "missing_key_points"


def test_draft_hr_email_rejects_unknown_employee():
    result = tools.draft_hr_email(employee_id="EMP-9999", purpose="general", key_points=["x"])
    assert result["error"] == "employee_not_found"
