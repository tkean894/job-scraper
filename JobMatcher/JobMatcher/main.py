"""JobMatcher — Local macOS desktop application for scoring job listings against a resume."""

from __future__ import annotations

import threading
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Optional

import customtkinter as ctk

from matcher import JobMatch, SearchConfig, SearchOutput, scrape_and_match

ctk.set_appearance_mode("System")
ctk.set_default_color_theme("blue")


def _score_color(score: float) -> str:
    """Return a high-contrast badge color based on match percentage."""
    if score >= 60.0:
        return "#16a34a"  # emerald green
    if score >= 35.0:
        return "#d97706"  # amber
    return "#64748b"  # slate


def _parse_optional_salary(raw: str) -> Optional[float]:
    """Parse an optional annual salary string such as '$95,000' into a float."""
    cleaned = raw.replace("$", "").replace(",", "").strip()
    if not cleaned:
        return None
    value = float(cleaned)
    if value < 0:
        raise ValueError("Minimum salary cannot be negative.")
    return value


class JobMatcherApp(ctk.CTk):
    """Main CustomTkinter application window."""

    def __init__(self) -> None:
        super().__init__()
        self.title("JobMatcher")
        self.geometry("1180x760")
        self.minsize(920, 620)

        self.resume_path: str = ""
        self._is_running: bool = False

        # Two-column layout: fixed left sidebar + expanding right results area
        self.grid_columnconfigure(0, weight=0, minsize=340)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self._build_sidebar()
        self._build_results_panel()

    def _build_sidebar(self) -> None:
        sidebar = ctk.CTkScrollableFrame(self, width=330, corner_radius=0)
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_columnconfigure(0, weight=1)

        row = 0

        title_lbl = ctk.CTkLabel(
            sidebar,
            text="JobMatcher",
            font=ctk.CTkFont(size=24, weight="bold"),
            anchor="w",
        )
        title_lbl.grid(row=row, column=0, padx=18, pady=(18, 2), sticky="w")
        row += 1

        subtitle_lbl = ctk.CTkLabel(
            sidebar,
            text="100% local resume scoring · No AI APIs",
            font=ctk.CTkFont(size=12),
            text_color=("gray40", "gray65"),
            anchor="w",
        )
        subtitle_lbl.grid(row=row, column=0, padx=18, pady=(0, 14), sticky="w")
        row += 1

        # Resume picker
        ctk.CTkLabel(sidebar, text="Resume (.pdf, .docx, .txt)", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=row, column=0, padx=18, pady=(4, 4), sticky="w"
        )
        row += 1

        self.upload_btn = ctk.CTkButton(sidebar, text="Choose Resume File…", command=self._choose_resume)
        self.upload_btn.grid(row=row, column=0, padx=18, pady=(0, 4), sticky="ew")
        row += 1

        self.resume_status_lbl = ctk.CTkLabel(
            sidebar,
            text="No resume selected",
            font=ctk.CTkFont(size=12),
            text_color=("gray45", "gray60"),
            wraplength=280,
            justify="left",
            anchor="w",
        )
        self.resume_status_lbl.grid(row=row, column=0, padx=18, pady=(0, 12), sticky="w")
        row += 1

        # Job Title / Role
        self.role_entry = self._add_labeled_entry(sidebar, row, "Job Title / Role *", "e.g. Data Analyst")
        row += 2

        # Location
        self.location_entry = self._add_labeled_entry(sidebar, row, "Location", "e.g. Indianapolis, IN")
        row += 2

        # Work Type dropdown
        ctk.CTkLabel(sidebar, text="Work Type", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=row, column=0, padx=18, pady=(6, 2), sticky="w"
        )
        row += 1
        self.work_type_var = ctk.StringVar(value="Any")
        self.work_type_menu = ctk.CTkOptionMenu(
            sidebar,
            variable=self.work_type_var,
            values=["Any", "Remote", "Hybrid", "On-site"],
        )
        self.work_type_menu.grid(row=row, column=0, padx=18, pady=(0, 8), sticky="ew")
        row += 1

        # Min Annual Salary
        self.salary_entry = self._add_labeled_entry(sidebar, row, "Minimum Annual Salary (USD)", "e.g. 90000")
        row += 2

        # Must-Have Keywords
        self.must_have_entry = self._add_labeled_entry(
            sidebar, row, "Must-Have Keywords (comma-separated)", "e.g. Python, SQL, Tableau"
        )
        row += 2

        # Exclude Keywords
        self.exclude_entry = self._add_labeled_entry(
            sidebar, row, "Exclude Keywords (comma-separated)", "e.g. Intern, Unpaid, Senior"
        )
        row += 2

        # Job boards
        ctk.CTkLabel(sidebar, text="Job Boards", font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=row, column=0, padx=18, pady=(8, 4), sticky="w"
        )
        row += 1

        boards_frame = ctk.CTkFrame(sidebar, fg_color="transparent")
        boards_frame.grid(row=row, column=0, padx=18, pady=(0, 10), sticky="ew")
        boards_frame.grid_columnconfigure((0, 1), weight=1)
        row += 1

        self.site_vars = {
            "indeed": ctk.BooleanVar(value=True),
            "linkedin": ctk.BooleanVar(value=True),
            "glassdoor": ctk.BooleanVar(value=False),
            "zip_recruiter": ctk.BooleanVar(value=False),
        }
        ctk.CTkCheckBox(boards_frame, text="Indeed", variable=self.site_vars["indeed"]).grid(
            row=0, column=0, pady=4, sticky="w"
        )
        ctk.CTkCheckBox(boards_frame, text="LinkedIn", variable=self.site_vars["linkedin"]).grid(
            row=0, column=1, pady=4, sticky="w"
        )
        ctk.CTkCheckBox(boards_frame, text="Glassdoor", variable=self.site_vars["glassdoor"]).grid(
            row=1, column=0, pady=4, sticky="w"
        )
        ctk.CTkCheckBox(boards_frame, text="ZipRecruiter", variable=self.site_vars["zip_recruiter"]).grid(
            row=1, column=1, pady=4, sticky="w"
        )

        # Max results per site
        self.max_results_entry = self._add_labeled_entry(sidebar, row, "Max Results per Site", "25")
        self.max_results_entry.insert(0, "25")
        row += 2

        # Search button
        self.search_btn = ctk.CTkButton(
            sidebar,
            text="Search & Match Jobs",
            height=40,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._start_search,
        )
        self.search_btn.grid(row=row, column=0, padx=18, pady=(10, 8), sticky="ew")
        row += 1

        # Progress bar (shown while running)
        self.progress_bar = ctk.CTkProgressBar(sidebar, mode="indeterminate")
        self.progress_bar.grid(row=row, column=0, padx=18, pady=(0, 6), sticky="ew")
        self.progress_bar.grid_remove()
        row += 1

        # Live status label
        self.status_lbl = ctk.CTkLabel(
            sidebar,
            text="Ready",
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"),
            wraplength=280,
            justify="left",
            anchor="w",
        )
        self.status_lbl.grid(row=row, column=0, padx=18, pady=(0, 18), sticky="w")

    def _add_labeled_entry(self, parent: ctk.CTkBaseClass, row: int, label: str, placeholder: str) -> ctk.CTkEntry:
        ctk.CTkLabel(parent, text=label, font=ctk.CTkFont(size=13, weight="bold")).grid(
            row=row, column=0, padx=18, pady=(6, 2), sticky="w"
        )
        entry = ctk.CTkEntry(parent, placeholder_text=placeholder)
        entry.grid(row=row + 1, column=0, padx=18, pady=(0, 6), sticky="ew")
        return entry

    def _build_results_panel(self) -> None:
        container = ctk.CTkFrame(self, corner_radius=0, fg_color="transparent")
        container.grid(row=0, column=1, sticky="nsew", padx=18, pady=18)
        container.grid_columnconfigure(0, weight=1)
        container.grid_rowconfigure(1, weight=1)

        header_frame = ctk.CTkFrame(container, fg_color="transparent")
        header_frame.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        header_frame.grid_columnconfigure(0, weight=1)

        self.results_header_lbl = ctk.CTkLabel(
            header_frame,
            text="Matched Jobs",
            font=ctk.CTkFont(size=20, weight="bold"),
            anchor="w",
        )
        self.results_header_lbl.grid(row=0, column=0, sticky="w")

        self.results_meta_lbl = ctk.CTkLabel(
            header_frame,
            text="Upload a resume, enter a role, and click Search & Match Jobs.",
            font=ctk.CTkFont(size=12),
            text_color=("gray40", "gray65"),
            anchor="w",
        )
        self.results_meta_lbl.grid(row=1, column=0, sticky="w", pady=(2, 0))

        self.results_scroll = ctk.CTkScrollableFrame(container)
        self.results_scroll.grid(row=1, column=0, sticky="nsew")
        self.results_scroll.grid_columnconfigure(0, weight=1)

        self._show_placeholder("Your scored job listings will appear here, sorted highest match first.")

    def _choose_resume(self) -> None:
        path = filedialog.askopenfilename(
            title="Select Resume",
            filetypes=[
                ("Resume files", "*.pdf *.docx *.txt"),
                ("PDF files", "*.pdf"),
                ("Word documents", "*.docx"),
                ("Text files", "*.txt"),
            ],
        )
        if path:
            self.resume_path = path
            self.resume_status_lbl.configure(
                text=f"Selected: {Path(path).name}",
                text_color=("gray15", "gray90"),
            )

    def _clear_results(self) -> None:
        for child in self.results_scroll.winfo_children():
            child.destroy()

    def _show_placeholder(self, message: str) -> None:
        self._clear_results()
        lbl = ctk.CTkLabel(
            self.results_scroll,
            text=message,
            font=ctk.CTkFont(size=14),
            text_color=("gray45", "gray60"),
            wraplength=640,
            justify="center",
        )
        lbl.grid(row=0, column=0, padx=24, pady=48)

    def _set_running(self, running: bool, status_text: str = "") -> None:
        self._is_running = running
        if running:
            self.search_btn.configure(state="disabled", text="Searching…")
            self.progress_bar.grid()
            self.progress_bar.start()
        else:
            self.progress_bar.stop()
            self.progress_bar.grid_remove()
            self.search_btn.configure(state="normal", text="Search & Match Jobs")
        if status_text:
            self.status_lbl.configure(text=status_text)

    def _start_search(self) -> None:
        if self._is_running:
            return

        if not self.resume_path:
            messagebox.showwarning("Resume Required", "Please choose a local resume (.pdf, .docx, or .txt) first.")
            return

        job_title = self.role_entry.get().strip()
        if not job_title:
            messagebox.showwarning("Job Title Required", "Please enter a Job Title / Role to search for.")
            return

        sites = [name for name, var in self.site_vars.items() if var.get()]
        if not sites:
            messagebox.showwarning("Job Board Required", "Please select at least one job board.")
            return

        try:
            min_salary = _parse_optional_salary(self.salary_entry.get())
        except ValueError:
            messagebox.showerror("Invalid Salary", "Please enter a valid positive number for Minimum Annual Salary.")
            return

        try:
            max_results = int(self.max_results_entry.get().strip() or "25")
            if max_results < 1:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid Max Results", "Max Results per Site must be a positive whole number.")
            return

        config = SearchConfig(
            resume_path=self.resume_path,
            job_title=job_title,
            location=self.location_entry.get().strip(),
            work_type=self.work_type_var.get(),
            min_salary=min_salary,
            must_have_keywords=self.must_have_entry.get().strip(),
            exclude_keywords=self.exclude_entry.get().strip(),
            sites=sites,
            results_wanted=max_results,
        )

        self._set_running(True, "Starting background search…")
        self._show_placeholder("Scraping job boards and scoring listings locally…")

        worker = threading.Thread(target=self._run_worker, args=(config,), daemon=True)
        worker.start()

    def _run_worker(self, config: SearchConfig) -> None:
        try:
            output = scrape_and_match(
                config,
                status_cb=lambda msg: self.after(0, self.status_lbl.configure, {"text": msg}),
            )
            self.after(0, self._on_search_complete, output)
        except Exception as exc:
            self.after(0, self._on_search_error, str(exc))

    def _on_search_error(self, message: str) -> None:
        self._set_running(False, "Search failed")
        self._show_placeholder("Could not complete the search. Check your inputs and network connection.")
        messagebox.showerror("Search Error", message)

    def _on_search_complete(self, output: SearchOutput) -> None:
        count = len(output.matches)
        summary = f"Showing {count} match{'es' if count != 1 else ''}"
        if output.total_scraped:
            summary += f" from {output.total_scraped} scraped ({output.filtered_out} filtered out)"
        if output.warnings:
            summary += f" · {len(output.warnings)} notice(s)"

        self.results_meta_lbl.configure(text=summary)

        status_msg = f"Done — {count} match{'es' if count != 1 else ''} found."
        if output.warnings:
            status_msg += "\n" + " | ".join(output.warnings[:2])
        self._set_running(False, status_msg)

        if not output.matches:
            detail = "No matching jobs found with your current filters."
            if output.warnings:
                detail += "\n\n" + "\n".join(output.warnings)
            self._show_placeholder(detail)
            return

        self._clear_results()
        for idx, job in enumerate(output.matches):
            self._render_job_card(idx, job)

    def _render_job_card(self, row: int, job: JobMatch) -> None:
        card = ctk.CTkFrame(self.results_scroll, corner_radius=10, border_width=1, border_color=("gray80", "gray28"))
        card.grid(row=row, column=0, sticky="ew", padx=6, pady=6)
        card.grid_columnconfigure(1, weight=1)

        # Match % badge
        badge = ctk.CTkFrame(
            card,
            width=74,
            height=60,
            corner_radius=8,
            fg_color=_score_color(job.score),
        )
        badge.grid(row=0, column=0, rowspan=3, padx=(12, 12), pady=12, sticky="ns")
        badge.grid_propagate(False)
        ctk.CTkLabel(
            badge,
            text=f"{job.score:.0f}%",
            font=ctk.CTkFont(size=19, weight="bold"),
            text_color="white",
        ).place(relx=0.5, rely=0.40, anchor="center")
        ctk.CTkLabel(
            badge,
            text="MATCH",
            font=ctk.CTkFont(size=9, weight="bold"),
            text_color="#f1f5f9",
        ).place(relx=0.5, rely=0.73, anchor="center")

        # Title & company
        ctk.CTkLabel(
            card,
            text=job.title,
            font=ctk.CTkFont(size=15, weight="bold"),
            anchor="w",
            wraplength=520,
            justify="left",
        ).grid(row=0, column=1, padx=(0, 8), pady=(10, 1), sticky="w")

        meta_parts = [job.company, job.location, job.work_type, job.salary_display, job.source]
        meta_text = "  ·  ".join(part for part in meta_parts if part)
        ctk.CTkLabel(
            card,
            text=meta_text,
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray72"),
            anchor="w",
            wraplength=560,
            justify="left",
        ).grid(row=1, column=1, padx=(0, 8), pady=(0, 4), sticky="w")

        if job.matched_keywords:
            kw_prefix = (
                f"Matched ({job.must_have_hits}/{job.must_have_total} must-have): "
                if job.must_have_total > 0 and job.must_have_hits > 0
                else "Top overlapping terms: "
            )
            kw_text = kw_prefix + ", ".join(job.matched_keywords)
        elif job.must_have_total > 0:
            kw_text = f"Matched: 0/{job.must_have_total} must-have keywords"
        else:
            kw_text = "Matched keywords: none detected"

        ctk.CTkLabel(
            card,
            text=kw_text,
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray65"),
            anchor="w",
            wraplength=560,
            justify="left",
        ).grid(row=2, column=1, padx=(0, 8), pady=(0, 10), sticky="w")

        # Open Link button
        open_btn = ctk.CTkButton(
            card,
            text="Open Link",
            width=100,
            height=34,
            state="normal" if job.url else "disabled",
            command=lambda u=job.url: webbrowser.open(u),
        )
        open_btn.grid(row=0, column=2, rowspan=3, padx=(6, 14), pady=12, sticky="e")


def main() -> None:
    app = JobMatcherApp()
    app.mainloop()


if __name__ == "__main__":
    main()
