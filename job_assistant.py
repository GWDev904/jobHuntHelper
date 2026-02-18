"""
job_assistant.py
================
Manual job analysis tool for the Garrett Walker Job Application Assistant.

Use this when you want to analyze a single job listing you found yourself —
on LinkedIn, a company careers page, or anywhere else. Paste a URL or the
raw job description text, and this tool will:

    - Fetch the page content (if a URL is provided)
    - Analyze the listing with Claude AI against your resume
    - Score it 0-100 and flag it as APPLY / REVIEW / SKIP
    - Generate pre-filled answers to common application form fields
    - Write a personalized cover letter opening for the role
    - Log everything to your Google Sheets tracker

You stay in control of the final "Submit" button on every application —
this tool does the research and prep work, you do the applying.

Usage:
    python job_assistant.py

Note:
    For automated discovery across multiple job boards, use job_hunter.py instead.
"""

import json
import re
import sys
from datetime import datetime

import anthropic
import requests
from bs4 import BeautifulSoup
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build

import config

# Google OAuth scope — read/write access to Sheets only
_SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

# Column headers for the manual-mode tracker tab (Sheet1).
# The automated hunter uses "Jobs Master" — this tab is for manual sessions.
_SHEET_HEADERS = [
    "Date Applied",
    "Job Title",
    "Company",
    "Location",
    "Remote?",
    "Salary (Listed)",
    "Fit Score",
    "Experience Required",
    "Flag",
    "Job URL",
    "Status",
    "Notes",
    "Cover Letter Snippet",
]


# ── Google Sheets ─────────────────────────────────────────────────────────────

def _get_sheets_service():
    """Build and return an authenticated Google Sheets API service object."""
    creds = Credentials.from_service_account_file(
        config.GOOGLE_CREDENTIALS_FILE, scopes=_SCOPES
    )
    return build("sheets", "v4", credentials=creds)


def _ensure_sheet_headers(service) -> None:
    """Write the header row to Sheet1 if it is currently empty."""
    result = service.spreadsheets().values().get(
        spreadsheetId=config.SPREADSHEET_ID,
        range="Sheet1!A1:M1",
    ).execute()

    if not result.get("values"):
        service.spreadsheets().values().update(
            spreadsheetId=config.SPREADSHEET_ID,
            range="Sheet1!A1",
            valueInputOption="RAW",
            body={"values": [_SHEET_HEADERS]},
        ).execute()
        print("✅ Created tracker headers in Google Sheet.")


def log_to_sheets(service, job_data: dict) -> None:
    """
    Append a single analyzed job to the Google Sheets tracker.

    Args:
        service:  Authenticated Sheets API service.
        job_data: Dict returned by analyze_job(), with a "url" key added.
    """
    row = [
        datetime.now().strftime("%Y-%m-%d"),
        job_data.get("title", ""),
        job_data.get("company", ""),
        job_data.get("location", ""),
        job_data.get("remote", ""),
        job_data.get("salary_listed", ""),
        job_data.get("fit_score", ""),
        job_data.get("experience_required", ""),
        job_data.get("flag", ""),
        job_data.get("url", ""),
        "Applied" if job_data.get("applied") else "Reviewing",
        job_data.get("notes", ""),
        job_data.get("cover_snippet", ""),
    ]

    service.spreadsheets().values().append(
        spreadsheetId=config.SPREADSHEET_ID,
        range="Sheet1!A1",
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body={"values": [row]},
    ).execute()

    print("✅ Logged to Google Sheets tracker.")


# ── Job Fetching ──────────────────────────────────────────────────────────────

def fetch_job_text(url: str) -> str:
    """
    Fetch a job listing page and return its cleaned plain text.

    Strips scripts, styles, nav, header, and footer elements before
    extracting text to reduce noise in the Claude prompt. Output is
    capped at 8,000 characters to stay within a reasonable context size.

    Args:
        url: Direct URL to a job listing page.

    Returns:
        Cleaned plain text of the page, or an empty string on failure.
    """
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
    }

    try:
        resp = requests.get(url, headers=headers, timeout=15)
        resp.raise_for_status()
    except requests.RequestException as exc:
        print(f"⚠️  Could not fetch URL: {exc}")
        print("   Tip: LinkedIn and Indeed block automated fetches — use 'paste' mode instead.\n")
        return ""

    soup = BeautifulSoup(resp.text, "html.parser")

    # Remove non-content elements
    for tag in soup(["script", "style", "nav", "header", "footer"]):
        tag.decompose()

    lines = [line.strip() for line in soup.get_text(separator="\n").splitlines() if line.strip()]
    return "\n".join(lines)[:8000]


