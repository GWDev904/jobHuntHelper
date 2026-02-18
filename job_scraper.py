"""
job_scraper.py
==============
Multi-board job scraper for the Garrett Walker Job Application Assistant.

Responsibilities:
    - Define the JobListing dataclass used across the entire project
    - Scrape every supported job board using public APIs and HTML parsing
    - Rotate request headers and apply smart rate limiting to avoid blocks
    - Deduplicate results across boards using an MD5 hash of title + company
    - Maintain a BLOCKED_SITES registry of boards that cannot be safely
      automated, so the Site Audit sheet can flag them for manual review

Supported Boards (auto-scraped):
    RemoteOK          — public JSON API
    We Work Remotely  — public RSS feeds
    Jobicy            — public JSON API
    Remotive          — public JSON API
    Indeed            — HTML scraping with rotating headers
    Built In          — HTML scraping with rotating headers
    HackerNews        — "Who is Hiring" thread via Algolia API

Blocked Boards (logged to Site Audit sheet for manual review):
    LinkedIn, Glassdoor, ZipRecruiter, Monster, CareerBuilder, Dice, SimplyHired

Usage:
    This module is not run directly. Import run_scrape() from job_hunter.py.

        from job_scraper import run_scrape, BLOCKED_SITES
        jobs, stats = run_scrape(params)
"""

import hashlib
import random
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

import requests
from bs4 import BeautifulSoup


# ── Data Model ────────────────────────────────────────────────────────────────

@dataclass
class JobListing:
    """
    Represents a single job listing returned from any scraper.

    Attributes:
        title:        Job title as listed on the board.
        company:      Employer name.
        location:     City/state string, or "Remote".
        url:          Direct link to the job posting.
        source:       Name of the job board (e.g. "RemoteOK").
        salary:       Salary string if listed, otherwise "Not listed".
        remote:       "Yes", "No", "Hybrid", or "Unknown".
        date_found:   Timestamp set automatically on instantiation.
        dedup_hash:   MD5 of (title + company) used for cross-board deduplication.
        is_duplicate: Set by run_scrape() — True if another board already returned this role.
        duplicate_of: Human-readable string describing the first occurrence.
    """
    title: str
    company: str
    location: str
    url: str
    source: str
    salary: str = "Not listed"
    remote: str = "Unknown"
    date_found: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M"))
    dedup_hash: str = field(default="")
    is_duplicate: bool = field(default=False)
    duplicate_of: str = field(default="")

    def __post_init__(self) -> None:
        """Compute the deduplication hash after the dataclass is initialized."""
        key = f"{self.title.lower().strip()}{self.company.lower().strip()}"
        self.dedup_hash = hashlib.md5(key.encode()).hexdigest()


# ── Board Registry ────────────────────────────────────────────────────────────

# Job boards we cannot safely automate, logged to the Site Audit sheet.
# Format: { "Site Name": "Reason we skip it + manual review URL" }
BLOCKED_SITES: dict[str, str] = {
    "LinkedIn":      "Requires login for full listings; aggressive bot detection (Cloudflare + "
                     "fingerprinting); ToS explicitly prohibits scraping. Visit manually: linkedin.com/jobs",
    "Glassdoor":     "Heavy Cloudflare protection + login wall for full listings. "
                     "Visit manually: glassdoor.com/Job",
    "ZipRecruiter":  "Cloudflare protection + requires account for apply links. "
                     "Visit manually: ziprecruiter.com",
    "Monster":       "Heavy JS rendering (requires headless browser); ToS prohibits automated access. "
                     "Visit manually: monster.com",
    "CareerBuilder": "Aggressive bot detection + CAPTCHA triggers. Visit manually: careerbuilder.com",
    "Dice":          "Requires login for contact info; bot detection on search. "
                     "Visit manually: dice.com",
    "SimplyHired":   "Owned by Indeed — redirects most listings; bot detection. "
                     "Visit manually: simplyhired.com",
}

