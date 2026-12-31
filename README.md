# JobMatcher

A self-contained desktop app (macOS & Windows) that scrapes job boards with `python-jobspy`, parses your resume locally (`.pdf`, `.docx`, or `.txt`), and ranks listings using TF-IDF cosine similarity and exact keyword overlap—with **zero AI/LLM APIs, API keys, or cloud services**.

## Project Files

- `main.py` — CustomTkinter desktop UI with background scraping thread and clickable results cards
- `matcher.py` — Resume parsing, salary normalization, hard filtering, and local TF-IDF scoring
- `requirements.txt` — Python dependencies
- `.github/workflows/build-mac.yml` — Automated macOS `.app` build via GitHub Actions
- `.github/workflows/build-windows.yml` — Automated Windows `.exe` bundle build via GitHub Actions
- `.gitignore` — Excludes personal resumes (`*.pdf`, `*.docx`), build outputs, caches, and `.venv/`

## Build Standalone Apps via GitHub Actions

1. Create a new repository on GitHub and push this folder to the `main` branch:

   ```bash
   git init
   git add .
   git commit -m "Initial JobMatcher commit"
   git branch -M main
   git remote add origin https://github.com/<your-username>/<your-repo>.git
   git push -u origin main
   ```

2. Open your repository on GitHub and go to the **Actions** tab.
3. Both **Build JobMatcher (macOS)** and **Build JobMatcher (Windows)** run automatically on every push to `main` (or trigger either manually via **Run workflow**).
4. Once complete, open the workflow run and download **`JobMatcher-macOS`** or **`JobMatcher-Windows`** under **Artifacts**.

## Install & Run on Windows (No Python Required)

1. Extract `JobMatcher-Windows.zip`.
2. Open the extracted `JobMatcher` folder and double-click **`JobMatcher.exe`**.
3. If Windows Defender SmartScreen displays a one-time warning (since the executable is unsigned), click **More info** → **Run anyway**.

## Install & Run on macOS (No Python Required)

1. Unzip `JobMatcher-macOS.zip` on the target Mac.
2. Drag **`JobMatcher.app`** into your **Applications** folder.
3. Because the app is not notarized with an Apple Developer certificate, macOS Gatekeeper will show a one-time warning. Bypass it using either method:
   - **Finder:** Right-click (or Control-click) `JobMatcher.app` → **Open** → click **Open** in the confirmation dialog.
   - **Terminal:** Remove the quarantine flag:

     ```bash
     xattr -cr /Applications/JobMatcher.app
     ```

4. Launch **JobMatcher**, select your resume (`.pdf`, `.docx`, or `.txt`), enter your target role and filters, and click **Search & Match Jobs**.

## Run Locally from Source (Optional)

**macOS / Linux:**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

**Windows (PowerShell):**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

## Notes

- **Scoring:** Base score is TF-IDF cosine similarity between your resume and each job description, plus up to a +30% bonus proportional to your must-have keyword hits, capped at 100%.
- **Salary Filtering:** Hourly, daily, weekly, biweekly, and monthly pay rates are normalized to annual equivalents. Listings without a listed salary are kept.
- **Rate Limits:** Indeed is usually the most reliable scraper. LinkedIn, Glassdoor, and ZipRecruiter may occasionally throttle requests; if one board fails or returns 0 jobs, results from the other selected boards are still scored and displayed.
