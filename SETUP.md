# 🚀 Job Application Assistant — Setup Guide

## Overview

This tool helps you find, score, and track job applications using:
- **Claude AI** (Anthropic) to analyze job listings and generate fit scores
- **Google Sheets** to track every job you look at in a live spreadsheet
- **Python + BeautifulSoup** to fetch job listing content from URLs

---

## Step 1 — Install Python Dependencies

Make sure you have Python 3.9+ installed, then run:

```bash
pip install -r requirements.txt
```

---

## Step 2 — Get Your Anthropic (Claude) API Key

1. Go to **https://console.anthropic.com/**
2. Sign up or log in
3. Click **"API Keys"** in the left sidebar
4. Click **"Create Key"**, give it a name like "job-assistant"
5. Copy the key (starts with `sk-ant-...`)
6. Open `config.py` and paste it as the value of `ANTHROPIC_API_KEY`

> ⚠️ Keep this key private. Never commit it to GitHub.

---

## Step 3 — Set Up Google Sheets API

This is the most involved step, but you only do it once. Follow these exactly:

### 3a — Create a Google Cloud Project

1. Go to **https://console.cloud.google.com/**
2. Click the project dropdown at the top → **"New Project"**
3. Name it something like `job-assistant` → Click **"Create"**
4. Make sure your new project is selected in the dropdown

### 3b — Enable the Google Sheets API

1. In the left sidebar, go to **APIs & Services → Library**
2. Search for **"Google Sheets API"**
3. Click it → Click **"Enable"**

### 3c — Create a Service Account

1. Go to **APIs & Services → Credentials**
2. Click **"+ Create Credentials"** → **"Service Account"**
3. Name it `job-assistant-sa` → Click **"Create and Continue"**
4. For role, select **"Editor"** → Click **"Continue"** → **"Done"**

### 3d — Download the Credentials JSON

1. On the Credentials page, click your new service account email
2. Go to the **"Keys"** tab
3. Click **"Add Key"** → **"Create new key"**
4. Choose **JSON** → Click **"Create"**
5. A file like `project-name-xxxxxxxx.json` will download
6. **Rename it to `credentials.json`**
7. **Move it into the same folder as `job_assistant.py`**

### 3e — Create Your Google Sheet

1. Go to **https://sheets.google.com**
2. Click **"+ Blank"** to create a new spreadsheet
3. Name it something like `Job Application Tracker`
4. Look at the URL — it will look like:
   ```
   https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms/edit
   ```
5. Copy the long ID between `/d/` and `/edit`
6. Open `config.py` and paste it as `SPREADSHEET_ID`

### 3f — Share the Sheet with Your Service Account

1. Open your `credentials.json` file in a text editor
2. Find the `"client_email"` field — it will look like:
   ```
   job-assistant-sa@your-project.iam.gserviceaccount.com
   ```
3. Copy that email address
4. Go to your Google Sheet
5. Click the **"Share"** button (top right)
6. Paste the service account email
7. Set permission to **"Editor"**
8. Uncheck "Notify people" → Click **"Share"**

---

## Step 4 — Configure config.py

Open `config.py` and fill in:

```python
ANTHROPIC_API_KEY = "sk-ant-your-actual-key-here"
GOOGLE_CREDENTIALS_FILE = "credentials.json"
SPREADSHEET_ID = "your-spreadsheet-id-here"
```

---

## Step 5 — Run the Assistant

```bash
python job_assistant.py
```

You'll see:

```
============================================================
  🚀 Garrett Walker — Job Application Assistant
============================================================
  Paste a job URL to analyze it, score it, and log it.
  Type 'quit' to exit.

🔗 Enter job URL (or 'paste' to enter text manually, 'quit' to exit):
```

---

## How to Use It

### Option A — Paste a URL directly
```
🔗 Enter job URL: https://www.indeed.com/viewjob?jk=abc123
```
The tool will try to fetch the job listing automatically. Works well on many company career pages and some job boards.

### Option B — Paste job text manually (recommended for LinkedIn/Indeed)
LinkedIn and Indeed actively block scrapers. For those:
1. Open the job listing in your browser
2. Select all the text on the page (Ctrl+A), copy it
3. At the prompt, type `paste`
4. Enter the URL for tracking purposes
5. Paste the job description text

### Reading the Output

```
============================================================
  🟢  APPLY — Fit Score: 82/100
============================================================
  Role:       Junior Python Developer
  Company:    Acme Corp
  Location:   Remote
  Salary:     $65,000 - $80,000
  Experience: 1-3 years
  
  WHY: Strong match on Python, AI tools, and automation skills...
  
  ✅ Your matching skills: Python, Django, Git, AWS, AI tools
  ❌ Missing skills: Kubernetes
============================================================
```

- **🟢 APPLY** — Fit score 60+, no blockers. Apply now.
- **🟡 REVIEW** — Borderline match or some concerns. Read carefully.
- **🔴 SKIP** — Requires 5+ years, low salary, or other hard blocker.

---

## Google Sheet Columns

| Column | Description |
|--------|-------------|
| Date Applied | When you ran the analysis |
| Job Title | Extracted job title |
| Company | Company name |
| Location | City/state or Remote |
| Remote? | Yes / No / Hybrid |
| Salary (Listed) | Listed salary range |
| Fit Score | 0-100 score from Claude |
| Experience Required | e.g. "1-3 years" |
| Flag | APPLY / SKIP / REVIEW |
| Job URL | Link back to the listing |
| Status | Applied / Reviewing / Rejected / Offer |
| Notes | Claude's notes on the role |
| Cover Letter Snippet | Personalized opener for that role |

> **Tip:** Update the "Status" column manually as applications progress — this becomes your live job hunt dashboard.

---

## Tips for Best Results

- **Company career pages** fetch best — use those URLs directly
- **Indeed**: Copy-paste the job description text using the `paste` option
- **LinkedIn**: Same — copy text from the listing, use `paste`
- Run the tool daily and batch 10-20 jobs at a time
- Check your Google Sheet weekly to follow up on applications
- Update the Status column — it'll help you spot patterns over time

---

## Project Structure

```
job_app_assistant/
├── job_assistant.py      # Main application
├── config.py             # Your API keys and settings
├── credentials.json      # Google service account key (you add this)
├── requirements.txt      # Python dependencies
└── SETUP.md              # This file
```

---

## Troubleshooting

**"Could not fetch URL"**
→ The site is blocking scrapers. Use the `paste` option instead.

**"Google Sheets not available"**
→ Check that `credentials.json` is in the same folder, the sheet is shared with your service account email, and `SPREADSHEET_ID` is correct in config.py.

**"Claude returned non-JSON"**
→ Rare. Try again — Claude occasionally has formatting issues. If it persists, the job text may be too short or garbled.

**API key errors**
→ Double-check your `ANTHROPIC_API_KEY` in config.py. Make sure there are no spaces or extra characters.

---

Built by Garrett Walker with Python + Claude AI (Anthropic) via Prompt Engineering.