# ── Claude AI Analysis ────────────────────────────────────────────────────────

# Full candidate profile injected into every analysis prompt.
_RESUME_SUMMARY = """
CANDIDATE: Garrett Walker
EMAIL: garrettwalkerdev@gmail.com | GITHUB: github.com/GWDev904 | LINKEDIN: linkedin.com/in/gwdev904

EDUCATION:
- B.S. Computer Science, Concordia University St. Paul (Expected Fall 2026)
- A.A., Florida State College at Jacksonville

TECHNICAL SKILLS:
- Languages:         Python, Java, JavaScript, SQL, Go (learning)
- Frameworks:        Django, React, Flask
- AI / LLM:          ChatGPT (GPT-4), Claude, Cursor AI, prompt engineering
                     (iterative design, chain-of-thought, context management)
- Dev Tools:         VS Code, Cursor, Git/GitHub, PowerShell, Jupyter Notebook
- Cloud / DevOps:    AWS (certified coursework), Docker, Railway, Linux fundamentals
- Data / Automation: pandas, NumPy, process automation, Excel (advanced)

PROJECTS:
- Cloud-Deployed Discord Bot              (Python, Railway, Discord.py)
- Peer-to-Peer Communication Platform     (Go — in active development)
- Job Application Automation Tool         (Python, Claude API, Google Sheets API, BeautifulSoup)

BACKGROUND:
- 5+ years technical recruiting (IT sector) — valuable for hiring-side insight, NOT a target career path
- eCommerce operations & process automation (500+ daily orders across 5 platforms)
- 10 years PC hardware building and optimization
- eSports stream coordination (OBS, A/V, live broadcasting)

CERTIFICATIONS (Udemy):
Python Bootcamp, Django Full Stack, Full-Stack Web Dev, JavaScript, React,
AWS Cloud Practitioner Track, Docker, Python for Data Science, Automate the Boring Stuff

SOFT SKILLS:
Leadership (managed 6 direct reports), cross-functional communication,
fast self-directed learning, genuinely coachable, no bad habits

PREFERENCES:
- Target roles:     Prompt Engineer, Software Engineer, Software Developer, Python Developer,
                    AI Engineer, LLM Engineer, Automation Engineer, Full Stack Developer,
                    Backend Developer, AI Tools Specialist, Junior AI Engineer, Vibe Coder
- NOT interested in: Recruiting, Staffing, HR, Talent Acquisition — flag these as SKIP
- Level:            Entry-level or Junior (0–5 years experience required)
- Salary:           Minimum $50,000/yr, ideally $60,000+, no upper cap
- Location:         Remote preferred; Jacksonville FL for in-person
- Relocation:       Only if company covers moving costs + first month's rent
- Work auth:        US Citizen, W2, no sponsorship needed
"""

_ANALYSIS_PROMPT_TEMPLATE = """
You are a job application assistant helping Garrett Walker evaluate software/AI engineering roles.

Garrett's profile:
{resume}

Job listing:
URL: {url}
---
{job_text}
---

Analyze this job and return ONLY a valid JSON object with exactly these fields
(no markdown, no explanation outside the JSON):
{{
  "title":                    "Job title",
  "company":                  "Company name",
  "location":                 "City, State or Remote",
  "remote":                   "Yes / No / Hybrid",
  "salary_listed":            "Salary range if shown, else 'Not listed'",
  "experience_required":      "e.g. '0-2 years' or 'Not specified'",
  "experience_years_max":     <integer, max years required — 0 if not specified>,
  "key_skills_required":      ["skill1", "skill2"],
  "garrett_matching_skills":  ["skill1", "skill2"],
  "garrett_missing_skills":   ["skill1", "skill2"],
  "fit_score":                <integer 0-100>,
  "fit_reasoning":            "2-3 sentence explanation of the score",
  "flag":                     "APPLY" | "REVIEW" | "SKIP",
  "flag_reason":              "One sentence explaining the flag",
  "salary_meets_minimum":     <true/false>,
  "exceeds_experience_cap":   <true/false — true if requires more than 5 years>,
  "relocation_required":      <true/false>,
  "notes":                    "Any other important notes for Garrett",
  "cover_snippet":            "2-3 sentence personalized cover letter opening for this specific role"
}}

Scoring guide:
  80-100 — Strong match, apply immediately
  60-79  — Good match, worth applying
  40-59  — Partial match, review carefully
  0-39   — Weak match, skip

Flag as SKIP if any of the following are true:
  - Role is recruiting / staffing / HR / talent acquisition (regardless of fit score)
  - Requires more than 5 years of experience
  - Salary is listed AND is below $50,000/yr
  - Requires relocation with no relocation assistance mentioned

Flag as APPLY if fit_score >= 60 and none of the above blockers apply.
Flag as REVIEW if borderline or soft concerns exist.
"""


