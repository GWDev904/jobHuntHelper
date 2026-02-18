"""
job_hunter.py
=============
Automated job hunt orchestrator for Garrett Walker's Job Application Assistant.

This is the main entry point for automated job discovery. Run this script to:
    1. Scrape all supported job boards for roles matching your criteria
    2. Score every new listing against your resume using Claude AI
    3. Log everything to your Google Sheets tracker
    4. Receive a summary and choose what to do next

At the end of each search run you are prompted with three options:
    1 — Done for now          → Print farewell message and exit
    2 — Continue Searching    → Re-run the same parameters (new param ID)
    3 — Redefine Parameters   → Interactively update keywords/location/salary
                                and start a new search

Search parameter sets are identified by a numeric ID starting at 0. Each run
increments the ID, which is stored in the Jobs Master sheet so you can always
trace a listing back to the search that found it.

Usage:
    python job_hunter.py

Dependencies:
    anthropic, requests, beautifulsoup4, lxml,
    google-api-python-client, google-auth
    (install via: pip install -r requirements.txt)
"""

import json
import re
import sys
import time
from datetime import datetime

import anthropic

import config
from job_scraper import BLOCKED_SITES, JobListing, run_scrape
from sheets_manager import (
    append_jobs,
    get_existing_urls,
    get_service,
    log_search_params,
    log_site_audit,
    setup_all_sheets,
)


# ── Default Search Parameters (Parameter ID: 0) ───────────────────────────────

# This is the baseline search Garrett runs every time.
# When the user chooses "Redefine Parameters", a copy of this dict is modified
# interactively and used for subsequent runs.
DEFAULT_PARAMS: dict = {
    "name": "Initial Tech/AI Search",
    "keywords": [
        "prompt engineer",
        "AI engineer",
        "python developer",
        "software engineer",
        "software developer",
        "LLM engineer",
        "AI developer",
        "automation engineer",
        "full stack developer",
        "backend developer",
        "AI tools developer",
        "machine learning engineer",
        "junior developer",
        "junior engineer",
    ],
    "location":        "Jacksonville, FL",
    "remote_filter":   "Both",
    "experience_cap":  5,           # Skip roles requiring more than this many years
    "salary_min":      50_000,      # Skip roles with listed salary below this
    "exclude_keywords": [           # Claude will SKIP any role matching these
        "recruiter", "staffing", "talent acquisition", "HR", "human resources",
    ],
}


# ── Candidate Profile ─────────────────────────────────────────────────────────

# Included verbatim in every Claude scoring prompt.
# Keep this up to date as your skills and preferences change.
_RESUME_SUMMARY = """
CANDIDATE: Garrett Walker
EMAIL: garrettwalkerdev@gmail.com | GITHUB: github.com/GWDev904 | LINKEDIN: linkedin.com/in/gwdev904

EDUCATION:
- B.S. Computer Science, Concordia University St. Paul (Expected Fall 2026)
- A.A., Florida State College at Jacksonville

TECHNICAL SKILLS:
- Languages:        Python, Java, JavaScript, SQL, Go (learning)
- Frameworks:       Django, React, Flask
- AI / LLM:         ChatGPT (GPT-4), Claude (Anthropic), Cursor AI, prompt engineering
- Dev Tools:        VS Code, Git/GitHub, PowerShell, Jupyter Notebook
- Cloud / DevOps:   AWS (certified coursework), Docker, Railway, Linux fundamentals
- Data / Automation: pandas, NumPy, process automation, Excel (advanced)

PROJECTS:
- Cloud-Deployed Discord Bot              (Python, Railway, Discord.py)
- Peer-to-Peer Communication Platform     (Go — in active development)
- Job Application Automation Tool         (Python, Claude API, Google Sheets API)

BACKGROUND:
- 5+ years technical recruiting (IT sector) — NOT a target career path, provides hiring-side insight
- eCommerce operations & process automation (500+ daily orders across 5 platforms)
- 10 years PC hardware building and optimization
- eSports stream coordination (OBS, A/V, live broadcasting)

CERTIFICATIONS (Udemy):
Python Bootcamp, Django Full Stack, Full-Stack Web Dev, JavaScript, React,
AWS Cloud Practitioner Track, Docker, Python for Data Science, Automate the Boring Stuff

PREFERENCES:
- Target roles:     Prompt Engineer, Software Engineer, Software Developer, Python Developer,
                    AI Engineer, LLM Engineer, Automation Engineer, Full Stack Developer,
                    Backend Developer, AI Tools Specialist, Junior AI Engineer, Vibe Coder
- NOT interested in: Recruiting, Staffing, HR, Talent Acquisition — auto-SKIP these
- Level:            Entry-level or Junior (0–5 years experience required)
- Salary:           Minimum $50,000/yr, ideally $60,000+, no upper cap
- Location:         Remote preferred; Jacksonville FL for in-person
- Relocation:       Only if company covers moving costs + first month's rent
- Work auth:        US Citizen, W2, no sponsorship needed
"""