# Rate-limit profiles: (min_seconds, max_seconds) between HTTP requests.
# Tuned to be as fast as safely possible without triggering rate limits.
_RATE_PROFILES: dict[str, tuple[float, float]] = {
    "fast":   (0.8, 1.5),   # APIs and RSS — very low block risk
    "medium": (1.5, 3.0),   # Light HTML scraping — moderate risk
    "slow":   (3.0, 6.0),   # Reserved for heavy scraping (not currently used)
}

# Pool of realistic browser User-Agent strings rotated per request.
_HEADERS_POOL: list[dict[str, str]] = [
    {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept":          "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "Connection":      "keep-alive",
    },
    {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36"
        ),
        "Accept":          "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
        "Connection":      "keep-alive",
    },
    {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/118.0.0.0 Safari/537.36"
        ),
        "Accept":          "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Connection":      "keep-alive",
    },
]


# ── HTTP Helpers ──────────────────────────────────────────────────────────────

def _smart_delay(profile: str = "fast") -> None:
    """Sleep for a randomized duration using the given rate-limit profile."""
    lo, hi = _RATE_PROFILES[profile]
    time.sleep(random.uniform(lo, hi))


def _random_headers() -> dict[str, str]:
    """Return a randomly selected browser header dict from the pool."""
    return random.choice(_HEADERS_POOL)


def _safe_get(url: str, timeout: int = 12) -> Optional[requests.Response]:
    """
    Perform a GET request with a rotating User-Agent and graceful error handling.

    Returns the Response on HTTP 200, or None on a block response (403/429/503)
    or any network exception. All callers treat None as 'source unavailable'.
    """
    try:
        resp = requests.get(url, headers=_random_headers(), timeout=timeout)
        if resp.status_code == 200:
            return resp
        if resp.status_code in (403, 429, 503):
            print(f"   ⚠️  Blocked (HTTP {resp.status_code}): {url[:70]}...")
        return None
    except requests.RequestException:
        return None


# ── Individual Board Scrapers ─────────────────────────────────────────────────

def _scrape_remoteok(keywords: list[str]) -> list[JobListing]:
    """
    Scrape RemoteOK via their public JSON API (remoteok.com/api).

    Returns all current listings and filters client-side by keyword match
    across title, tags, and description. The first element of the API response
    is a legal/attribution notice and is skipped.

    Block risk: very low (official public API, single request).
    """
    jobs: list[JobListing] = []
    print("  🔍 RemoteOK...")

    try:
        resp = requests.get(
            "https://remoteok.com/api",
            headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
            timeout=15,
        )
        if resp.status_code != 200:
            print("     ⚠️  RemoteOK API unavailable")
            return jobs

        kw_lower = [kw.lower() for kw in keywords]

        for item in resp.json():
            if not isinstance(item, dict) or not item.get("position"):
                continue  # Skip the attribution notice and malformed entries

            title   = item.get("position", "")
            company = item.get("company", "")
            tags    = " ".join(item.get("tags", [])).lower()
            desc    = item.get("description", "").lower()

            if not any(kw in f"{title} {tags} {desc}".lower() for kw in kw_lower):
                continue

            # Build a human-readable salary string from the API's numeric fields
            salary = "Not listed"
            if item.get("salary_min") and item.get("salary_max"):
                salary = f"${item['salary_min']:,} - ${item['salary_max']:,}"
            elif item.get("salary_min"):
                salary = f"${item['salary_min']:,}+"

            job_url = item.get("url") or f"https://remoteok.com/remote-jobs/{item.get('id', '')}"

            jobs.append(JobListing(
                title=title, company=company, location="Remote",
                url=job_url, source="RemoteOK", salary=salary, remote="Yes",
            ))

        _smart_delay("fast")
        print(f"     ✅ {len(jobs)} jobs found")

    except Exception as exc:
        print(f"     ⚠️  RemoteOK error: {exc}")

    return jobs