def analyze_job(client: anthropic.Anthropic, url: str, job_text: str) -> dict:
    """
    Send a job listing to Claude for full analysis and return the parsed result.

    Args:
        client:   Authenticated Anthropic client.
        url:      URL of the job listing (included in the prompt for context).
        job_text: Plain text of the job description.

    Returns:
        Parsed JSON dict from Claude, or an empty dict if parsing fails.
    """
    prompt = _ANALYSIS_PROMPT_TEMPLATE.format(
        resume=_RESUME_SUMMARY,
        url=url,
        job_text=job_text or "[Job text could not be fetched — URL provided for reference only]",
    )

    message = client.messages.create(
        model="claude-opus-4-6",  # Use Opus for single-job deep analysis (more thorough than Haiku)
        max_tokens=1500,
        messages=[{"role": "user", "content": prompt}],
    )

    raw = message.content[0].text.strip()
    raw = re.sub(r"^```(?:json)?", "", raw).strip()
    raw = re.sub(r"```$",          "", raw).strip()

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        print("⚠️  Claude returned unexpected output. Raw response:")
        print(raw)
        return {}


# ── Pre-Fill Generator ────────────────────────────────────────────────────────

def generate_prefill(job_data: dict) -> dict:
    """
    Build a dict of standard answers for common job application form fields.

    The cover letter opening is pulled from the AI analysis so it's
    personalized to each specific role.

    Args:
        job_data: Analyzed job dict returned by analyze_job().

    Returns:
        Dict mapping field label to pre-filled answer string.
    """
    return {
        "Full Name":                    "Garrett Walker",
        "Email":                        "garrettwalkerdev@gmail.com",
        "Phone":                        "904-504-0334",
        "LinkedIn":                     "https://www.linkedin.com/in/gwdev904/",
        "GitHub":                       "https://github.com/GWDev904",
        "Location":                     "Jacksonville, FL",
        "Authorized to work in US":     "Yes",
        "Require sponsorship":          "No",
        "Employment type":              "W2 Full-Time",
        "Desired salary":               "$60,000 — open to discussion",
        "Years of experience":          "1-2 (projects + education)",
        "Highest education":            "B.S. Computer Science (Expected Fall 2026), Concordia University St. Paul",
        "Willing to relocate":          "Yes, if relocation assistance is provided",
        "Remote preference":            "Remote preferred; open to hybrid or in-person in Jacksonville, FL",
        "How did you hear about role":  "Automated job search tool I built using Python and the Claude API",
        "Cover letter opening":         job_data.get("cover_snippet", ""),
    }


# ── Display ───────────────────────────────────────────────────────────────────

def display_analysis(job_data: dict, prefill: dict) -> None:
    """
    Print a formatted analysis report and pre-fill answers to the terminal.

    Args:
        job_data: Analyzed job dict returned by analyze_job().
        prefill:  Pre-fill answers dict from generate_prefill().
    """
    flag_icons = {"APPLY": "🟢", "REVIEW": "🟡", "SKIP": "🔴"}
    flag       = job_data.get("flag", "REVIEW")
    icon       = flag_icons.get(flag, "⚪")

    print("\n" + "=" * 60)
    print(f"  {icon}  {flag} — Fit Score: {job_data.get('fit_score', '?')}/100")
    print("=" * 60)
    print(f"  Role:       {job_data.get('title', 'N/A')}")
    print(f"  Company:    {job_data.get('company', 'N/A')}")
    print(f"  Location:   {job_data.get('location', 'N/A')}  |  Remote: {job_data.get('remote', 'N/A')}")
    print(f"  Salary:     {job_data.get('salary_listed', 'Not listed')}")
    print(f"  Experience: {job_data.get('experience_required', 'N/A')}")

    if job_data.get("exceeds_experience_cap"):
        print("  ⚠️  WARNING: Requires more than 5 years — likely too senior")
    if not job_data.get("salary_meets_minimum", True):
        print("  ⚠️  WARNING: Listed salary may be below your $50k minimum")

    print(f"\n  WHY: {job_data.get('fit_reasoning', '')}")
    print(f"\n  ✅ Your matching skills: {', '.join(job_data.get('garrett_matching_skills', []))}")

    if job_data.get("garrett_missing_skills"):
        print(f"  ❌ Missing skills:       {', '.join(job_data.get('garrett_missing_skills', []))}")

    if job_data.get("notes"):
        print(f"\n  📝 Notes: {job_data.get('notes')}")

    print("\n" + "-" * 60)
    print("  PRE-FILL ANSWERS")
    print("-" * 60)
    for label, value in prefill.items():
        print(f"  {label:<35} {value}")

    print("\n" + "-" * 60)
    print("  COVER LETTER OPENING")
    print("-" * 60)
    print(f"  {job_data.get('cover_snippet', 'N/A')}")
    print("=" * 60 + "\n")