# Template for the scoring prompt sent to Claude per job listing.
# Uses .format() — curly-brace fields are filled in by score_job().
_SCORE_PROMPT_TEMPLATE = """
You are scoring a job listing for Garrett Walker. Here is his profile:
{resume}

Job to evaluate:
Title:    {title}
Company:  {company}
Location: {location}
Remote:   {remote}
Salary:   {salary}
Source:   {source}
URL:      {url}

Respond ONLY with a valid JSON object (no markdown, no preamble):
{{
  "fit_score":                <integer 0-100>,
  "flag":                     "APPLY" | "REVIEW" | "SKIP",
  "flag_reason":              "one sentence explanation",
  "fit_reasoning":            "2-3 sentences on why this score",
  "experience_required":      "e.g. '0-2 years' or 'Not specified'",
  "experience_years_max":     <integer, 0 if not specified>,
  "exceeds_experience_cap":   <true/false>,
  "salary_meets_minimum":     <true/false>,
  "garrett_matching_skills":  ["skill1", "skill2"],
  "garrett_missing_skills":   ["skill1", "skill2"],
  "is_recruiting_role":       <true/false>,
  "cover_snippet":            "2-3 sentence personalized cover letter opener for this specific role",
  "notes":                    "anything else worth flagging"
}}

Scoring guide:
  80-100 — Strong match, apply immediately
  60-79  — Good match, worth applying
  40-59  — Partial match, review carefully
  0-39   — Weak match, skip

Flag as SKIP if any of the following are true:
  - Role is recruiting / staffing / HR / talent acquisition
  - Requires more than 5 years of experience
  - Salary is listed AND is below $50,000/yr
  - Requires relocation with no mention of relocation assistance

Flag as APPLY if fit_score >= 60 and none of the above blockers apply.
Flag as REVIEW if fit_score is 40-59 or there are soft concerns.
"""


# ── AI Scoring ────────────────────────────────────────────────────────────────