def _scrape_weworkremotely(keywords: list[str]) -> list[JobListing]:
    """
    Scrape We Work Remotely via their public RSS feeds.

    Queries four tech-relevant category feeds. WWR titles are commonly
    formatted as "Company: Job Title" — we split on ": " to separate them.
    URL extraction handles both plain-text and CDATA link formats.

    Block risk: very low (official public RSS feeds).
    """
    jobs: list[JobListing] = []
    print("  🔍 We Work Remotely...")

    feeds: list[tuple[str, str]] = [
        ("https://weworkremotely.com/categories/remote-programming-jobs.rss",        "Programming"),
        ("https://weworkremotely.com/categories/remote-devops-sysadmin-jobs.rss",    "DevOps"),
        ("https://weworkremotely.com/categories/remote-full-stack-programming-jobs.rss", "Full Stack"),
        ("https://weworkremotely.com/remote-jobs.rss",                                "All"),
    ]

    kw_lower:  list[str] = [kw.lower() for kw in keywords]
    seen_urls: set[str]  = set()

    for feed_url, category in feeds:
        try:
            resp = _safe_get(feed_url)
            if not resp:
                continue

            for item in BeautifulSoup(resp.content, "xml").find_all("item"):
                title_tag   = item.find("title")
                link_tag    = item.find("url") or item.find("link")
                region_tag  = item.find("region")
                company_tag = item.find("company")
                desc_tag    = item.find("description")

                raw_title = title_tag.get_text(strip=True) if title_tag else ""

                # "Company: Job Title" splitting
                if ": " in raw_title:
                    company, title = (s.strip() for s in raw_title.split(": ", 1))
                else:
                    title   = raw_title
                    company = company_tag.get_text(strip=True) if company_tag else "Unknown"

                # Extract the first valid URL from the link tag
                match = re.search(r"https?://[^\s<>\"]+", str(link_tag or ""))
                link  = match.group(0) if match else ""

                if not link or link in seen_urls:
                    continue

                desc = desc_tag.get_text(strip=True).lower() if desc_tag else ""
                if not any(kw in f"{title} {desc}".lower() for kw in kw_lower):
                    continue

                seen_urls.add(link)
                location = region_tag.get_text(strip=True) if region_tag else "Remote"

                jobs.append(JobListing(
                    title=title, company=company, location=location or "Remote",
                    url=link, source="We Work Remotely", remote="Yes",
                ))

            _smart_delay("fast")

        except Exception as exc:
            print(f"     ⚠️  WWR feed error ({category}): {exc}")

    print(f"     ✅ {len(jobs)} jobs found")
    return jobs


def _scrape_jobicy(keywords: list[str]) -> list[JobListing]:
    """
    Scrape Jobicy via their public REST API (jobicy.com/api/v2).

    Issues one request per keyword (capped at 6) to maximize coverage.
    Jobicy's API is free for personal use and explicitly supports tag queries.

    Block risk: very low (official public API).
    """
    jobs: list[JobListing] = []
    print("  🔍 Jobicy...")

    try:
        for kw in keywords[:6]:
            resp = _safe_get(
                f"https://jobicy.com/api/v2/remote-jobs?count=50&tag={requests.utils.quote(kw)}"
            )
            if not resp:
                continue

            for item in resp.json().get("jobs", []):
                salary_raw = item.get("annualSalaryMin")
                jobs.append(JobListing(
                    title=item.get("jobTitle", ""),
                    company=item.get("companyName", ""),
                    location=item.get("jobGeo", "Remote"),
                    url=item.get("url", ""),
                    source="Jobicy",
                    salary=str(salary_raw) if salary_raw else "Not listed",
                    remote="Yes",
                ))

            _smart_delay("fast")

        print(f"     ✅ {len(jobs)} jobs found")

    except Exception as exc:
        print(f"     ⚠️  Jobicy error: {exc}")

    return jobs


