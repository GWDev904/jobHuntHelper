# Job Application Assistant 🚀

An AI-powered job hunt automation tool built in Python. Scrapes multiple job boards, scores every listing against a candidate resume using Claude AI, and tracks everything in a live Google Sheets dashboard.

Built by [Garrett Walker](https://www.linkedin.com/in/gwdev904/) as a real-world portfolio project — and actually used to find employment.

---

## What It Does

- **Scrapes 7 job boards** simultaneously using public APIs and HTML parsing
- **Scores every listing** against the candidate's resume using Claude AI (0–100 fit score)
- **Flags each job** as `APPLY` / `REVIEW` / `SKIP` based on configurable criteria
- **Logs everything** to a Google Sheets tracker with 20 columns of data per listing
- **Deduplicates** results across boards using MD5 hashing
- **Audits** every site it touches — scraped boards and skipped boards (with reasons) are both logged
- **Generates** a personalized cover letter opening for every job it scores
- **Supports iterative search** with named, numbered parameter sets (0, 1, 2...) so you can always trace a listing back to the search that found it

---

## Architecture

```
job_app_assistant/
├── job_hunter.py       # Automated mode — scrape everything, score everything, log everything
├── job_assistant.py    # Manual mode — paste a single URL or job text and analyze it
├── job_scraper.py      # Multi-board scraper engine (used by job_hunter.py)
├── sheets_manager.py   # Google Sheets integration (used by both modes)
├── config.py           # Your API keys and settings (not committed — see .gitignore)
├── config.example.py   # Template showing the structure of config.py
├── requirements.txt    # Python dependencies
└── SETUP.md            # Step-by-step setup instructions (Google Cloud, API keys, etc.)
```

### Three Google Sheet Tabs

| Tab | Purpose |
|-----|---------|
| **Jobs Master** | Every job found — title, company, URL, fit score, flag, skills match, cover snippet, status |
| **Search Parameters** | Log of every parameter set run — keywords, location, sites searched, job counts, duplicate counts |
| **Site Audit** | Which boards were scraped, which were skipped and why, with manual review links |

---

## Supported Job Boards

### Auto-Scraped
| Board | Method | Block Risk |
|-------|--------|-----------|
| [RemoteOK](https://remoteok.com) | Public JSON API | Very Low |
| [We Work Remotely](https://weworkremotely.com) | Public RSS feeds | Very Low |
| [Jobicy](https://jobicy.com) | Public JSON API | Very Low |
| [Remotive](https://remotive.com) | Public JSON API | Very Low |
| [Indeed](https://indeed.com) | HTML scraping + rotating headers | Moderate |
| [Built In](https://builtin.com) | HTML scraping | Moderate |
| [Hacker News "Who is Hiring"](https://news.ycombinator.com) | Algolia API | None |

### Flagged for Manual Review (logged to Site Audit tab)
LinkedIn, Glassdoor, ZipRecruiter, Monster, CareerBuilder, Dice, SimplyHired

These sites use aggressive bot detection or require authentication. The Site Audit tab explains why each was skipped and provides a direct manual search URL.

---

## Tech Stack

- **Python 3.9+**
- **[Anthropic Claude API](https://docs.anthropic.com)** — job scoring and cover letter generation
- **[Google Sheets API v4](https://developers.google.com/sheets/api)** — live application tracker
- **[BeautifulSoup4](https://www.crummy.com/software/BeautifulSoup/)** + **lxml** — HTML parsing
- **[Requests](https://requests.readthedocs.io)** — HTTP with rotating User-Agent headers
- **google-api-python-client** + **google-auth** — Google service account authentication

---

## Quick Start

### 1. Clone the repo
```bash
git clone https://github.com/GWDev904/job-application-assistant.git
cd job-application-assistant
```

### 2. Install dependencies
```bash
pip install -r requirements.txt
```

### 3. Configure credentials
```bash
cp config.example.py config.py
# Edit config.py with your Anthropic API key and Google Sheets credentials
```

### 4. Google Cloud setup
See **[SETUP.md](SETUP.md)** for full step-by-step instructions on:
- Creating a Google Cloud project
- Enabling the Sheets API
- Creating a service account and downloading credentials
- Sharing your Google Sheet with the service account

### 5. Run
```bash
# Automated mode — scrape all boards, score everything, log to Sheets
python job_hunter.py

# Manual mode — analyze a specific job URL or pasted listing
python job_assistant.py
```

---

## How Scoring Works

Each job listing is scored by Claude against the candidate's full resume profile. The scoring considers:

- **Skill match** — how many required skills appear on the resume
- **Experience level** — roles requiring 5+ years are auto-flagged SKIP
- **Salary** — roles with listed salary below the minimum are flagged SKIP
- **Role type** — recruiting/HR/staffing roles are auto-filtered entirely
- **Location fit** — remote preference, local market, relocation policy

```
80-100 → 🟢 APPLY  — Strong match, apply now
60-79  → 🟢 APPLY  — Good match, worth applying
40-59  → 🟡 REVIEW — Partial match, review carefully
0-39   → 🔴 SKIP   — Weak match or hard blocker
```

---

## Search Parameter System

Every search run is assigned a numeric ID starting at `0`. When you continue or redefine search parameters, the ID increments (`1`, `2`, `3`...).

Each ID maps to a row in the **Search Parameters** tab, recording exactly what keywords, location, and filters were used. Every job in the **Jobs Master** tab includes the Parameter ID that found it — so you can always reproduce or audit any result.

---

## Rate Limiting

The scraper is tuned to be as fast as safely possible without triggering blocks:

| Board Type | Delay Between Requests |
|-----------|----------------------|
| APIs / RSS | 0.8 – 1.5 seconds (randomized) |
| HTML scraping | 1.5 – 3.0 seconds (randomized) |

User-Agent strings are rotated from a pool of three realistic browser headers on every request.

---

## Security Notes

- `config.py` and `credentials.json` are in `.gitignore` — **never commit these**
- Use `config.example.py` as a template to share the config structure without exposing keys
- If you accidentally commit a key, revoke it immediately in the Anthropic console and Google Cloud console

---

## License

MIT License — free to use, modify, and adapt.

---

*Built with Python and [Claude AI](https://claude.ai) (Anthropic) — developed with assistance via prompt engineering.*
