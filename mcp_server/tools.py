"""The 8 MCP tools backing the Northwind Labs HR assistant.

These are plain, synchronous, dependency-light functions — no MCP-specific types appear
here. `server.py` registers each one with the MCP server; tests call them directly. Every
function returns `dict[str, Any]` and never raises: invalid input, a missing employee, a
missing index, or any unexpected failure comes back as `{"error": <code>, "hint": <message>}`
per CLAUDE.md's tool-error convention, rather than propagating an exception to the agent
loop or the MCP transport.

Tool inventory (doc_id below is a RAG tool; employee_id below is a mock-data tool; the
two bridging tools and the two mutating/drafting tools round out the required >=5 with
>=1 of each):
    1. search_policy_documents   (RAG)
    2. get_policy_section        (RAG)
    3. lookup_employee_profile   (mock data)
    4. check_pto_balance         (mock data)
    5. lookup_benefits_status    (mock data)
    6. check_policy_compliance   (rule engine over mock data + policy thresholds)
    7. create_mock_hr_ticket     (mock, mutating, confirmation-gated)
    8. draft_hr_email            (mock, drafting only, never sends)
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from rag.retrieve import get_section_as_dicts, search_as_dicts

from . import data_access as da
from .config import AS_OF_DATE

KNOWN_DOC_IDS = frozenset(
    {
        "pto-policy",
        "holiday-calendar",
        "remote-work-policy",
        "expense-policy",
        "data-security-policy",
        "benefits-guide",
        "onboarding-guide",
        "equipment-policy",
        "leave-policy",
        "conduct-policy",
    }
)

VALID_TICKET_CATEGORIES = frozenset(
    {
        "pto_exception",
        "benefits_change",
        "equipment_issue",
        "remote_work_request",
        "leave_of_absence",
        "conduct_concern",
        "general_hr_question",
    }
)

_ACCEPTABLE_PERFORMANCE_RATINGS = frozenset({"Meets Expectations", "Exceeds Expectations"})
_REMOTE_APPROVED_COUNTRIES = frozenset({"US", "CA", "UK"})

_EMAIL_TEMPLATES: dict[str, str] = {
    "pto_request": "I'm writing to request PTO as follows:",
    "remote_work_request": "I'm writing to request a change to my work-location status:",
    "benefits_question": "I have a question about my benefits enrollment:",
    "leave_of_absence": "I'm writing to request a leave of absence:",
    "general": "I'm reaching out regarding the following:",
}


def _error(code: str, hint: str) -> dict[str, Any]:
    return {"error": code, "hint": hint}


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _business_days_after(start: date, end: date) -> int:
    """Count weekdays strictly after `start` up to and including `end` (0 if end <= start).
    Used as a simple proxy for "business days of notice" — holidays aren't excluded, which
    is an intentional simplification for this mock tool, not an oversight.
    """
    if end <= start:
        return 0
    count = 0
    d = start + timedelta(days=1)
    while d <= end:
        if d.weekday() < 5:
            count += 1
        d += timedelta(days=1)
    return count


# --- 1. search_policy_documents -------------------------------------------------------------


def search_policy_documents(query: str, k: int = 5, doc_id: str | None = None) -> dict[str, Any]:
    """Semantically search the Northwind Labs HR policy corpus for passages relevant to a
    question, returning each match's doc_id, title, section, snippet, full chunk text, and
    similarity score. Use this for "how/what/when/am I eligible" style policy questions
    where you don't already know which document and section has the answer. Optionally
    restrict to one `doc_id` (see KNOWN_DOC_IDS / get_policy_section) if you already know
    the relevant document.
    """
    if not query or not query.strip():
        return _error("empty_query", "Provide a non-empty `query` describing the policy question.")
    if doc_id is not None and doc_id not in KNOWN_DOC_IDS:
        return _error(
            "unknown_doc_id",
            f"doc_id must be one of {sorted(KNOWN_DOC_IDS)} or omitted to search the whole corpus.",
        )
    k = max(1, min(int(k), 20))
    try:
        results = search_as_dicts(query, k=k, doc_id=doc_id)
    except RuntimeError as exc:
        return _error("index_not_built", str(exc))
    except Exception as exc:  # pragma: no cover - defensive catch-all per CLAUDE.md
        return _error("search_failed", str(exc))

    return {
        "query": query,
        "k": k,
        "doc_id_filter": doc_id,
        "count": len(results),
        "results": results,
    }


# --- 2. get_policy_section -------------------------------------------------------------------


def get_policy_section(doc_id: str, section: str | None = None) -> dict[str, Any]:
    """Fetch the exact chunk(s) of a known policy document in document order, optionally
    filtered to a section whose heading path contains `section` as a case-insensitive
    substring (e.g. section="Accrual Cap"). Use this once you know the right doc_id (e.g.
    from a prior search_policy_documents call, or because the user named the policy) rather
    than re-running a similarity search.
    """
    if not doc_id or doc_id not in KNOWN_DOC_IDS:
        return _error("unknown_doc_id", f"doc_id must be one of {sorted(KNOWN_DOC_IDS)}.")
    try:
        chunks = get_section_as_dicts(doc_id, section=section)
    except RuntimeError as exc:
        return _error("index_not_built", str(exc))
    except Exception as exc:  # pragma: no cover
        return _error("lookup_failed", str(exc))

    if not chunks:
        return _error(
            "section_not_found",
            f"No chunks found for doc_id={doc_id!r}"
            + (f" with section containing {section!r}." if section else "."),
        )
    return {"doc_id": doc_id, "section_filter": section, "count": len(chunks), "chunks": chunks}


# --- 3. lookup_employee_profile ---------------------------------------------------------------


def lookup_employee_profile(employee_id: str) -> dict[str, Any]:
    """Look up a Northwind Labs employee's profile by employee_id (e.g. EMP-1001): name,
    department, title, manager, home office, country, work-location status, employment
    type, hire date, tenure, last performance rating, and PIP status.
    """
    if not employee_id or not employee_id.strip():
        return _error("missing_employee_id", "Provide an employee_id, e.g. EMP-1001.")
    employee = da.find_employee(employee_id.strip())
    if not employee:
        return _error(
            "employee_not_found",
            f"No employee found with employee_id={employee_id!r}. Ask the user to confirm their employee ID.",
        )
    return {"employee": employee}


# --- 4. check_pto_balance ----------------------------------------------------------------------


def check_pto_balance(employee_id: str) -> dict[str, Any]:
    """Check a Northwind Labs employee's current PTO/sick balance, accrual rate and cap,
    and year-to-date usage, per the PTO Policy. Flags eligible=false (with a reason) for
    employees not eligible for PTO (e.g. contractors), and flags whether the employee has
    completed the 30-day onboarding window required before PTO can be used.
    """
    if not employee_id or not employee_id.strip():
        return _error("missing_employee_id", "Provide an employee_id, e.g. EMP-1001.")
    employee_id = employee_id.strip()

    employee = da.find_employee(employee_id)
    if not employee:
        return _error("employee_not_found", f"No employee found with employee_id={employee_id!r}.")
    balance = da.find_pto_balance(employee_id)
    if not balance:
        return _error("balance_not_found", f"No PTO balance record found for employee_id={employee_id!r}.")

    hire_date = _parse_date(employee.get("hire_date"))
    days_since_hire = (AS_OF_DATE - hire_date).days if hire_date else None
    onboarding_complete = days_since_hire is not None and days_since_hire >= 30
    can_use_pto_now = bool(balance.get("eligible")) and onboarding_complete

    result: dict[str, Any] = dict(balance)
    result.update(
        {
            "full_name": employee.get("full_name"),
            "as_of_date": AS_OF_DATE.isoformat(),
            "days_since_hire": days_since_hire,
            "onboarding_complete": onboarding_complete,
            "can_use_pto_now": can_use_pto_now,
            "policy_reference": "PTO Policy, Section 1 (eligibility/onboarding) and Section 3 (cap/carryover)",
        }
    )
    return result


# --- 5. lookup_benefits_status -----------------------------------------------------------------


def lookup_benefits_status(employee_id: str) -> dict[str, Any]:
    """Look up a Northwind Labs employee's benefits enrollment: medical/dental/vision plan,
    HSA balance, retirement plan and contribution rate, FSA elections, and supplemental
    life coverage, per the Benefits Guide.
    """
    if not employee_id or not employee_id.strip():
        return _error("missing_employee_id", "Provide an employee_id, e.g. EMP-1001.")
    employee_id = employee_id.strip()

    employee = da.find_employee(employee_id)
    if not employee:
        return _error("employee_not_found", f"No employee found with employee_id={employee_id!r}.")
    benefits = da.find_benefits(employee_id)
    if not benefits:
        return _error(
            "benefits_record_not_found", f"No benefits enrollment record found for employee_id={employee_id!r}."
        )

    result: dict[str, Any] = dict(benefits)
    result["full_name"] = employee.get("full_name")
    result["policy_reference"] = "Benefits Guide"
    return result


# --- 6. check_policy_compliance ----------------------------------------------------------------


def check_policy_compliance(
    check_type: Literal["remote_work_eligibility", "pto_request"],
    employee_id: str,
    requested_pto_days: float | None = None,
    requested_start_date: str | None = None,
) -> dict[str, Any]:
    """Run a deterministic, rule-based compliance check against the fixed thresholds in the
    relevant policy, using the employee's profile (and, for pto_request, their PTO balance).
    This evaluates the data-driven criteria only — it does not replace the human sign-offs
    the policy still requires (e.g. manager/VP approval for a remote work request).

    check_type="remote_work_eligibility": the 5 criteria in the Remote & Hybrid Work Policy,
      Section 2, for whether the employee is eligible to *request* Fully Remote status.
    check_type="pto_request": onboarding eligibility, balance sufficiency, and the
      notice-window requirement in the PTO Policy, Sections 1 and 4. Requires
      requested_pto_days; requested_start_date (YYYY-MM-DD) is optional but needed to
      evaluate the notice window.
    """
    if not employee_id or not employee_id.strip():
        return _error("missing_employee_id", "Provide an employee_id, e.g. EMP-1001.")
    employee_id = employee_id.strip()

    employee = da.find_employee(employee_id)
    if not employee:
        return _error("employee_not_found", f"No employee found with employee_id={employee_id!r}.")

    if check_type == "remote_work_eligibility":
        return _check_remote_work_eligibility(employee)
    if check_type == "pto_request":
        if requested_pto_days is None:
            return _error("missing_requested_pto_days", "Provide requested_pto_days for a pto_request check.")
        return _check_pto_request(employee, requested_pto_days, requested_start_date)
    return _error("unknown_check_type", "check_type must be 'remote_work_eligibility' or 'pto_request'.")


def _check_remote_work_eligibility(employee: dict[str, Any]) -> dict[str, Any]:
    hire_date = _parse_date(employee.get("hire_date"))
    days_since_hire = (AS_OF_DATE - hire_date).days if hire_date else None

    criteria = [
        {
            "criterion": "90_days_tenure",
            "met": days_since_hire is not None and days_since_hire >= 90,
            "detail": (
                f"{days_since_hire} day(s) since hire; needs >= 90."
                if days_since_hire is not None
                else "hire_date unknown."
            ),
        },
        {
            "criterion": "performance_and_no_active_pip",
            "met": (
                employee.get("performance_rating_last") in _ACCEPTABLE_PERFORMANCE_RATINGS
                and employee.get("pip_status") != "active"
            ),
            "detail": (
                f"last rating={employee.get('performance_rating_last')!r}, "
                f"pip_status={employee.get('pip_status')!r}."
            ),
        },
        {
            "criterion": "role_remote_eligible",
            "met": bool(employee.get("role_remote_eligible")),
            "detail": f"role_remote_eligible={employee.get('role_remote_eligible')!r}.",
        },
        {
            "criterion": "approved_country",
            "met": employee.get("country") in _REMOTE_APPROVED_COUNTRIES,
            "detail": (
                f"country={employee.get('country')!r} (approved: {sorted(_REMOTE_APPROVED_COUNTRIES)}); "
                "a different country needs an International Remote Work Exception."
            ),
        },
    ]
    eligible_to_request = all(c["met"] for c in criteria)
    return {
        "check_type": "remote_work_eligibility",
        "employee_id": employee["employee_id"],
        "as_of_date": AS_OF_DATE.isoformat(),
        "eligible_to_request": eligible_to_request,
        "criteria": criteria,
        "policy_reference": "Remote & Hybrid Work Policy, Section 2",
        "note": (
            "Meeting all criteria makes the employee eligible to REQUEST Fully Remote "
            "status; it is not an automatic entitlement. Manager and department VP "
            "sign-off in the HR system's Remote Work Request workflow is still required."
        ),
    }


def _check_pto_request(
    employee: dict[str, Any], requested_days: float, requested_start_date: str | None
) -> dict[str, Any]:
    employee_id = employee["employee_id"]
    balance = da.find_pto_balance(employee_id)
    if not balance or not balance.get("eligible"):
        return _error(
            "not_pto_eligible",
            f"{employee_id} is not eligible for PTO (e.g. a contractor) per PTO Policy, Section 1.",
        )

    hire_date = _parse_date(employee.get("hire_date"))
    days_since_hire = (AS_OF_DATE - hire_date).days if hire_date else None
    onboarding_complete = days_since_hire is not None and days_since_hire >= 30

    requested_hours = requested_days * 8
    available_hours = balance.get("pto_balance_hours") or 0
    sufficient_balance = requested_hours <= available_hours

    notice_days_required = 5 if requested_days <= 3 else 14
    notice_met: bool | None = None
    notice_detail = "No requested_start_date provided; notice window not evaluated."
    if requested_start_date:
        start = _parse_date(requested_start_date)
        if start:
            business_days = _business_days_after(AS_OF_DATE, start)
            notice_met = business_days >= notice_days_required
            notice_detail = (
                f"{business_days} business day(s) of notice given; PTO Policy Section 4 "
                f"requires >= {notice_days_required} for a {requested_days}-day request."
            )
        else:
            notice_detail = f"Could not parse requested_start_date={requested_start_date!r}; expected YYYY-MM-DD."

    checks = [
        {
            "criterion": "onboarding_complete",
            "met": onboarding_complete,
            "detail": (
                f"{days_since_hire} day(s) since hire; needs >= 30."
                if days_since_hire is not None
                else "hire_date unknown."
            ),
        },
        {
            "criterion": "sufficient_balance",
            "met": sufficient_balance,
            "detail": f"requested {requested_hours:g} hour(s) vs. {available_hours:g} hour(s) available.",
        },
        {"criterion": "notice_window", "met": notice_met, "detail": notice_detail},
    ]
    evaluated = [c["met"] for c in checks if c["met"] is not None]
    compliant = bool(evaluated) and all(evaluated)

    return {
        "check_type": "pto_request",
        "employee_id": employee_id,
        "as_of_date": AS_OF_DATE.isoformat(),
        "requested_pto_days": requested_days,
        "requested_start_date": requested_start_date,
        "compliant": compliant,
        "checks": checks,
        "current_balance_hours": available_hours,
        "policy_reference": "PTO Policy, Sections 1, 3, and 4",
        "note": "Even when compliant, the request still requires manager approval in the HR system.",
    }


# --- 7. create_mock_hr_ticket ------------------------------------------------------------------


def create_mock_hr_ticket(
    employee_id: str,
    category: Literal[
        "pto_exception",
        "benefits_change",
        "equipment_issue",
        "remote_work_request",
        "leave_of_absence",
        "conduct_concern",
        "general_hr_question",
    ],
    subject: str,
    description: str,
    confirmed: bool = False,
) -> dict[str, Any]:
    """Create a MOCK HR ticket on behalf of an employee in this project's mock_data/
    tickets.json — nothing is filed anywhere outside this repo. This is an irreversible
    (from the conversation's point of view) write action, so per project policy it REFUSES
    to create anything unless confirmed=true. Always call this first with confirmed=false
    (or omitted) to validate the inputs, show the user the exact subject/category/
    description, get their explicit approval, and only then call again with confirmed=true.
    """
    if not employee_id or not employee_id.strip():
        return _error("missing_employee_id", "Provide an employee_id, e.g. EMP-1001.")
    employee_id = employee_id.strip()
    if category not in VALID_TICKET_CATEGORIES:
        return _error("invalid_category", f"category must be one of {sorted(VALID_TICKET_CATEGORIES)}.")
    if not subject or not subject.strip():
        return _error("missing_subject", "Provide a short `subject` for the ticket.")
    if not description or not description.strip():
        return _error("missing_description", "Provide a `description` for the ticket.")

    employee = da.find_employee(employee_id)
    if not employee:
        return _error("employee_not_found", f"No employee found with employee_id={employee_id!r}.")

    if not confirmed:
        return _error(
            "confirmation_required",
            "This would create a real ticket record. Show the user the exact subject, "
            "category, and description, get their explicit confirmation, then call this "
            "tool again with confirmed=true. No ticket has been created.",
        )

    ticket = {
        "ticket_id": da.next_ticket_id(),
        "employee_id": employee_id,
        "category": category,
        "subject": subject.strip(),
        "description": description.strip(),
        "status": "open",
        "created_by": "hr_assistant",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "resolved_at": None,
        "confirmed_by_user": True,
    }
    try:
        da.append_ticket(ticket)
    except Exception as exc:  # pragma: no cover
        return _error("ticket_write_failed", str(exc))
    return {"ticket": ticket}


# --- 8. draft_hr_email -------------------------------------------------------------------------


def draft_hr_email(
    employee_id: str,
    purpose: Literal["pto_request", "remote_work_request", "benefits_question", "leave_of_absence", "general"],
    key_points: list[str],
    recipient: Literal["manager", "people_ops", "employee"] = "people_ops",
) -> dict[str, Any]:
    """Draft (but never send) an HR-related email on behalf of an employee, using a fixed
    template filled in with the given key points. The returned draft is text only — this
    tool has no ability to transmit email and sending one is always a separate, human,
    out-of-band step after explicit review.
    """
    if not employee_id or not employee_id.strip():
        return _error("missing_employee_id", "Provide an employee_id, e.g. EMP-1001.")
    employee = da.find_employee(employee_id.strip())
    if not employee:
        return _error("employee_not_found", f"No employee found with employee_id={employee_id!r}.")
    if purpose not in _EMAIL_TEMPLATES:
        return _error("invalid_purpose", f"purpose must be one of {sorted(_EMAIL_TEMPLATES)}.")
    if not key_points:
        return _error("missing_key_points", "Provide at least one key_point to include in the draft.")

    sender_name = employee.get("preferred_name") or employee.get("full_name") or employee_id
    recipient_label = {
        "manager": "Manager",
        "people_ops": "People Operations",
        "employee": sender_name,
    }[recipient]

    subject = f"{sender_name} — {purpose.replace('_', ' ').title()}"
    bullet_points = "\n".join(f"- {point}" for point in key_points)
    body = (
        f"To: {recipient_label}\n\n"
        f"Hi,\n\n"
        f"{_EMAIL_TEMPLATES[purpose]}\n\n"
        f"{bullet_points}\n\n"
        f"Thanks,\n{sender_name}"
    )

    return {
        "draft": {"to": recipient_label, "subject": subject, "body": body},
        "requires_confirmation": True,
        "note": (
            "This is a draft only. No email has been sent. Share it with the employee for "
            "review and explicit confirmation before it is sent through a real email client."
        ),
    }