def _scrape_remotive(keywords: list[str]) -> list[JobListing]:
    """
    Scrape Remotive via their public REST API (remotive.com/api).

    Queries four software-relevant categories and filters client-side.
    The API is free, documented, and explicitly allows third-party consumption.

    Block risk: very low (official public API).
    """
    jobs: list[JobListing] = []
    print("  🔍 Remotive...")

    kw_lower = [kw.lower() for kw in keywords]

    try:
        for cat in ["software-dev", "devops-sysadmin", "data", "product"]:
            resp = _safe_get(f"https://remotive.com/api/remote-jobs?category={cat}&limit=100")
            if not resp:
                continue

            for item in resp.json().get("jobs", []):
                title    = item.get("title", "")
                tags     = " ".join(item.get("tags", [])).lower()

                if not any(kw in f"{title} {tags}".lower() for kw in kw_lower):
                    continue

                jobs.append(JobListing(
                    title=title,
                    company=item.get("company_name", ""),
                    location=item.get("candidate_required_location", "Remote"),
                    url=item.get("url", ""),
                    source="Remotive",
                    salary=item.get("salary") or "Not listed",
                    remote="Yes",
                ))

            _smart_delay("fast")

        print(f"     ✅ {len(jobs)} jobs found")

    except Exception as exc:
        print(f"     ⚠️  Remotive error: {exc}")

    return jobs


def _scrape_indeed(keywords: list[str], location: str = "Jacksonville, FL", max_pages: int = 5) -> list[JobListing]:
    """
    Scrape Indeed search results via HTML parsing.

    Runs two search configurations:
        1. Remote jobs nationwide  (remotejobs=1)
        2. In-person jobs at the target location

    Indeed actively monitors for automated traffic. We use rotating headers
    and medium delays to stay under the radar. If a request returns a block
    response, pagination stops immediately for that config rather than retrying.
    Only listings from the past 14 days are returned (fromage=14).

    Block risk: moderate — may occasionally return 0 results on some runs.
    """
    jobs: list[JobListing] = []
    print("  🔍 Indeed (remote + local)...")

    query = " OR ".join(keywords[:4])  # First 4 keywords joined with OR for broad coverage

    search_configs = [
        {"q": query, "remotejobs": "1", "l": ""},       # Remote anywhere
        {"q": query, "remotejobs": "0", "l": location},  # In-person local
    ]

    seen_urls: set[str] = set()

    for cfg in search_configs:
        for page in range(max_pages):
            params = {
                "q":       cfg["q"],
                "l":       cfg["l"],
                "start":   str(page * 10),
                "fromage": "14",
            }
            if cfg.get("remotejobs"):
                params["remotejobs"] = "1"

            url  = "https://www.indeed.com/jobs?" + "&".join(
                f"{k}={requests.utils.quote(str(v))}" for k, v in params.items()
            )
            resp = _safe_get(url)

            if not resp:
                print(f"     ⚠️  Indeed blocked on page {page + 1} — stopping this config")
                break

            soup  = BeautifulSoup(resp.text, "html.parser")
            cards = (
                soup.find_all("div", class_=re.compile(r"job_seen_beacon|jobsearch-ResultsList"))
                or soup.find_all("li", class_=re.compile(r"css-"))
            )

            found_on_page = 0
            for card in cards:
                try:
                    title_el   = (
                        card.find("h2", class_=re.compile(r"jobTitle"))
                        or card.find("a", {"data-jk": True})
                    )
                    company_el = card.find("span", class_=re.compile(r"companyName|company"))
                    loc_el     = card.find("div",  class_=re.compile(r"companyLocation"))
                    salary_el  = card.find("div",  class_=re.compile(r"salary|metadata"))
                    jk_el      = card.find("a", {"data-jk": True})

                    if not title_el or not jk_el or not jk_el.get("data-jk"):
                        continue

                    job_url = f"https://www.indeed.com/viewjob?jk={jk_el['data-jk']}"
                    if job_url in seen_urls:
                        continue

                    seen_urls.add(job_url)
                    loc       = loc_el.get_text(strip=True) if loc_el else (cfg["l"] or "Remote")
                    is_remote = "Yes" if ("remote" in loc.lower() or cfg.get("remotejobs")) else "No"

                    jobs.append(JobListing(
                        title=title_el.get_text(strip=True),
                        company=company_el.get_text(strip=True) if company_el else "Unknown",
                        location=loc,
                        url=job_url,
                        source="Indeed",
                        salary=salary_el.get_text(strip=True) if salary_el else "Not listed",
                        remote=is_remote,
                    ))
                    found_on_page += 1

                except Exception:
                    continue  # Skip malformed cards silently

            if found_on_page == 0:
                break  # No more results for this config

            _smart_delay("medium")

    print(f"     ✅ {len(jobs)} jobs found")
    return jobs


