"""Local resume parsing, job board scraping, filtering, and TF-IDF matching."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import pandas as pd

logger = logging.getLogger(__name__)

StatusCallback = Callable[[str], None]

BOARD_LABELS = {
    "indeed": "Indeed",
    "linkedin": "LinkedIn",
    "glassdoor": "Glassdoor",
    "zip_recruiter": "ZipRecruiter",
}

ANNUAL_MULTIPLIERS = {
    "hourly": 2080.0,
    "hour": 2080.0,
    "hr": 2080.0,
    "daily": 260.0,
    "day": 260.0,
    "weekly": 52.0,
    "week": 52.0,
    "wk": 52.0,
    "biweekly": 26.0,
    "monthly": 12.0,
    "month": 12.0,
    "mo": 12.0,
    "yearly": 1.0,
    "year": 1.0,
    "yr": 1.0,
    "annual": 1.0,
    "annually": 1.0,
}

REMOTE_PATTERN = re.compile(
    r"\b(remote|work from home|wfh|telecommute|fully remote|100% remote)\b",
    re.IGNORECASE,
)
HYBRID_PATTERN = re.compile(
    r"\b(hybrid|days? (?:a|per) week in (?:the )?office|in-office and remote)\b",
    re.IGNORECASE,
)
ONSITE_PATTERN = re.compile(
    r"\b(on[- ]?site|in[- ]?office|in[- ]?person)\b",
    re.IGNORECASE,
)


@dataclass
class SearchConfig:
    """Parameters collected from the desktop UI for a single search run."""

    resume_path: str
    job_title: str
    location: str = ""
    work_type: str = "Any"  # Any | Remote | Hybrid | On-site
    min_salary: Optional[float] = None
    must_have_keywords: str = ""
    exclude_keywords: str = ""
    sites: list[str] = field(default_factory=lambda: ["indeed", "linkedin"])
    results_wanted: int = 25


@dataclass
class JobMatch:
    """A single scored job listing ready for display."""

    score: float
    title: str
    company: str
    location: str
    work_type: str
    salary_display: str
    source: str
    url: str
    matched_keywords: list[str] = field(default_factory=list)
    cosine_similarity: float = 0.0
    must_have_hits: int = 0
    must_have_total: int = 0


@dataclass
class SearchOutput:
    """Aggregated results and diagnostics returned after scraping and scoring."""

    matches: list[JobMatch]
    total_scraped: int
    filtered_out: int
    warnings: list[str] = field(default_factory=list)


def _clean_text(text: str) -> str:
    """Collapse excessive whitespace while preserving readable token boundaries."""
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def extract_resume_text(file_path: str) -> str:
    """Extract plain text from a local .pdf, .docx, or .txt resume file."""
    path = Path(file_path).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"Resume file not found: {path}")

    suffix = path.suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        pages = [page.extract_text() or "" for page in reader.pages]
        text = "\n".join(pages)
    elif suffix == ".docx":
        from docx import Document

        doc = Document(str(path))
        parts = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                if row_text:
                    parts.append(row_text)
        text = "\n".join(parts)
    elif suffix == ".txt":
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            text = path.read_text(encoding="latin-1", errors="replace")
    else:
        raise ValueError(f"Unsupported resume format '{suffix}'. Please choose a .pdf, .docx, or .txt file.")

    cleaned = _clean_text(text)
    if not cleaned:
        raise ValueError(
            "No readable text could be extracted from the resume. "
            "If this is a scanned PDF, export it as text-selectable PDF, DOCX, or TXT."
        )
    return cleaned


def parse_keywords(raw: str) -> list[str]:
    """Split a comma-separated keyword string into unique, trimmed tokens."""
    if not raw:
        return []
    seen: set[str] = set()
    keywords: list[str] = []
    for item in raw.split(","):
        cleaned = item.strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            keywords.append(cleaned)
    return keywords


def _keyword_in_text(keyword: str, text_lower: str) -> bool:
    """Case-insensitive boundary-aware keyword check with phrase support."""
    kw = keyword.lower().strip()
    if not kw:
        return False
    # Use word boundaries when the keyword starts/ends with alphanumeric chars
    prefix = r"\b" if kw[0].isalnum() else ""
    suffix = r"\b" if kw[-1].isalnum() else ""
    pattern = f"{prefix}{re.escape(kw)}{suffix}"
    return bool(re.search(pattern, text_lower))


def _safe_float(value: object) -> Optional[float]:
    """Convert numeric or numeric-string fields safely to float."""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except TypeError:
        pass
    try:
        num = float(str(value).replace(",", "").replace("$", "").strip())
        return num if num > 0 else None
    except (ValueError, TypeError):
        return None


def _safe_str(value: object, default: str = "") -> str:
    """Convert dataframe cell values safely to trimmed strings."""
    if value is None:
        return default
    try:
        if pd.isna(value):
            return default
    except TypeError:
        pass
    text = str(value).strip()
    return text if text and text.lower() != "nan" else default


def normalize_to_annual(amount: Optional[float], interval: Optional[str]) -> Optional[float]:
    """Normalize hourly, daily, weekly, biweekly, or monthly pay to an annual figure."""
    if amount is None or amount <= 0:
        return None
    key = (interval or "").strip().lower()
    if key in ANNUAL_MULTIPLIERS:
        return amount * ANNUAL_MULTIPLIERS[key]
    # Heuristic fallback when interval is omitted on a listing
    if amount < 500:
        return amount * 2080.0
    if amount < 5000:
        return amount * 52.0
    if amount < 20000:
        return amount * 12.0
    return amount


def format_salary(
    min_amount: Optional[float],
    max_amount: Optional[float],
    interval: str,
    currency: str = "USD",
) -> str:
    """Format salary figures cleanly as annualized amounts for display."""
    ann_min = normalize_to_annual(min_amount, interval)
    ann_max = normalize_to_annual(max_amount, interval)
    if ann_min is None and ann_max is None:
        return "Not listed"

    symbol = "$" if not currency or currency.upper() == "USD" else f"{currency.upper()} "

    def _fmt(val: float) -> str:
        return f"{symbol}{val:,.0f}"

    if ann_min is not None and ann_max is not None:
        if abs(ann_max - ann_min) < 1:
            base = f"{_fmt(ann_min)}/yr"
        else:
            base = f"{_fmt(ann_min)} – {_fmt(ann_max)}/yr"
    elif ann_min is not None:
        base = f"{_fmt(ann_min)}+/yr"
    else:
        base = f"Up to {_fmt(ann_max)}/yr"  # type: ignore[arg-type]

    norm_interval = (interval or "").strip().lower()
    if norm_interval in {"hourly", "hour", "hr"}:
        if min_amount is not None and max_amount is not None and abs(max_amount - min_amount) >= 0.01:
            return f"{base} (${min_amount:,.0f}–${max_amount:,.0f}/hr)"
        raw = min_amount if min_amount is not None else max_amount
        if raw is not None:
            return f"{base} (${raw:,.0f}/hr)"
    return base


def detect_work_type(
    is_remote_flag: object,
    title: str,
    location: str,
    description: str,
) -> str:
    """Infer Remote / Hybrid / On-site status from structured fields and text."""
    # Check explicit Hybrid cues first so "Hybrid - 2 days remote" is not mislabeled Remote
    primary_text = f"{title} {location}"
    combined_text = f"{primary_text} {description[:1500]}"

    if HYBRID_PATTERN.search(primary_text):
        return "Hybrid"
    if isinstance(is_remote_flag, bool) and is_remote_flag:
        return "Remote"
    if isinstance(is_remote_flag, str) and is_remote_flag.strip().lower() in {"true", "1", "yes"}:
        return "Remote"
    if REMOTE_PATTERN.search(primary_text):
        return "Remote"
    if HYBRID_PATTERN.search(combined_text):
        return "Hybrid"
    if ONSITE_PATTERN.search(primary_text):
        return "On-site"
    if REMOTE_PATTERN.search(combined_text):
        return "Remote"
    if ONSITE_PATTERN.search(combined_text):
        return "On-site"
    return "Unspecified"


def _passes_work_type(detected: str, requested: str) -> bool:
    """Return True if a job satisfies the user's selected work type filter."""
    req = (requested or "Any").strip().lower()
    if req == "any":
        return True
    return detected.lower() == req


