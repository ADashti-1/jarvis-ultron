"""UCL Moodle Module Navigator & Weekly Material Downloader.

Uses JARVIS's existing authenticated Chrome session (Playwright over CDP or persistent Chrome
profile) so the user does not have to re-authenticate.

Capabilities:
- Navigate to UCL Moodle Dashboard / My Courses (`https://moodle.ucl.ac.uk/my/`).
- Detect SSO/login redirects honestly (never attempts to bypass login or CAPTCHA).
- Locate a specific module by code (e.g. COMP0016, MECH0021) or name (e.g. "Robotics", "Control Systems").
- Navigate to the module page and expand/locate the requested Week N / Topic N section.
- Filter resources by material type: labs, lectures, seminars (or all).
- Download matching files (direct links, `/mod/resource/view.php`, `/mod/folder/view.php`, `pluginfile.php`)
  into `Downloads/UCL_Moodle/<Module_Name>/Week_<N>/` and verify every file exists on disk.
"""
from __future__ import annotations

import re
import urllib.parse
from pathlib import Path
from typing import Any, Optional

from backend.computer.browser import browser_automation
from backend.config import settings

MOODLE_BASE_URL = "https://moodle.ucl.ac.uk"
MOODLE_DASHBOARD_URL = f"{MOODLE_BASE_URL}/my/"
MOODLE_COURSES_URL = f"{MOODLE_BASE_URL}/my/courses.php"

MATERIAL_TYPE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "labs": (
        "lab", "laboratory", "practical", "worksheet", "exercise", "coding",
        "notebook", "ipynb", "experiment", "matlab", "simulink", "assignment", "coursework",
    ),
    "lectures": (
        "lecture", "slides", "slide", "ppt", "pptx", "notes", "handout",
        "deck", "annotated", "reading", "keynote",
    ),
    "seminars": (
        "seminar", "tutorial", "workshop", "problem sheet", "problem set",
        "discussion", "class", "examples class", "q&a", "recitation",
    ),
}

DOWNLOADABLE_EXTENSIONS = {
    ".pdf", ".ppt", ".pptx", ".doc", ".docx", ".xls", ".xlsx", ".csv",
    ".zip", ".tar", ".gz", ".7z", ".rar", ".py", ".ipynb", ".m", ".mlx",
    ".c", ".cpp", ".h", ".txt", ".md", ".json", ".stl", ".step", ".f3d", ".png", ".jpg",
}

LOGIN_URL_HINTS = (
    "login.microsoftonline.com",
    "sso.ucl.ac.uk",
    "shibboleth",
    "/login/index.php",
    "accounts.google.com",
)


def _safe_folder_name(name: str, fallback: str = "Module") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]+', "_", (name or "").strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._ ")
    return (cleaned[:80] or fallback)


def normalize_material_types(raw_types: Optional[list[str] | str]) -> list[str]:
    """Normalize user-specified material types into canonical ['labs', 'lectures', 'seminars'] or ['all']."""
    if not raw_types:
        return ["all"]
    items = [raw_types] if isinstance(raw_types, str) else list(raw_types)
    out: list[str] = []
    for item in items:
        low = str(item).strip().lower()
        if not low:
            continue
        if any(k in low for k in ("lab", "practical", "worksheet", "exercise")):
            if "labs" not in out:
                out.append("labs")
        elif any(k in low for k in ("lect", "slide", "note", "handout", "ppt")):
            if "lectures" not in out:
                out.append("lectures")
        elif any(k in low for k in ("semin", "tutor", "workshop", "problem")):
            if "seminars" not in out:
                out.append("seminars")
        elif low in ("all", "everything", "files", "materials", "resources"):
            return ["all"]
    return out or ["all"]


def extract_week_number(text: str) -> Optional[int]:
    """Extract an integer week/topic number from natural text (e.g. 'week 4', 'wk 12', 'topic 3')."""
    if not text:
        return None
    m = re.search(r"\b(?:week|wk|topic|session|unit|module\s+week)\s*#?\s*(\d{1,2})\b", text, flags=re.IGNORECASE)
    if m:
        return int(m.group(1))
    words = {
        "one": 1, "first": 1, "two": 2, "second": 2, "three": 3, "third": 3,
        "four": 4, "fourth": 4, "five": 5, "fifth": 5, "six": 6, "sixth": 6,
        "seven": 7, "seventh": 7, "eight": 8, "eighth": 8, "nine": 9, "ninth": 9,
        "ten": 10, "tenth": 10, "eleven": 11, "twelve": 12,
    }
    m_w = re.search(
        r"\b(?:week|wk|topic)\s+(" + "|".join(words.keys()) + r")\b|\b(" + "|".join(words.keys()) + r")\s+week\b",
        text,
        flags=re.IGNORECASE,
    )
    if m_w:
        tok = (m_w.group(1) or m_w.group(2) or "").lower()
        return words.get(tok)
    return None