def _scrape_builtin(keywords: list[str]) -> list[JobListing]:
    """
    Scrape Built In (builtin.com), a tech-focused job board.

    Issues one search per keyword (capped at 4) with the remote filter enabled.
    Built In's card HTML structure changes periodically — if no cards are
    found for a keyword the scraper moves on silently.

    Block risk: moderate.
    """
    jobs: list[JobListing] = []
    print("  🔍 Built In...")

    seen_urls: set[str] = set()

    try:
        for kw in keywords[:4]:
            resp = _safe_get(
                f"https://builtin.com/jobs?search={requests.utils.quote(kw)}&remote=true"
            )
            if not resp:
                continue

            soup  = BeautifulSoup(resp.text, "html.parser")
            cards = soup.find_all("div", class_=re.compile(r"job-card|JobCard|job_card"))

            for card in cards:
                title_el   = card.find(["h2", "h3", "a"], class_=re.compile(r"title|job-title"))
                company_el = card.find(class_=re.compile(r"company"))
                link_el    = card.find("a", href=True)

                if not title_el or not link_el:
                    continue

                href    = link_el["href"]
                job_url = f"https://builtin.com{href}" if href.startswith("/") else href

                if not job_url or job_url in seen_urls:
                    continue

                seen_urls.add(job_url)
                jobs.append(JobListing(
                    title=title_el.get_text(strip=True),
                    company=company_el.get_text(strip=True) if company_el else "Unknown",
                    location="Remote",
                    url=job_url,
                    source="Built In",
                    remote="Yes",
                ))

            _smart_delay("medium")

        print(f"     ✅ {len(jobs)} jobs found")

    except Exception as exc:
        print(f"     ⚠️  Built In error: {exc}")

    return jobs


def _scrape_hackernews_hiring(keywords: list[str]) -> list[JobListing]:
    """
    Scrape the Hacker News "Ask HN: Who is Hiring?" monthly thread.

    Uses the Algolia HN search API (public, no auth required) to:
        1. Find the most recent "Who is Hiring" story ID.
        2. Fetch up to 100 top-level comments from that story.
        3. Keyword-filter comments and return matching ones as listings.

    Each result links directly to the HN comment. The first plain-text line
    of a comment is treated as the company name; any line in the first 4
    that contains a target keyword is used as the job title.

    This source often contains strong junior/AI/remote roles from startups
    that don't post on traditional boards.

    Block risk: none (official public API, two requests total).
    """
    jobs: list[JobListing] = []
    print("  🔍 Hacker News 'Who is Hiring'...")

    try:
        # Step 1 — Find the latest "Who is Hiring" thread
        search_resp = _safe_get(
            "https://hn.algolia.com/api/v1/search"
            "?query=Ask+HN+Who+is+Hiring&tags=story,author_whoishiring&hitsPerPage=1"
        )
        if not search_resp:
            return jobs

        hits = search_resp.json().get("hits", [])
        if not hits:
            return jobs

        thread_id = hits[0].get("objectID")
        if not thread_id:
            return jobs

        # Step 2 — Fetch top-level comments from that thread
        comments_resp = _safe_get(
            f"https://hn.algolia.com/api/v1/search"
            f"?tags=comment,story_{thread_id}&hitsPerPage=100"
        )
        if not comments_resp:
            return jobs

        kw_lower = [kw.lower() for kw in keywords]

        for comment in comments_resp.json().get("hits", []):
            text = comment.get("comment_text", "")
            if not text or not any(kw in text.lower() for kw in kw_lower):
                continue

            # Parse plain text from the HTML comment body
            lines   = [ln.strip() for ln in BeautifulSoup(text, "html.parser").get_text().splitlines() if ln.strip()]
            company = lines[0][:60] if lines else "HN Poster"

            # Use the first line that contains a keyword as a title hint
            title = "See posting"
            for line in lines[1:4]:
                if any(kw in line.lower() for kw in kw_lower):
                    title = line[:80]
                    break

            jobs.append(JobListing(
                title=title,
                company=company,
                location="See posting (likely Remote)",
                url=f"https://news.ycombinator.com/item?id={comment.get('objectID', thread_id)}",
                source="HackerNews Who's Hiring",
                remote="Unknown",
            ))

        _smart_delay("fast")
        print(f"     ✅ {len(jobs)} relevant postings found")

    except Exception as exc:
        print(f"     ⚠️  HN error: {exc}")

    return jobs