def _passes_salary(
    min_amount: Optional[float],
    max_amount: Optional[float],
    interval: str,
    min_required: Optional[float],
) -> bool:
    """Only drop a listing if salary IS listed and falls strictly below the minimum."""
    if min_required is None or min_required <= 0:
        return True
    ann_min = normalize_to_annual(min_amount, interval)
    ann_max = normalize_to_annual(max_amount, interval)
    if ann_min is None and ann_max is None:
        return True
    # Use the upper end of a listed range so roles that *can* meet the floor are kept
    comparable = ann_max if ann_max is not None else ann_min
    return comparable >= min_required  # type: ignore[operator]


def _extract_top_overlap_terms(
    vectorizer: object,
    tfidf_matrix: object,
    job_row_idx: int,
    limit: int = 8,
) -> list[str]:
    """Return top shared terms contributing most to a job's cosine similarity."""
    try:
        feature_names = vectorizer.get_feature_names_out()  # type: ignore[attr-defined]
        resume_vec = tfidf_matrix[0].toarray().ravel()  # type: ignore[index]
        job_vec = tfidf_matrix[job_row_idx].toarray().ravel()  # type: ignore[index]
        overlap = resume_vec * job_vec
        if overlap.max() <= 0:
            return []
        top_indices = overlap.argsort()[::-1]
        terms: list[str] = []
        for idx in top_indices:
            if overlap[idx] <= 0:
                break
            term = str(feature_names[idx])
            if len(term) >= 2:
                terms.append(term)
            if len(terms) >= limit:
                break
        return terms
    except Exception:
        return []