def score_module_match(query: str, course_title: str, course_url: str = "") -> float:
    """Score how well a Moodle course link matches a user's module query (code or name)."""
    q = (query or "").strip().lower()
    title = (course_title or "").strip().lower()
    if not q or not title:
        return 0.0
    if q == title:
        return 100.0
    if q in title:
        return 85.0 + min(10.0, len(q) / max(1, len(title)) * 10.0)

    # Module code exact match (e.g. COMP0016, MECH0021, ELEC0034)
    q_codes = re.findall(r"\b[a-z]{3,5}\d{3,4}[a-z]?\b", q)
    for code in q_codes:
        if code in title or code in course_url.lower():
            return 95.0

    q_tokens = [w for w in re.findall(r"[a-z0-9]+", q) if len(w) >= 2 and w not in ("my", "the", "for", "module", "course", "moodle", "ucl")]
    if not q_tokens:
        return 0.0
    t_tokens = set(re.findall(r"[a-z0-9]+", title))
    hits = sum(1 for tok in q_tokens if tok in t_tokens or any(tok in tt for tt in t_tokens))
    return (hits / len(q_tokens)) * 75.0


def matches_material_type(label: str, href: str, material_types: list[str]) -> bool:
    """Return True if a Moodle resource link matches the requested material types."""
    norm_types = normalize_material_types(material_types)
    if "all" in norm_types:
        return True
    blob = f"{label or ''} {urllib.parse.unquote(href or '')}".lower()
    for mtype in norm_types:
        kws = MATERIAL_TYPE_KEYWORDS.get(mtype, ())
        if any(kw in blob for kw in kws):
            return True
    return False


def parse_moodle_instruction(text: str) -> dict[str, Any]:
    """Extract module_query, week, material_types, and download flag from natural language.

    Handles examples like:
    - "Open my Moodle for Robotics and download week 4 labs"
    - "Open Moodle for COMP0016 and download lecture slides and seminar files for week 3"
    - "Download week 2 labs from my Control Systems Moodle module"
    - "Open UCL Moodle for Fluid Mechanics"
    """
    t = (text or "").strip(" .!?")
    low = t.lower()
    week = extract_week_number(t)

    # Detect requested material types
    mtypes: list[str] = []
    if re.search(r"\b(labs?|laborator(?:y|ies)|practicals?|worksheets?)\b", low):
        mtypes.append("labs")
    if re.search(r"\b(lectures?|slides?|notes?|handouts?)\b", low):
        mtypes.append("lectures")
    if re.search(r"\b(seminars?|tutorials?|workshops?|problem\s+sheets?)\b", low):
        mtypes.append("seminars")
    if not mtypes:
        mtypes = ["all"]

    want_download = bool(
        re.search(r"\b(download|get|fetch|grab|save|pull)\b", low)
        or (week is not None and mtypes != ["all"])
    )

    # Extract module name/code
    module_query = ""
    # Pattern A: "from (my) <module> moodle (module)?"
    m_from = re.search(
        r"\bfrom\s+(?:my\s+|the\s+)?(.+?)\s+(?:ucl\s+)?moodle\b",
        t,
        flags=re.IGNORECASE,
    )
    if m_from:
        module_query = m_from.group(1).strip(" ,.-")

    # Pattern B: "moodle for <module> (and download ... | week ... | $)"
    if not module_query:
        m_for = re.search(
            r"\bmoodle\s+(?:page\s+)?(?:for|module|course)\s+(?:my\s+|the\s+)?(.+?)(?:\s+(?:and\s+)?(?:download|get|fetch|grab|save|week|wk|topic|labs?|lectures?|seminars?)\b|,|$)",
            t,
            flags=re.IGNORECASE,
        )
        if m_for:
            module_query = m_for.group(1).strip(" ,.-")

    # Pattern C: "in (my) <module> moodle" or "<module> moodle"
    if not module_query:
        m_pre = re.search(
            r"\b(?:my\s+|the\s+)?([A-Za-z0-9][A-Za-z0-9 &\-]{1,40}?)\s+moodle\b",
            t,
            flags=re.IGNORECASE,
        )
        if m_pre and m_pre.group(1).strip().lower() not in ("ucl", "open", "my", "the"):
            module_query = m_pre.group(1).strip(" ,.-")

    # Clean filler words and browser qualifiers from module_query
    module_query = re.sub(
        r"\b(module|course|page|ucl|my|the|for|in\s+chrome|in\s+google\s+chrome|in\s+browser|chrome|browser)\b",
        "",
        module_query,
        flags=re.IGNORECASE,
    ).strip(" ,.-")

    return {
        "module_query": module_query,
        "week": week,
        "material_types": mtypes,
        "download": want_download,
    }