# ── Master Scrape Orchestrator ────────────────────────────────────────────────

def run_scrape(params: dict) -> tuple[list[JobListing], dict]:
    """
    Run all scrapers and return deduplicated results with per-source statistics.

    Executes every scraper in the registry, collects raw results, then performs
    a single O(n) deduplication pass using each listing's dedup_hash. Duplicates
    are kept in the output list but marked is_duplicate=True so they can be
    flagged in the Google Sheet rather than silently dropped.

    Args:
        params: A dict with the following expected keys:
            keywords (list[str]): Terms to match against job listings.
            location (str):       City/state for in-person searches.

    Returns:
        tuple:
            list[JobListing]: All results, including flagged duplicates.
            dict: Run statistics with keys:
                "sources"    — dict[str, int]: job count per board.
                "total_raw"  — int: total listings before dedup marking.
                "duplicates" — int: number of listings flagged as duplicates.
    """
    keywords: list[str] = params.get("keywords", [])
    location: str       = params.get("location", "Jacksonville, FL")

    all_jobs: list[JobListing] = []
    stats: dict = {"sources": {}, "total_raw": 0, "duplicates": 0}

    # Registry of all active scrapers.
    # To add a new board: implement a _scrape_<name>() function above,
    # then add a single entry here — no other changes needed.
    scraper_registry = [
        ("RemoteOK",                lambda: _scrape_remoteok(keywords)),
        ("We Work Remotely",        lambda: _scrape_weworkremotely(keywords)),
        ("Jobicy",                  lambda: _scrape_jobicy(keywords)),
        ("Remotive",                lambda: _scrape_remotive(keywords)),
        ("Indeed",                  lambda: _scrape_indeed(keywords, location)),
        ("Built In",                lambda: _scrape_builtin(keywords)),
        ("HackerNews Who's Hiring", lambda: _scrape_hackernews_hiring(keywords)),
    ]

    for name, scraper_fn in scraper_registry:
        try:
            results = scraper_fn()
            stats["sources"][name] = len(results)
            all_jobs.extend(results)
        except Exception as exc:
            print(f"   ⚠️  {name} failed entirely: {exc}")
            stats["sources"][name] = 0

    stats["total_raw"] = len(all_jobs)

    # Deduplication pass — uses a hash map for O(n) performance
    seen_hashes: dict[str, str] = {}
    for job in all_jobs:
        first_seen = seen_hashes.get(job.dedup_hash)
        if first_seen:
            job.is_duplicate = True
            job.duplicate_of = first_seen
            stats["duplicates"] += 1
        else:
            seen_hashes[job.dedup_hash] = f"{job.title} @ {job.company} ({job.source})"

    return all_jobs, stats