# ── Main Loop ─────────────────────────────────────────────────────────────────

def main() -> None:
    """
    Interactive loop — prompt for a job URL or pasted text, analyze, display, and log.

    Commands:
        <url>   — Fetch and analyze the job at this URL
        paste   — Manually enter job description text (use when URL fetching fails)
        quit    — Exit the program
    """
    print("\n" + "=" * 60)
    print("  🚀 Garrett Walker — Job Application Assistant (Manual Mode)")
    print("=" * 60)
    print("  Paste a job URL to analyze it, score it, and log it.")
    print("  Type 'paste' to enter job text manually.")
    print("  Type 'quit' to exit.\n")

    anthropic_client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)

    # Google Sheets is optional — the tool works without it, just won't log
    try:
        sheets_service = _get_sheets_service()
        _ensure_sheet_headers(sheets_service)
        sheets_enabled = True
    except Exception as exc:
        print(f"⚠️  Google Sheets unavailable: {exc}")
        print("   Analysis will still run — logging disabled. See SETUP.md to configure.\n")
        sheets_service = None
        sheets_enabled = False

    while True:
        user_input = input("🔗 Enter job URL (or 'paste' / 'quit'): ").strip()

        if user_input.lower() == "quit":
            print("Good luck out there, Garrett. 💪")
            sys.exit(0)

        url      = ""
        job_text = ""

        if user_input.lower() == "paste":
            # Manual text entry mode — for LinkedIn, Indeed, or any blocked site
            url = input("   Enter the job URL (for tracking purposes): ").strip()
            print("   Paste the job description below. Press Enter twice when done:")
            lines = []
            while True:
                line = input()
                if line == "" and lines and lines[-1] == "":
                    break
                lines.append(line)
            job_text = "\n".join(lines)

        elif user_input.startswith("http"):
            url = user_input
            print("⏳ Fetching job listing...")
            job_text = fetch_job_text(url)

            if not job_text:
                # Fetch failed — offer manual fallback
                if input("   Fetch failed. Paste job text manually? (y/n): ").strip().lower() == "y":
                    print("   Paste below, press Enter twice when done:")
                    lines = []
                    while True:
                        line = input()
                        if line == "" and lines and lines[-1] == "":
                            break
                        lines.append(line)
                    job_text = "\n".join(lines)

        else:
            print("⚠️  Doesn't look like a URL. Try again, or type 'paste'.\n")
            continue

        print("🤖 Analyzing with Claude AI...")
        job_data = analyze_job(anthropic_client, url, job_text)

        if not job_data:
            print("⚠️  Analysis failed. Try again or use 'paste' mode.\n")
            continue

        job_data["url"] = url
        prefill         = generate_prefill(job_data)

        display_analysis(job_data, prefill)

        # Offer to log to Google Sheets
        if input("Log this job to your tracker? (y/n): ").strip().lower() == "y":
            job_data["applied"] = False
            if sheets_enabled:
                try:
                    log_to_sheets(sheets_service, job_data)
                except Exception as exc:
                    print(f"⚠️  Sheet logging failed: {exc}")
            else:
                print("   (Google Sheets not configured — see SETUP.md)")

        # Offer to mark as applied
        if input("Mark as Applied? (y/n): ").strip().lower() == "y":
            job_data["applied"] = True
            if sheets_enabled:
                print("   (Tip: Update the Status column in your sheet to 'Applied')")

        print()


if __name__ == "__main__":
    main()