def score_job(client: anthropic.Anthropic, job: JobListing) -> dict:
    """
    Score a single job listing against Garrett's resume using Claude AI.

    Uses claude-haiku for speed and low cost on bulk runs. On any failure
    (network error, malformed JSON, API error) returns a safe fallback dict
    that flags the job as REVIEW so it isn't silently dropped.

    Args:
        client: Authenticated Anthropic client.
        job:    The JobListing to score.

    Returns:
        Dict containing all scoring fields defined in _SCORE_PROMPT_TEMPLATE.
    """
    prompt = _SCORE_PROMPT_TEMPLATE.format(
        resume=_RESUME_SUMMARY,
        title=job.title,
        company=job.company,
        location=job.location,
        remote=job.remote,
        salary=job.salary,
        source=job.source,
        url=job.url,
    )

    try:
        msg = client.messages.create(
            model="claude-haiku-4-5-20251001",  # Fast and cheap — ideal for bulk scoring
            max_tokens=800,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = msg.content[0].text.strip()
        # Strip markdown code fences that occasionally appear in model output
        raw = re.sub(r"^```(?:json)?", "", raw).strip()
        raw = re.sub(r"```$",          "", raw).strip()
        return json.loads(raw)

    except Exception as exc:
        # Return a safe fallback rather than crashing the batch
        return {
            "fit_score": 0,
            "flag": "REVIEW",
            "flag_reason": f"Auto-scoring failed: {exc}",
            "fit_reasoning": "Could not be scored automatically — please review manually.",
            "experience_required": "Unknown",
            "experience_years_max": 0,
            "exceeds_experience_cap": False,
            "salary_meets_minimum": True,
            "garrett_matching_skills": [],
            "garrett_missing_skills": [],
            "is_recruiting_role": False,
            "cover_snippet": "",
            "notes": f"Scoring error: {exc}",
        }


def score_batch(
    client: anthropic.Anthropic,
    jobs: list[JobListing],
    param_id: int,
) -> list[dict]:
    """
    Score a list of job listings and merge each score with its listing data.

    Recruiting roles (is_recruiting_role=True) are silently filtered out
    before logging — Garrett has no interest in these regardless of fit score.

    Args:
        client:   Authenticated Anthropic client.
        jobs:     New (un-scored) listings to process.
        param_id: ID of the current search parameter set.

    Returns:
        List of merged job dicts ready to be written to Google Sheets.
    """
    scored: list[dict] = []
    total = len(jobs)

    for i, job in enumerate(jobs, 1):
        print(f"   🤖 Scoring {i}/{total}: {job.title[:45]:<45} @ {job.company[:25]}...")
        analysis = score_job(client, job)

        # Filter out recruiting/HR roles — not interested, don't log them
        if analysis.get("is_recruiting_role"):
            continue

        scored.append({
            # Listing metadata
            "date_found":    job.date_found,
            "title":         job.title,
            "company":       job.company,
            "location":      job.location,
            "remote":        job.remote,
            "salary_listed": job.salary,
            "url":           job.url,
            "source":        job.source,
            "parameter_id":  str(param_id),
            "is_duplicate":  getattr(job, "is_duplicate", False),
            "duplicate_of":  getattr(job, "duplicate_of", ""),
            # AI analysis results (merged from the scoring dict)
            **analysis,
        })

        # Brief pause between Claude calls to stay within rate limits
        time.sleep(0.3)

    return scored


# ── Interactive Parameter Redefinition ────────────────────────────────────────

def redefine_parameters(current_params: dict) -> dict:
    """
    Interactively prompt the user to modify search parameters.

    Supports replacing keywords entirely, adding to the existing list,
    removing specific keywords, and updating location/salary/experience cap.
    All fields are optional — pressing Enter keeps the current value.

    Args:
        current_params: The parameter dict currently in use.

    Returns:
        A new parameter dict reflecting the user's changes.
    """
    print("\n" + "=" * 60)
    print("  🔧 Redefine Search Parameters")
    print("=" * 60)
    print(f"  Current keywords ({len(current_params['keywords'])}): "
          f"{', '.join(current_params['keywords'][:5])}{'...' if len(current_params['keywords']) > 5 else ''}")
    print(f"  Current location:     {current_params['location']}")
    print(f"  Current salary min:   ${current_params['salary_min']:,}")
    print(f"  Current exp cap:      {current_params['experience_cap']} years")
    print()

    new_params = dict(current_params)

    # Replace entire keyword list
    kw_input = input(
        "  Replace ALL keywords (comma-separated), or press Enter to keep current:\n  > "
    ).strip()
    if kw_input:
        new_params["keywords"] = [k.strip() for k in kw_input.split(",") if k.strip()]

    # Append additional keywords
    add_kw = input(
        "  Add keywords to the existing list (comma-separated), or Enter to skip:\n  > "
    ).strip()
    if add_kw:
        additions = [k.strip() for k in add_kw.split(",") if k.strip()]
        new_params["keywords"] = list(set(new_params["keywords"] + additions))

    # Remove specific keywords
    rm_kw = input(
        "  Remove keywords (comma-separated), or Enter to skip:\n  > "
    ).strip()
    if rm_kw:
        removals = {k.strip().lower() for k in rm_kw.split(",")}
        new_params["keywords"] = [
            k for k in new_params["keywords"] if k.lower() not in removals
        ]

    # Location
    loc_input = input(f"  Location [{current_params['location']}] — Enter to keep: ").strip()
    if loc_input:
        new_params["location"] = loc_input

    # Salary minimum
    sal_input = input(
        f"  Minimum salary [${current_params['salary_min']:,}] — Enter to keep: "
    ).strip()
    if sal_input:
        try:
            new_params["salary_min"] = int(sal_input.replace("$", "").replace(",", ""))
        except ValueError:
            print("  ⚠️  Invalid number — keeping current salary minimum.")

    # Experience cap
    exp_input = input(
        f"  Max years of experience [{current_params['experience_cap']}] — Enter to keep: "
    ).strip()
    if exp_input:
        try:
            new_params["experience_cap"] = int(exp_input)
        except ValueError:
            print("  ⚠️  Invalid number — keeping current experience cap.")

    # Name this parameter set (shown in Search Parameters sheet)
    name_input = input("  Name this parameter set (e.g. 'AI Focus Expanded'): ").strip()
    new_params["name"] = name_input or "Custom Search"

    print(
        f"\n  ✅ Updated: {len(new_params['keywords'])} keywords | "
        f"location: {new_params['location']} | "
        f"salary min: ${new_params['salary_min']:,}"
    )
    return new_params


# ── End-of-Search Prompt ──────────────────────────────────────────────────────

def _end_of_search_prompt() -> str:
    """
    Display the post-search decision prompt and return the user's validated choice.

    Returns:
        "1" — Done for now
        "2" — Continue with same parameters
        "3" — Redefine parameters and search again
    """
    print("\n" + "=" * 60)
    print("  🏁 Search Complete")
    print("=" * 60)
    print("""
  Would you like me to search for any new job postings matching
  our preestablished criteria, redefine the parameters and keep
  searching, or are you done for now?

  1 — Done for now
  2 — Continue Searching based on established Parameters
  3 — Redefine Parameters and Search New
""")
    while True:
        choice = input("  Your choice (1 / 2 / 3): ").strip()
        if choice in ("1", "2", "3"):
            return choice
        print("  Please enter 1, 2, or 3.")


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    """
    Main loop — orchestrates scraping, scoring, logging, and the session prompt.

    Each iteration of the while loop represents one complete search run.
    The loop continues until the user chooses "Done for now" (option 1).
    """
    print("\n" + "=" * 60)
    print("  🚀 Garrett Walker — Automated Job Hunter")
    print("=" * 60)
    print(f"  Started: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n")

    # ── Initialize clients ────────────────────────────────────────────────────
    anthropic_client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)

    try:
        sheets = get_service()
        setup_all_sheets(sheets)
    except Exception as exc:
        print(f"❌ Google Sheets connection failed: {exc}")
        print("   Check your credentials.json and SPREADSHEET_ID in config.py")
        sys.exit(1)

    param_id       = 0
    current_params = DEFAULT_PARAMS.copy()

    # ── Search loop ───────────────────────────────────────────────────────────
    while True:
        kw_preview = ", ".join(current_params["keywords"][:6])
        kw_suffix  = "..." if len(current_params["keywords"]) > 6 else ""

        print(f"\n📋 Parameter Set ID: {param_id} — '{current_params['name']}'")
        print(f"   Keywords ({len(current_params['keywords'])}): {kw_preview}{kw_suffix}")
        print(f"   Location:  {current_params['location']} + Remote")
        print(f"   Salary:   ≥${current_params['salary_min']:,}  |  Experience: ≤{current_params['experience_cap']} yrs\n")

        # Step 1 — Scrape all boards
        print("🌐 Scraping job boards...")
        jobs, scrape_stats = run_scrape(current_params)
        print(
            f"\n   📦 Total raw results: {scrape_stats['total_raw']}"
            f" | Duplicates flagged: {scrape_stats['duplicates']}"
        )

        # Step 2 — Filter out jobs already in the sheet
        existing_urls = get_existing_urls(sheets)
        new_jobs      = [j for j in jobs if j.url not in existing_urls]
        print(f"   🆕 New (not yet tracked): {len(new_jobs)}")

        # Step 3 — Score new jobs with Claude
        if new_jobs:
            print(f"\n🤖 Scoring {len(new_jobs)} jobs with Claude AI...")
            scored_jobs = score_batch(anthropic_client, new_jobs, param_id)
            print(f"   ✅ {len(scored_jobs)} jobs scored (recruiting roles filtered out)")

            # Step 4 — Write to Google Sheets
            append_jobs(sheets, scored_jobs)
        else:
            print("   ℹ️  No new jobs — all results already in tracker.")
            scored_jobs = []

        # Step 5 — Log search parameters and site audit
        log_search_params(sheets, param_id, current_params, scrape_stats)
        log_site_audit(sheets, scrape_stats["sources"], BLOCKED_SITES)

        # Step 6 — Print run summary
        apply_count  = sum(1 for j in scored_jobs if j.get("flag") == "APPLY")
        review_count = sum(1 for j in scored_jobs if j.get("flag") == "REVIEW")
        skip_count   = sum(1 for j in scored_jobs if j.get("flag") == "SKIP")

        print(f"""
╔══════════════════════════════════════════════════╗
  Search Summary — Parameter Set {param_id}
  ────────────────────────────────────────────────
  Jobs found this run:    {len(new_jobs)}
  Jobs scored:            {len(scored_jobs)}
  🟢 APPLY:               {apply_count}
  🟡 REVIEW:              {review_count}
  🔴 SKIP:                {skip_count}
  Duplicates flagged:     {scrape_stats['duplicates']}
  ────────────────────────────────────────────────
  Open your Google Sheet to review and start applying!
╚══════════════════════════════════════════════════╝""")

        # Step 7 — Prompt for next action
        choice = _end_of_search_prompt()

        if choice == "1":
            print("\n  ✅ All done! Good luck out there, Garrett. Go get that job. 💪")
            print(f"  Tracker: https://docs.google.com/spreadsheets/d/{config.SPREADSHEET_ID}\n")
            sys.exit(0)

        elif choice == "2":
            param_id += 1
            print(f"\n  🔄 Re-running same parameters (now ID: {param_id})...")
            # current_params unchanged — only the ID increments

        elif choice == "3":
            param_id      += 1
            current_params = redefine_parameters(current_params)
            print(f"\n  🔄 Starting new search with Parameter ID: {param_id}...")


if __name__ == "__main__":
    main()