def match_jobs(
    resume_text: str,
    jobs_df: pd.DataFrame,
    must_have_keywords: list[str],
    exclude_keywords: list[str],
    work_type: str = "Any",
    min_salary: Optional[float] = None,
) -> SearchOutput:
    """Filter job rows and score surviving listings against the resume locally."""
    if jobs_df is None or jobs_df.empty:
        return SearchOutput(matches=[], total_scraped=0, filtered_out=0)

    total_scraped = len(jobs_df)
    candidates: list[dict[str, object]] = []
    seen_keys: set[tuple[str, str, str]] = set()
    filtered_out = 0

    for _, row in jobs_df.iterrows():
        title = _safe_str(row.get("title"), "Untitled Role")
        company = _safe_str(row.get("company"), "Unknown Company")
        location = _safe_str(row.get("location"), "Location not listed")
        description = _clean_text(_safe_str(row.get("description"), ""))
        url = _safe_str(row.get("job_url") or row.get("job_url_direct"), "")
        site_raw = _safe_str(row.get("site"), "").lower()
        source = BOARD_LABELS.get(site_raw, site_raw.title() if site_raw else "Unknown")

        # Deduplicate identical postings returned across boards
        dedupe_key = (title.lower(), company.lower(), url.lower() or location.lower())
        if dedupe_key in seen_keys:
            filtered_out += 1
            continue
        seen_keys.add(dedupe_key)

        searchable_lower = f"{title} {company} {location} {description}".lower()

        # Hard filter 1: Excluded keywords
        if exclude_keywords and any(_keyword_in_text(kw, searchable_lower) for kw in exclude_keywords):
            filtered_out += 1
            continue

        # Hard filter 2: Work type
        detected_wt = detect_work_type(row.get("is_remote"), title, location, description)
        if not _passes_work_type(detected_wt, work_type):
            filtered_out += 1
            continue

        # Hard filter 3: Minimum annual salary (only drop if pay IS listed below minimum)
        min_amt = _safe_float(row.get("min_amount"))
        max_amt = _safe_float(row.get("max_amount"))
        interval = _safe_str(row.get("interval"), "")
        currency = _safe_str(row.get("currency"), "USD")
        if not _passes_salary(min_amt, max_amt, interval, min_salary):
            filtered_out += 1
            continue

        candidates.append(
            {
                "title": title,
                "company": company,
                "location": location,
                "work_type": detected_wt,
                "salary_display": format_salary(min_amt, max_amt, interval, currency),
                "source": source,
                "url": url,
                "description": description,
                "doc_text": _clean_text(f"{title} {description}"),
                "searchable_lower": searchable_lower,
            }
        )

    if not candidates:
        return SearchOutput(matches=[], total_scraped=total_scraped, filtered_out=filtered_out)

    # Local TF-IDF cosine similarity (zero AI/LLM APIs)
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.metrics.pairwise import cosine_similarity

    corpus = [resume_text] + [str(c["doc_text"]) for c in candidates]
    vectorizer = None
    tfidf_matrix = None
    sims = [0.0] * len(candidates)

    try:
        vectorizer = TfidfVectorizer(
            stop_words="english",
            ngram_range=(1, 2),
            max_features=10000,
            sublinear_tf=True,
        )
        tfidf_matrix = vectorizer.fit_transform(corpus)
        sim_array = cosine_similarity(tfidf_matrix[0:1], tfidf_matrix[1:]).ravel()
        sims = [float(max(0.0, min(1.0, val))) for val in sim_array]
    except ValueError:
        # Happens only if every document is empty or consists solely of stopwords
        logger.warning("TF-IDF vocabulary was empty; scoring solely on keyword overlap.")

    matches: list[JobMatch] = []
    must_total = len(must_have_keywords)

    for idx, cand in enumerate(candidates):
        searchable_lower = str(cand["searchable_lower"])
        sim = sims[idx]

        matched_must = [kw for kw in must_have_keywords if _keyword_in_text(kw, searchable_lower)]
        must_hits = len(matched_must)

        # Base percentage from TF-IDF cosine similarity + up to +30% bonus for must-have hits
        bonus = (30.0 * (must_hits / must_total)) if must_total > 0 else 0.0
        score = round(min(100.0, sim * 100.0 + bonus), 1)

        if matched_must:
            display_keywords = matched_must
        elif vectorizer is not None and tfidf_matrix is not None:
            display_keywords = _extract_top_overlap_terms(vectorizer, tfidf_matrix, idx + 1, limit=8)
        else:
            display_keywords = []

        matches.append(
            JobMatch(
                score=score,
                title=str(cand["title"]),
                company=str(cand["company"]),
                location=str(cand["location"]),
                work_type=str(cand["work_type"]),
                salary_display=str(cand["salary_display"]),
                source=str(cand["source"]),
                url=str(cand["url"]),
                matched_keywords=display_keywords,
                cosine_similarity=sim,
                must_have_hits=must_hits,
                must_have_total=must_total,
            )
        )

    matches.sort(key=lambda m: (m.score, m.must_have_hits, m.cosine_similarity), reverse=True)
    return SearchOutput(matches=matches, total_scraped=total_scraped, filtered_out=filtered_out)