def _is_login_url(url: str) -> bool:
    low = (url or "").lower()
    return any(h in low for h in LOGIN_URL_HINTS)


def _dedupe_path(dest_dir: Path, filename: str) -> Path:
    safe_name = re.sub(r'[<>:"/\\|?*]+', "_", filename.strip()) or "moodle_file"
    candidate = dest_dir / safe_name
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suf = candidate.suffix
    idx = 2
    while True:
        alt = dest_dir / f"{stem}_{idx}{suf}"
        if not alt.exists():
            return alt
        idx += 1


class MoodleAutomation:
    """Navigates UCL Moodle modules and downloads weekly labs, lectures, and seminar files."""

    async def _get_moodle_page(self) -> Any:
        page = await browser_automation.get_active_page_unlocked(headless=False)
        # Check if an existing tab is already on moodle.ucl.ac.uk
        ctx = page.context
        for p in ctx.pages:
            try:
                if not p.is_closed() and "moodle.ucl.ac.uk" in (p.url or "").lower():
                    await p.bring_to_front()
                    return p
            except Exception:
                continue
        new_page = await ctx.new_page()
        await new_page.bring_to_front()
        return new_page

    async def _discover_courses_on_page(self, page: Any) -> list[dict[str, str]]:
        """Extract all Moodle course links visible on the current page."""
        try:
            items = await page.evaluate(
                """() => {
                    const out = [];
                    const seen = new Set();
                    const anchors = document.querySelectorAll('a[href*="/course/view.php"]');
                    for (const a of anchors) {
                        const href = a.href || '';
                        const text = (a.innerText || a.textContent || a.getAttribute('title') || '').replace(/\\s+/g, ' ').trim();
                        if (!href || !text || seen.has(href)) continue;
                        seen.add(href);
                        out.push({ title: text, url: href });
                    }
                    return out;
                }"""
            )
            return items if isinstance(items, list) else []
        except Exception:
            return []

    async def list_modules(self, moodle_url: str = MOODLE_COURSES_URL) -> dict[str, Any]:
        """List all enrolled UCL Moodle modules from the user's authenticated Chrome session."""
        try:
            page = await self._get_moodle_page()
            await page.goto(moodle_url, wait_until="domcontentloaded", timeout=25000)
            await page.wait_for_timeout(1200)
            if _is_login_url(page.url):
                return {
                    "ok": False,
                    "login_required": True,
                    "url": page.url,
                    "error": "UCL Moodle requires sign-in. I opened Moodle in Chrome — please sign in once and try again.",
                }
            courses = await self._discover_courses_on_page(page)
            if not courses and moodle_url != MOODLE_DASHBOARD_URL:
                await page.goto(MOODLE_DASHBOARD_URL, wait_until="domcontentloaded", timeout=25000)
                await page.wait_for_timeout(1200)
                courses = await self._discover_courses_on_page(page)
            return {"ok": True, "count": len(courses), "modules": courses, "url": page.url}
        except Exception as exc:
            return {"ok": False, "error": f"Failed to list Moodle modules: {exc}"}

    async def _locate_and_open_module(self, page: Any, module_query: str) -> dict[str, Any]:
        """Navigate to UCL Moodle, find the requested module, and open its course page."""
        # Try My Courses first, then Dashboard
        courses: list[dict[str, str]] = []
        for target_url in (MOODLE_COURSES_URL, MOODLE_DASHBOARD_URL):
            await page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
            await page.wait_for_timeout(1400)
            if _is_login_url(page.url):
                return {
                    "ok": False,
                    "login_required": True,
                    "url": page.url,
                    "error": "UCL Moodle requires sign-in. I opened Moodle in Chrome — please sign in once and repeat your request.",
                }
            found = await self._discover_courses_on_page(page)
            seen = {c["url"] for c in courses}
            for c in found:
                if c["url"] not in seen:
                    courses.append(c)
                    seen.add(c["url"])
            if courses and max(score_module_match(module_query, c["title"], c["url"]) for c in courses) >= 50.0:
                break

        if not courses:
            return {
                "ok": False,
                "error": "No Moodle courses were found on your Dashboard/My Courses page. Ensure you are signed into UCL Moodle.",
                "url": page.url,
            }

        scored = sorted(
            [(score_module_match(module_query, c["title"], c["url"]), c) for c in courses],
            key=lambda x: x[0],
            reverse=True,
        )
        best_score, best_course = scored[0]
        if best_score < 25.0:
            available = ", ".join(c["title"][:50] for c in courses[:8])
            return {
                "ok": False,
                "error": f"Could not find a Moodle module matching '{module_query}'. Visible modules: {available}",
                "available_modules": courses[:15],
            }

        await page.goto(best_course["url"], wait_until="domcontentloaded", timeout=25000)
        await page.wait_for_timeout(1200)
        course_title = best_course["title"]
        try:
            h1 = await page.locator("h1").first.inner_text(timeout=2000)
            if h1 and h1.strip():
                course_title = h1.strip()
        except Exception:
            pass
        return {"ok": True, "module_name": course_title, "url": page.url, "match_score": round(best_score, 1)}

    async def _extract_week_resources(self, page: Any, week: Optional[int]) -> tuple[str, list[dict[str, str]]]:
        """Locate the requested Week N / Topic N section, expand it if collapsed, and collect downloadable links."""
        # Expand collapsed section / tile if a specific week is requested
        if week is not None:
            try:
                clicked = await page.evaluate(
                    """(weekNum) => {
                        const re = new RegExp('\\\\b(week|wk|topic|session|unit)\\\\s*#?\\\\s*' + weekNum + '\\\\b', 'i');
                        const sections = document.querySelectorAll(
                            'li.section, section.course-section, div.course-section, li.tile, .section-item, [data-for="section"]'
                        );
                        for (const sec of sections) {
                            const hdr = sec.querySelector('h2, h3, h4, .sectionname, .section-title, .tile-text, a');
                            const txt = (hdr ? hdr.innerText : sec.innerText || '').slice(0, 220);
                            if (!re.test(txt)) continue;
                            // Click collapsed toggle if present
                            const toggle = sec.querySelector('[aria-expanded="false"], .icons-collapse-expand.collapsed, .tile-clickable');
                            if (toggle) {
                                toggle.click();
                                return true;
                            }
                            sec.scrollIntoView({ behavior: 'instant', block: 'center' });
                            return false;
                        }
                        return false;
                    }""",
                    week,
                )
                if clicked:
                    await page.wait_for_timeout(900)
            except Exception:
                pass

        # Collect candidate resource links from the matched week section (or whole page if week is None)
        extracted = await page.evaluate(
            """(weekNum) => {
                const isDownloadableHref = (href) => {
                    const low = (href || '').toLowerCase();
                    return (
                        low.includes('/mod/resource/view.php') ||
                        low.includes('/mod/folder/view.php') ||
                        low.includes('pluginfile.php') ||
                        /\\.(pdf|pptx?|docx?|xlsx?|csv|zip|py|ipynb|m|mlx|txt|md)(\\?|$)/i.test(low)
                    );
                };

                let container = document;
                let sectionTitle = 'Full Course';

                if (weekNum !== null && weekNum !== undefined) {
                    const re = new RegExp('\\\\b(week|wk|topic|session|unit)\\\\s*#?\\\\s*' + weekNum + '\\\\b', 'i');
                    const sections = document.querySelectorAll(
                        'li.section, section.course-section, div.course-section, .section-item, [data-for="section"]'
                    );
                    for (const sec of sections) {
                        const hdr = sec.querySelector('h2, h3, h4, .sectionname, .section-title');
                        const txt = (hdr ? hdr.innerText : (sec.innerText || '').slice(0, 220)).replace(/\\s+/g, ' ').trim();
                        if (re.test(txt)) {
                            container = sec;
                            sectionTitle = txt.slice(0, 120);
                            break;
                        }
                    }
                    // Fallback: Moodle section-N id convention
                    if (container === document) {
                        const byId = document.getElementById('section-' + weekNum);
                        if (byId) {
                            container = byId;
                            sectionTitle = 'Section ' + weekNum;
                        }
                    }
                }

                const links = [];
                const seen = new Set();
                for (const a of container.querySelectorAll('a[href]')) {
                    const href = a.href || '';
                    if (!isDownloadableHref(href) || seen.has(href)) continue;
                    seen.add(href);
                    const label = (a.innerText || a.textContent || a.getAttribute('title') || '')
                        .replace(/\\s+/g, ' ')
                        .replace(/\\bFile\\b$/i, '')
                        .trim();
                    links.push({ label: label || href.split('/').pop() || 'resource', href });
                }
                return { sectionTitle, links, matchedSection: container !== document };
            }""",
            week,
        )
        section_title = extracted.get("sectionTitle", f"Week {week}" if week else "Course")
        links = extracted.get("links", [])
        return section_title, links

    async def _download_resource_url(self, page: Any, url: str, label: str, dest_dir: Path) -> list[dict[str, Any]]:
        """Download a Moodle resource or folder using the authenticated browser context."""
        downloaded: list[dict[str, Any]] = []
        low_url = url.lower()

        # Case 1: Moodle Folder (/mod/folder/view.php) -> open folder and grab all pluginfile links inside
        if "/mod/folder/view.php" in low_url:
            folder_page = await page.context.new_page()
            try:
                await folder_page.goto(url, wait_until="domcontentloaded", timeout=20000)
                await folder_page.wait_for_timeout(700)
                sub_links = await folder_page.evaluate(
                    """() => {
                        const out = [];
                        for (const a of document.querySelectorAll('a[href*="pluginfile.php"]')) {
                            out.push({
                                label: (a.innerText || a.textContent || '').trim(),
                                href: a.href
                            });
                        }
                        return out;
                    }"""
                )
                for sl in sub_links:
                    downloaded.extend(await self._download_resource_url(page, sl["href"], sl["label"], dest_dir))
            finally:
                await folder_page.close()
            return downloaded

        # Case 2: Direct file or /mod/resource/view.php -> fetch via authenticated context.request (follows redirects)
        try:
            target_url = url
            if "/mod/resource/view.php" in low_url and "redirect=1" not in low_url:
                sep = "&" if "?" in target_url else "?"
                target_url = f"{target_url}{sep}redirect=1"

            resp = await page.context.request.get(target_url, timeout=30000)
            if resp.ok:
                ctype = (resp.headers.get("content-type") or "").lower()
                body = await resp.body()
                # If Moodle returned an HTML wrapper page instead of the raw file, extract embedded pluginfile link
                if "text/html" in ctype:
                    html_str = body.decode("utf-8", errors="ignore")
                    m_pf = re.search(r'https?://[^"\']+pluginfile\.php[^"\']+', html_str)
                    if m_pf:
                        resp = await page.context.request.get(m_pf.group(0), timeout=30000)
                        if resp.ok:
                            ctype = (resp.headers.get("content-type") or "").lower()
                            body = await resp.body()

                if "text/html" not in ctype and len(body) > 0:
                    filename = self._infer_filename(resp.url, resp.headers, label, ctype)
                    out_path = _dedupe_path(dest_dir, filename)
                    out_path.write_bytes(body)
                    if out_path.exists() and out_path.stat().st_size > 0:
                        downloaded.append(
                            {
                                "filename": out_path.name,
                                "path": str(out_path),
                                "size_bytes": out_path.stat().st_size,
                                "source_label": label,
                                "url": resp.url,
                            }
                        )
                        return downloaded
        except Exception:
            pass

        # Case 3: Fallback via Playwright download click
        try:
            dl_page = await page.context.new_page()
            try:
                async with dl_page.expect_download(timeout=15000) as dl_info:
                    try:
                        await dl_page.goto(url, wait_until="commit", timeout=15000)
                    except Exception:
                        pass
                dl = await dl_info.value
                out_path = _dedupe_path(dest_dir, dl.suggested_filename or f"{_safe_folder_name(label)}.pdf")
                await dl.save_as(str(out_path))
                if out_path.exists() and out_path.stat().st_size > 0:
                    downloaded.append(
                        {
                            "filename": out_path.name,
                            "path": str(out_path),
                            "size_bytes": out_path.stat().st_size,
                            "source_label": label,
                            "url": url,
                        }
                    )
            finally:
                await dl_page.close()
        except Exception:
            pass

        return downloaded

    @staticmethod
    def _infer_filename(url: str, headers: dict[str, str], label: str, content_type: str) -> str:
        cd = headers.get("content-disposition") or headers.get("Content-Disposition") or ""
        m_cd = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";\r\n]+)"?', cd, flags=re.IGNORECASE)
        if m_cd:
            return urllib.parse.unquote(m_cd.group(1)).strip()
        parsed = urllib.parse.urlparse(url)
        tail = urllib.parse.unquote(Path(parsed.path).name)
        if tail and "." in tail and not tail.endswith(".php"):
            return tail
        ext = ".pdf" if "pdf" in content_type else (".zip" if "zip" in content_type else (".pptx" if "presentation" in content_type else ".bin"))
        return f"{_safe_folder_name(label, 'moodle_resource')}{ext}"

    async def open_module_and_download(
        self,
        module_query: str,
        week: Optional[int] = None,
        material_types: Optional[list[str] | str] = None,
        download: bool = True,
        dest_folder: str = "",
    ) -> dict[str, Any]:
        """Open a specific UCL Moodle module, navigate to the requested week, and download matching files."""
        norm_types = normalize_material_types(material_types)
        try:
            page = await self._get_moodle_page()
            mod_res = await self._locate_and_open_module(page, module_query)
            if not mod_res.get("ok"):
                return mod_res

            module_name = mod_res["module_name"]
            section_title, raw_links = await self._extract_week_resources(page, week)

            matched_links = [
                lk for lk in raw_links if matches_material_type(lk["label"], lk["href"], norm_types)
            ]
            # If strict material filter matched nothing inside the week section, fall back to all files in that week
            fallback_all_week = False
            if not matched_links and raw_links and "all" not in norm_types:
                matched_links = raw_links
                fallback_all_week = True

            if not download:
                return {
                    "ok": True,
                    "module_name": module_name,
                    "url": mod_res["url"],
                    "week": week,
                    "section": section_title,
                    "material_types": norm_types,
                    "found_count": len(matched_links),
                    "resources": matched_links[:30],
                }

            if not matched_links:
                return {
                    "ok": False,
                    "module_name": module_name,
                    "url": mod_res["url"],
                    "week": week,
                    "section": section_title,
                    "error": f"Opened **{module_name}**, but found no downloadable {', '.join(norm_types)} files in {section_title}.",
                }

            if dest_folder:
                base_dir = Path(dest_folder).expanduser()
                if not base_dir.is_absolute():
                    base_dir = settings.resolved_downloads() / _safe_folder_name(dest_folder)
            else:
                week_seg = f"Week_{week}" if week is not None else "All_Weeks"
                base_dir = settings.resolved_downloads() / "UCL_Moodle" / _safe_folder_name(module_name) / week_seg
            base_dir.mkdir(parents=True, exist_ok=True)

            downloaded_files: list[dict[str, Any]] = []
            for lk in matched_links[:25]:
                files = await self._download_resource_url(page, lk["href"], lk["label"], base_dir)
                downloaded_files.extend(files)

            paths = [f["path"] for f in downloaded_files]
            return {
                "ok": len(downloaded_files) > 0,
                "module_name": module_name,
                "url": mod_res["url"],
                "week": week,
                "section": section_title,
                "material_types": norm_types,
                "fallback_all_week": fallback_all_week,
                "dest_dir": str(base_dir),
                "downloaded_count": len(downloaded_files),
                "downloaded_files": downloaded_files,
                "saved_path": paths[0] if paths else "",
                "results": [{"name": f["filename"], "path": f["path"], "is_dir": False} for f in downloaded_files],
                "error": "" if downloaded_files else f"Located {len(matched_links)} link(s) in {section_title}, but none yielded a downloadable file.",
            }
        except Exception as exc:
            return {"ok": False, "error": f"Moodle automation error: {exc}"}


moodle_automation = MoodleAutomation()
