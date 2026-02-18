"""
sheets_manager.py
=================
Google Sheets integration for the Garrett Walker Job Application Assistant.

Manages three tabs inside a single Google Spreadsheet:

    Jobs Master        — Every job found, scored, and tracked. One row per listing.
    Search Parameters  — Log of every parameter set run, identified by numeric ID (0, 1, 2...).
    Site Audit         — Which boards were scraped, which were skipped and why,
                         with manual review links for blocked sites.

All three sheets are created automatically on first run if they don't exist.
Headers are written only when a sheet is empty, so re-running never clobbers data.

Usage:
    This module is not run directly. Import its functions from job_hunter.py
    or job_assistant.py.

        from sheets_manager import get_service, setup_all_sheets, append_jobs
"""

from datetime import datetime
from typing import Any

from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build

import config

# Google OAuth scope — read/write access to Sheets only
_SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

# Manual review URLs shown in the Site Audit tab for each blocked board
_MANUAL_REVIEW_URLS: dict[str, str] = {
    "LinkedIn":      "https://www.linkedin.com/jobs/search/?keywords=",
    "Glassdoor":     "https://www.glassdoor.com/Job/index.htm",
    "ZipRecruiter":  "https://www.ziprecruiter.com/jobs-search",
    "Monster":       "https://www.monster.com/jobs/search/",
    "CareerBuilder": "https://www.careerbuilder.com/jobs",
    "Dice":          "https://www.dice.com/jobs",
    "SimplyHired":   "https://www.simplyhired.com/search",
}


# ── Column Definitions ────────────────────────────────────────────────────────
# These lists define both the header row and the insertion order.
# If you add a column, add it here AND update the matching row-builder below.

JOBS_HEADERS: list[str] = [
    "Date Found",           # A
    "Job Title",            # B
    "Company",              # C
    "Location",             # D
    "Remote?",              # E
    "Salary (Listed)",      # F
    "Fit Score",            # G
    "Flag",                 # H  — APPLY / REVIEW / SKIP
    "Experience Required",  # I
    "Source (Board)",       # J
    "Parameter ID",         # K  — numeric ID matching Search Parameters tab
    "Duplicate Return",     # L  — "YES" if this listing was found on multiple boards
    "Duplicate Of",         # M  — which board/listing was the original
    "Job URL",              # N
    "Fit Reasoning",        # O
    "Matching Skills",      # P
    "Missing Skills",       # Q
    "Cover Letter Snippet", # R
    "Status",               # S  — manually updated (New / Applied / Rejected / Offer)
    "Notes",                # T
]

PARAMS_HEADERS: list[str] = [
    "Parameter ID",           # A  — 0, 1, 2...
    "Parameter Name / Title", # B
    "Keywords Used",          # C
    "Location",               # D
    "Remote Filter",          # E
    "Experience Cap (yrs)",   # F
    "Salary Minimum",         # G
    "Sites Searched (count)", # H
    "Sites Searched (names)", # I
    "Total Jobs Returned",    # J
    "Duplicate Returns",      # K
    "Date Run",               # L
]

SITE_AUDIT_HEADERS: list[str] = [
    "Site Name",         # A
    "Status",            # B  — "✅ Scraped" or "⚠️ Manual Review Needed"
    "Reason / Notes",    # C
    "Jobs Found",        # D
    "Manual Review URL", # E
]


# ── Service Factory ───────────────────────────────────────────────────────────

def get_service():
    """
    Build and return an authenticated Google Sheets API service object.

    Reads credentials from the path specified in config.GOOGLE_CREDENTIALS_FILE.
    Call this once at startup and pass the result to all other functions.
    """
    creds = Credentials.from_service_account_file(
        config.GOOGLE_CREDENTIALS_FILE, scopes=_SCOPES
    )
    return build("sheets", "v4", credentials=creds)


# ── Sheet Lifecycle ───────────────────────────────────────────────────────────

def _get_or_create_sheet(service, title: str) -> int:
    """
    Return the sheetId of a tab by title, creating it if it doesn't exist.

    Args:
        service: Authenticated Sheets API service.
        title:   Name of the tab to find or create.

    Returns:
        The integer sheetId.
    """
    meta   = service.spreadsheets().get(spreadsheetId=config.SPREADSHEET_ID).execute()
    sheets = meta.get("sheets", [])

    for sheet in sheets:
        if sheet["properties"]["title"] == title:
            return sheet["properties"]["sheetId"]

    # Tab not found — create it
    resp = service.spreadsheets().batchUpdate(
        spreadsheetId=config.SPREADSHEET_ID,
        body={"requests": [{"addSheet": {"properties": {"title": title}}}]},
    ).execute()

    return resp["replies"][0]["addSheet"]["properties"]["sheetId"]


def _ensure_headers(service, sheet_name: str, headers: list[str]) -> None:
    """
    Write the header row to a sheet only if the sheet is currently empty.

    This is safe to call on every startup — it will never overwrite existing data.
    """
    result = service.spreadsheets().values().get(
        spreadsheetId=config.SPREADSHEET_ID,
        range=f"{sheet_name}!A1:A1",
    ).execute()

    if not result.get("values"):
        service.spreadsheets().values().update(
            spreadsheetId=config.SPREADSHEET_ID,
            range=f"{sheet_name}!A1",
            valueInputOption="RAW",
            body={"values": [headers]},
        ).execute()


def setup_all_sheets(service) -> None:
    """
    Ensure all three required tabs exist and have the correct header rows.

    Safe to call on every run — creates missing tabs and writes headers only
    to empty sheets. Existing data is never modified.
    """
    for tab_name in ("Jobs Master", "Search Parameters", "Site Audit"):
        _get_or_create_sheet(service, tab_name)

    _ensure_headers(service, "Jobs Master",       JOBS_HEADERS)
    _ensure_headers(service, "Search Parameters", PARAMS_HEADERS)
    _ensure_headers(service, "Site Audit",        SITE_AUDIT_HEADERS)

    print("✅ Google Sheets structure verified.")