def scrape_and_match(
    config: SearchConfig,
    status_cb: Optional[StatusCallback] = None,
) -> SearchOutput:
    """Parse the resume, scrape each selected job board, filter, and score locally."""
    def _notify(msg: str) -> None:
        if status_cb:
            status_cb(msg)

    _notify("Parsing resume...")
    resume_text = extract_resume_text(config.resume_path)

    must_have = parse_keywords(config.must_have_keywords)
    excluded = parse_keywords(config.exclude_keywords)

    sites = [s.strip().lower() for s in config.sites if s.strip()]
    if not sites:
        raise ValueError("Select at least one job board to search.")

    try:
        from jobspy import scrape_jobs
    except ImportError as exc:
        raise RuntimeError(
            "python-jobspy is not installed. Run 'pip install -r requirements.txt' and try again."
        ) from exc

    frames: list[pd.DataFrame] = []
    warnings: list[str] = []

    is_remote_param = True if config.work_type == "Remote" else None

    for idx, site in enumerate(sites, start=1):
        label = BOARD_LABELS.get(site, site.title())
        _notify(f"Scraping {label} ({idx}/{len(sites)})...")
        try:
            kwargs: dict[str, object] = {
                "site_name": [site],
                "search_term": config.job_title.strip(),
                "location": config.location.strip() or None,
                "results_wanted": max(1, int(config.results_wanted)),
                "country_indeed": "USA",
                "verbose": 0,
            }
            if is_remote_param is True:
                kwargs["is_remote"] = True
            if site == "linkedin":
                kwargs["linkedin_fetch_description"] = True

            df = scrape_jobs(**kwargs)
            if df is not None and not df.empty:
                frames.append(df)
            else:
                warnings.append(f"{label} returned 0 listings.")
        except Exception as exc:
            logger.exception("Error scraping %s", label)
            warnings.append(f"{label} failed: {exc}")

    if not frames:
        return SearchOutput(
            matches=[],
            total_scraped=0,
            filtered_out=0,
            warnings=warnings or ["No listings were returned by the selected job boards."],
        )

    combined = pd.concat(frames, ignore_index=True)
    _notify(f"Scoring {len(combined)} listings against your resume...")

    output = match_jobs(
        resume_text=resume_text,
        jobs_df=combined,
        must_have_keywords=must_have,
        exclude_keywords=excluded,
        work_type=config.work_type,
        min_salary=config.min_salary,
    )
    output.warnings = warnings
    return output