# ── Read Helpers ──────────────────────────────────────────────────────────────

def get_existing_urls(service) -> set[str]:
    """
    Return the set of all job URLs already present in the Jobs Master sheet.

    Used by job_hunter.py to skip re-scoring jobs that were found in a
    previous run, preventing duplicate rows from accumulating across sessions.
    """
    result = service.spreadsheets().values().get(
        spreadsheetId=config.SPREADSHEET_ID,
        range="Jobs Master!N:N",   # Column N = Job URL
    ).execute()

    rows = result.get("values", [])
    return {row[0] for row in rows[1:] if row}   # Skip header row


# ── Write Helpers ─────────────────────────────────────────────────────────────

def append_jobs(service, jobs_data: list[dict]) -> None:
    """
    Append a list of scored job records to the Jobs Master sheet.

    Each dict in jobs_data is expected to have keys aligned with the fields
    produced by score_batch() in job_hunter.py. Missing keys default to
    empty string / empty list gracefully.

    Args:
        service:   Authenticated Sheets API service.
        jobs_data: List of scored job dicts to append.
    """
    if not jobs_data:
        return

    rows: list[list[Any]] = []
    for j in jobs_data:
        rows.append([
            j.get("date_found", ""),
            j.get("title", ""),
            j.get("company", ""),
            j.get("location", ""),
            j.get("remote", ""),
            j.get("salary_listed", "Not listed"),
            j.get("fit_score", ""),
            j.get("flag", ""),
            j.get("experience_required", ""),
            j.get("source", ""),
            j.get("parameter_id", "0"),
            "YES" if j.get("is_duplicate") else "",
            j.get("duplicate_of", ""),
            j.get("url", ""),
            j.get("fit_reasoning", ""),
            ", ".join(j.get("garrett_matching_skills", [])),
            ", ".join(j.get("garrett_missing_skills", [])),
            j.get("cover_snippet", ""),
            "New",          # Status — user updates this manually as applications progress
            j.get("notes", ""),
        ])

    service.spreadsheets().values().append(
        spreadsheetId=config.SPREADSHEET_ID,
        range="Jobs Master!A1",
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body={"values": rows},
    ).execute()

    print(f"✅ Logged {len(rows)} jobs to Jobs Master sheet.")


def log_search_params(service, param_id: int, params: dict, stats: dict) -> None:
    """
    Append a parameter-set record to the Search Parameters sheet.

    Called once per search run after all scraping and scoring is complete.
    The param_id is the numeric identifier (0, 1, 2...) that links rows in
    the Jobs Master sheet back to the search that produced them.

    Args:
        service:   Authenticated Sheets API service.
        param_id:  Integer ID for this parameter set.
        params:    The parameter dict used for this run.
        stats:     Scrape statistics returned by run_scrape().
    """
    sources_used = [name for name, count in stats.get("sources", {}).items() if count > 0]

    service.spreadsheets().values().append(
        spreadsheetId=config.SPREADSHEET_ID,
        range="Search Parameters!A1",
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body={"values": [[
            str(param_id),
            params.get("name", f"Search {param_id}"),
            ", ".join(params.get("keywords", [])),
            params.get("location", "Jacksonville, FL + Remote"),
            params.get("remote_filter", "Both"),
            params.get("experience_cap", 5),
            params.get("salary_min", 50000),
            len(sources_used),
            ", ".join(sources_used),
            stats.get("total_raw", 0),
            stats.get("duplicates", 0),
            datetime.now().strftime("%Y-%m-%d %H:%M"),
        ]]},
    ).execute()

    print(f"✅ Logged parameter set '{params.get('name')}' (ID: {param_id}) to Search Parameters sheet.")


def log_site_audit(service, scraped_stats: dict[str, int], blocked_sites: dict[str, str]) -> None:
    """
    Rewrite the Site Audit sheet with a current snapshot of scraping results.

    The sheet is cleared (data rows only, headers preserved) and rewritten on
    every run so it always reflects the most recent execution.

    Scraped boards show their job count.
    Blocked boards show the reason they were skipped and a manual review URL.

    Args:
        service:        Authenticated Sheets API service.
        scraped_stats:  Dict of { board_name: job_count } from run_scrape().
        blocked_sites:  BLOCKED_SITES dict from job_scraper.py.
    """
    rows: list[list[Any]] = []

    # Boards we successfully scraped
    for site, count in scraped_stats.items():
        rows.append([site, "✅ Scraped", "Successfully searched", count, ""])

    # Boards we skipped — include the manual review URL for each
    for site, reason in blocked_sites.items():
        rows.append([
            site,
            "⚠️ Manual Review Needed",
            reason,
            "Unknown — manual search required",
            _MANUAL_REVIEW_URLS.get(site, ""),
        ])

    # Clear existing data rows (keep row 1 = headers)
    service.spreadsheets().values().clear(
        spreadsheetId=config.SPREADSHEET_ID,
        range="Site Audit!A2:E1000",
    ).execute()

    if rows:
        service.spreadsheets().values().append(
            spreadsheetId=config.SPREADSHEET_ID,
            range="Site Audit!A1",
            valueInputOption="RAW",
            insertDataOption="INSERT_ROWS",
            body={"values": rows},
        ).execute()

    print(
        f"✅ Site audit updated "
        f"({len(scraped_stats)} scraped, {len(blocked_sites)} flagged for manual review)."
    )
