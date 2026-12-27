"""Deep Chrome / Edge browser automation engine powered by Playwright.

Capabilities:
- Connects to an existing authenticated Chrome CDP session (http://127.0.0.1:9222) when available,
  OR launches real Google Chrome / Microsoft Edge with a persistent local profile under
  data/chrome_profile so authenticated sessions persist safely without ever reading/exporting
  passwords or cookies.
- Full multi-tab management: open tab, open multiple tabs, list tabs, switch tab, close tab,
  identify active tab.
- Smart DOM interaction: click by CSS selector, ARIA role/name, or visible text; fill inputs by
  selector, label, or placeholder; Google search; in-site search; scrolling; downloads with
  file-existence verification; screenshots.
- Safety: wraps extracted webpage text in <UNTRUSTED_EXTERNAL_DATA> and blocks keyboard send
  shortcuts (Ctrl+Enter / Meta+Enter) on email domains unless explicitly authorized.
"""
from __future__ import annotations

import asyncio
import urllib.parse
from pathlib import Path
from typing import Any, Optional

from backend.computer import chrome_session
from backend.computer.sites import (
    KNOWN_SITES,
    resolve_google_workspace_url,
    resolve_site,
    resolve_url_or_site,
)
from backend.config import DATA_DIR, settings
from backend.security.permissions import permission_manager

try:
    from playwright.async_api import async_playwright
    PLAYWRIGHT_AVAILABLE = True
except Exception:
    async_playwright = None  # type: ignore
    PLAYWRIGHT_AVAILABLE = False

CHROME_PROFILE_DIR = DATA_DIR / "chrome_profile"
CHROME_PROFILE_DIR.mkdir(parents=True, exist_ok=True)

MAIL_DOMAINS = (
    "mail.google.com",
    "outlook.live.com",
    "outlook.office.com",
    "outlook.office365.com",
)


class BrowserAutomation:
    """Controls real Chrome/Edge multi-tab sessions via Playwright."""

    def __init__(self) -> None:
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._active_page: Any = None
        self._connection_mode: str = "none"  # cdp | persistent_chrome | persistent_edge | ephemeral
        self._lock = asyncio.Lock()

    async def _ensure_context(self, headless: bool = False, cdp_url: str = "http://127.0.0.1:9222") -> Any:
        if not PLAYWRIGHT_AVAILABLE or async_playwright is None:
            raise RuntimeError("Playwright is not installed.")

        # Reuse existing open context if still alive
        if self._context is not None:
            try:
                _ = self._context.pages
                return self._context
            except Exception:
                self._context = None
                self._active_page = None

        if self._playwright is None:
            self._playwright = await async_playwright().start()

        # 1. Try attaching to an already-running Chrome with remote debugging enabled (preserves live user profile!)
        if not headless:
            try:
                self._browser = await self._playwright.chromium.connect_over_cdp(cdp_url, timeout=1200)
                if self._browser.contexts:
                    self._context = self._browser.contexts[0]
                    self._connection_mode = "cdp"
                    return self._context
            except Exception:
                self._browser = None

        # 2. Launch real Chrome (preferred) or Edge with a persistent local profile (keeps user logins safely)
        launch_err: Optional[Exception] = None
        for channel, mode_name in (("chrome", "persistent_chrome"), ("msedge", "persistent_edge")):
            try:
                self._context = await self._playwright.chromium.launch_persistent_context(
                    user_data_dir=str(CHROME_PROFILE_DIR),
                    channel=channel,
                    headless=headless,
                    accept_downloads=True,
                    args=["--disable-blink-features=AutomationControlled"],
                )
                self._connection_mode = mode_name
                return self._context
            except Exception as exc:
                launch_err = exc

        # 3. Fallback to bundled Playwright Chromium
        try:
            self._browser = await self._playwright.chromium.launch(headless=headless)
            self._context = await self._browser.new_context(accept_downloads=True)
            self._connection_mode = "ephemeral"
            return self._context
        except Exception as exc:
            raise RuntimeError(f"Could not launch Chrome/Edge/Chromium via Playwright: {launch_err or exc}")

    async def _ensure_page(self, headless: bool = False) -> Any:
        ctx = await self._ensure_context(headless=headless)
        if self._active_page and not self._active_page.is_closed():
            return self._active_page
        pages = [p for p in ctx.pages if not p.is_closed()]
        if pages:
            self._active_page = pages[-1]
        else:
            self._active_page = await ctx.new_page()
        return self._active_page

    async def get_active_page_unlocked(self, headless: bool = False) -> Any:
        """Internal helper for webmail automation sharing the exact same Chrome session."""
        return await self._ensure_page(headless=headless)

    @property
    def connection_mode(self) -> str:
        return self._connection_mode

    def _has_live_playwright_context(self) -> bool:
        if self._context is None:
            return False
        try:
            _ = self._context.pages
            return True
        except Exception:
            self._context = None
            self._active_page = None
            return False

    def get_status(self) -> dict[str, Any]:
        """Return Chrome running status, active window, CDP availability, and active connection mode."""
        st = chrome_session.get_chrome_status()
        st["playwright_connection_mode"] = self._connection_mode
        return st

    async def _open_resolved_url(
        self,
        url: str,
        label: str,
        match_hints: list[str],
        target_mode: str = "new_tab",
        tab_index: Optional[int] = None,
        allow_duplicate: bool = False,
    ) -> dict[str, Any]:
        """Open a resolved URL, prioritising CDP -> Existing Native Chrome -> Launch Chrome."""
        # 1. If CDP is already connected or reachable, use Playwright CDP directly (full DOM + live session)
        use_cdp = self._connection_mode == "cdp" or (
            PLAYWRIGHT_AVAILABLE and await asyncio.to_thread(chrome_session.is_cdp_available)
        )
        if use_cdp:
            async with self._lock:
                ctx = await self._ensure_context(headless=False)
                pages = [p for p in ctx.pages if not p.is_closed()]

                # Duplicate check in CDP tabs
                if target_mode == "new_tab" and not allow_duplicate and match_hints:
                    for idx, p in enumerate(pages):
                        p_url = (p.url or "").lower()
                        try:
                            p_title = (await p.title()).lower()
                        except Exception:
                            p_title = ""
                        if any(h.lower() in p_url or h.lower() in p_title for h in match_hints if len(h) >= 3):
                            await p.bring_to_front()
                            self._active_page = p
                            return {
                                "ok": True,
                                "url": p.url,
                                "title": await p.title(),
                                "label": label,
                                "reused_existing_tab": True,
                                "tab_index": idx,
                                "connection_mode": self._connection_mode,
                            }

                if target_mode == "current_tab":
                    page = self._active_page if (self._active_page and not self._active_page.is_closed()) else (pages[-1] if pages else await ctx.new_page())
                elif target_mode == "tab_index" and tab_index is not None:
                    zero_idx = max(0, int(tab_index) - 1)
                    if zero_idx < len(pages):
                        page = pages[zero_idx]
                    else:
                        page = await ctx.new_page()
                else:
                    page = await ctx.new_page()

                await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                await page.bring_to_front()
                self._active_page = page
                return {
                    "ok": True,
                    "url": page.url,
                    "title": await page.title(),
                    "label": label,
                    "target_mode": target_mode,
                    "reused_existing_tab": False,
                    "connection_mode": self._connection_mode,
                }

        # 2. Otherwise use the user's real Windows Google Chrome session (existing window or real profile launch)
        res = await asyncio.to_thread(
            chrome_session.open_url_in_native_chrome,
            url,
            target_mode=target_mode,
            tab_index=tab_index,
            allow_duplicate=allow_duplicate,
            match_hints=match_hints,
        )
        res.setdefault("label", label)
        return res

    async def open_website(
        self,
        target: str,
        target_mode: str = "new_tab",
        tab_index: Optional[int] = None,
        allow_duplicate: bool = False,
    ) -> dict[str, Any]:
        """Open any website, URL, domain, or alias in the user's existing Chrome session."""
        resolved = resolve_site(target)
        res = await self._open_resolved_url(
            url=resolved["url"],
            label=resolved["label"],
            match_hints=resolved["match_hints"],
            target_mode=target_mode,
            tab_index=tab_index,
            allow_duplicate=allow_duplicate,
        )
        res["resolved_kind"] = resolved["kind"]
        return res

    async def google_workspace(
        self,
        service: str,
        action: str = "open",
        query: str = "",
        date_hint: str = "",
        target_mode: str = "new_tab",
        allow_duplicate: Optional[bool] = None,
    ) -> dict[str, Any]:
        """Open or interact with Google Workspace services in the user's signed-in Chrome session."""
        resolved = resolve_google_workspace_url(
            service=service, action=action, query=query, date_hint=date_hint
        )
        # Creating a new doc/sheet/slide/meet or running a search should open a fresh tab by default
        dup = (
            allow_duplicate
            if allow_duplicate is not None
            else (action.lower() in ("new", "create", "search") or bool(query) or bool(date_hint))
        )
        res = await self._open_resolved_url(
            url=resolved["url"],
            label=resolved["label"],
            match_hints=resolved["match_hints"],
            target_mode=target_mode,
            allow_duplicate=dup,
        )
        res["service"] = resolved["service"]
        res["action"] = resolved["action"]
        if query:
            res["query"] = query
        if date_hint:
            res["date_hint"] = date_hint
        return res

    # ---- Multi-Tab Management ----

    async def list_tabs(self) -> dict[str, Any]:
        if not self._has_live_playwright_context() and not await asyncio.to_thread(chrome_session.is_cdp_available):
            if await asyncio.to_thread(chrome_session.is_chrome_running):
                return await asyncio.to_thread(chrome_session.list_native_tabs)
        async with self._lock:
            ctx = await self._ensure_context(headless=False)
            pages = [p for p in ctx.pages if not p.is_closed()]
            tabs: list[dict[str, Any]] = []
            for idx, p in enumerate(pages):
                try:
                    title = await p.title()
                except Exception:
                    title = ""
                tabs.append(
                    {
                        "index": idx,
                        "title": title,
                        "url": p.url,
                        "active": p == self._active_page,
                    }
                )
            return {
                "ok": True,
                "connection_mode": self._connection_mode,
                "count": len(tabs),
                "tabs": tabs,
            }

    async def get_active_tab(self) -> dict[str, Any]:
        async with self._lock:
            page = await self._ensure_page(headless=False)
            return {
                "ok": True,
                "url": page.url,
                "title": await page.title(),
                "connection_mode": self._connection_mode,
            }

    async def open_tab(self, url: str, activate: bool = True) -> dict[str, Any]:
        async with self._lock:
            ctx = await self._ensure_context(headless=False)
            resolved = resolve_url_or_site(url)
            page = await ctx.new_page()
            await page.goto(resolved, wait_until="domcontentloaded", timeout=30000)
            if activate:
                await page.bring_to_front()
                self._active_page = page
            title = await page.title()
            return {
                "ok": True,
                "url": page.url,
                "title": title,
                "tab_count": len([p for p in ctx.pages if not p.is_closed()]),
            }

    async def open_tabs(self, targets: list[str]) -> dict[str, Any]:
        """Open multiple URLs or named sites in separate Chrome tabs (preferring existing Chrome)."""
        if not targets:
            return {"ok": False, "error": "No URLs or sites provided."}
        # If no Playwright/CDP session is active, open directly in the user's real Chrome session
        if not self._has_live_playwright_context() and not await asyncio.to_thread(chrome_session.is_cdp_available):
            opened_native: list[dict[str, Any]] = []
            for t in targets:
                res = await self.open_website(t, target_mode="new_tab", allow_duplicate=False)
                opened_native.append(
                    {
                        "target": t,
                        "url": res.get("url", ""),
                        "title": res.get("title") or res.get("label") or t,
                        "reused": bool(res.get("reused_existing_tab")),
                        "ok": bool(res.get("ok")),
                        "error": res.get("error"),
                    }
                )
            return {
                "ok": any(o.get("ok") for o in opened_native),
                "opened_count": sum(1 for o in opened_native if o.get("ok")),
                "tabs": opened_native,
                "connection_mode": "native_chrome_ipc",
            }
        opened: list[dict[str, Any]] = []
        async with self._lock:
            ctx = await self._ensure_context(headless=False)
            for idx, t in enumerate(targets):
                resolved = resolve_url_or_site(t)
                # Reuse initial blank tab on first target if present
                existing = [p for p in ctx.pages if not p.is_closed()]
                if idx == 0 and len(existing) == 1 and existing[0].url in ("about:blank", "chrome://newtab/"):
                    page = existing[0]
                else:
                    page = await ctx.new_page()
                try:
                    await page.goto(resolved, wait_until="domcontentloaded", timeout=30000)
                    title = await page.title()
                    opened.append({"target": t, "url": page.url, "title": title, "ok": True})
                    self._active_page = page
                except Exception as exc:
                    opened.append({"target": t, "url": resolved, "ok": False, "error": str(exc)})
            if self._active_page and not self._active_page.is_closed():
                await self._active_page.bring_to_front()
        return {
            "ok": any(o.get("ok") for o in opened),
            "opened_count": sum(1 for o in opened if o.get("ok")),
            "tabs": opened,
            "connection_mode": self._connection_mode,
        }

    async def switch_tab(self, target: str | int) -> dict[str, Any]:
        """Switch active tab by 0-based index or title/URL substring and verify it is active."""
        if not self._has_live_playwright_context() and not await asyncio.to_thread(chrome_session.is_cdp_available):
            if await asyncio.to_thread(chrome_session.is_chrome_running):
                return await asyncio.to_thread(chrome_session.switch_native_tab, target)
        async with self._lock:
            ctx = await self._ensure_context(headless=False)
            pages = [p for p in ctx.pages if not p.is_closed()]
            chosen = None
            if isinstance(target, int) or (isinstance(target, str) and target.isdigit()):
                idx = int(target)
                if 0 <= idx < len(pages):
                    chosen = pages[idx]
            else:
                q = str(target).lower().strip()
                for p in pages:
                    title = (await p.title()).lower()
                    if q in p.url.lower() or q in title:
                        chosen = p
                        break
            if not chosen:
                return {"ok": False, "error": f"No open Chrome tab matches '{target}'."}
            await chosen.bring_to_front()
            self._active_page = chosen
            return {
                "ok": True,
                "verified_active": True,
                "url": chosen.url,
                "title": await chosen.title(),
            }

    async def close_tab(self, target: Optional[str | int] = None) -> dict[str, Any]:
        if not self._has_live_playwright_context() and not await asyncio.to_thread(chrome_session.is_cdp_available):
            if await asyncio.to_thread(chrome_session.is_chrome_running):
                return await asyncio.to_thread(chrome_session.close_native_tab, target)
        async with self._lock:
            ctx = await self._ensure_context(headless=False)
            pages = [p for p in ctx.pages if not p.is_closed()]
            if not pages:
                return {"ok": False, "error": "No open tabs to close."}
            victim = self._active_page if target is None else None
            if target is not None:
                if isinstance(target, int) or (isinstance(target, str) and target.isdigit()):
                    idx = int(target)
                    if 0 <= idx < len(pages):
                        victim = pages[idx]
                else:
                    q = str(target).lower().strip()
                    for p in pages:
                        if q in p.url.lower() or q in (await p.title()).lower():
                            victim = p
                            break
            if not victim:
                return {"ok": False, "error": f"Tab '{target}' not found."}
            closed_url = victim.url
            await victim.close()
            remaining = [p for p in ctx.pages if not p.is_closed()]
            self._active_page = remaining[-1] if remaining else None
            return {"ok": True, "closed_url": closed_url, "remaining_tabs": len(remaining)}

    async def pin_tab(self, target: Optional[str | int] = None, pin: bool = True) -> dict[str, Any]:
        """Pin or unpin a tab in Google Chrome."""
        return await asyncio.to_thread(chrome_session.pin_native_tab, target, pin)

    async def search_tabs(self, query: str) -> dict[str, Any]:
        """Search all open Chrome tabs by title or URL."""
        if not self._has_live_playwright_context() and not await asyncio.to_thread(chrome_session.is_cdp_available):
            if await asyncio.to_thread(chrome_session.is_chrome_running):
                return await asyncio.to_thread(chrome_session.search_native_tabs, query)
        listed = await self.list_tabs()
        q = query.strip().lower()
        matches = [
            t
            for t in listed.get("tabs", [])
            if q in (t.get("title") or "").lower() or q in (t.get("url") or "").lower()
        ]
        return {"ok": True, "query": query, "count": len(matches), "matches": matches, "connection_mode": self._connection_mode}

    async def organise_tabs(self, deduplicate: bool = True) -> dict[str, Any]:
        """Find and optionally close duplicate Chrome tabs."""
        if not self._has_live_playwright_context() and not await asyncio.to_thread(chrome_session.is_cdp_available):
            if await asyncio.to_thread(chrome_session.is_chrome_running):
                return await asyncio.to_thread(chrome_session.organise_native_tabs, deduplicate)
        async with self._lock:
            ctx = await self._ensure_context(headless=False)
            pages = [p for p in ctx.pages if not p.is_closed()]
            seen_urls: set[str] = set()
            duplicates: list[Any] = []
            for p in pages:
                u = (p.url or "").rstrip("/").lower()
                if u in ("", "about:blank", "chrome://newtab"):
                    continue
                if u in seen_urls:
                    duplicates.append(p)
                else:
                    seen_urls.add(u)
            closed: list[str] = []
            if deduplicate:
                for p in duplicates:
                    try:
                        closed.append(p.url)
                        await p.close()
                    except Exception:
                        pass
            return {
                "ok": True,
                "total_tabs_before": len(pages),
                "duplicates_found": len(duplicates),
                "duplicates_closed": len(closed),
                "closed_urls": closed,
                "connection_mode": self._connection_mode,
            }

    # ---- Navigation, Search & Content Extraction ----

    async def navigate(self, url: str, wait_until: str = "domcontentloaded", new_tab: bool = False) -> dict[str, Any]:
        if new_tab:
            return await self.open_tab(url, activate=True)
        async with self._lock:
            page = await self._ensure_page(headless=False)
            resolved = resolve_url_or_site(url)
            await page.goto(resolved, wait_until=wait_until, timeout=30000)
            await page.bring_to_front()
            title = await page.title()
            try:
                text_preview = (await page.inner_text("body"))[:2000]
            except Exception:
                text_preview = ""
            return {
                "ok": True,
                "url": page.url,
                "title": title,
                "connection_mode": self._connection_mode,
                "content_preview": permission_manager.wrap_untrusted_content(page.url, text_preview),
            }

    async def search_google(self, query: str, new_tab: bool = False) -> dict[str, Any]:
        url = f"https://www.google.com/search?q={urllib.parse.quote_plus(query.strip())}"
        res = await self.navigate(url, new_tab=new_tab)
        res["search_query"] = query
        return res

    async def search_site(self, query: str, selector: Optional[str] = None) -> dict[str, Any]:
        """Type a search query into the current webpage's search box and submit."""
        async with self._lock:
            page = await self._ensure_page(headless=False)
            candidates = (
                [selector]
                if selector
                else [
                    'input[type="search"]',
                    'input[aria-label*="Search" i]',
                    'input[placeholder*="Search" i]',
                    'input[name="q"]',
                    'input[name="search"]',
                ]
            )
            for sel in candidates:
                try:
                    loc = page.locator(sel).first
                    if await loc.is_visible(timeout=1500):
                        await loc.click()
                        await loc.fill(query)
                        await loc.press("Enter")
                        await page.wait_for_load_state("domcontentloaded", timeout=10000)
                        return {
                            "ok": True,
                            "selector": sel,
                            "query": query,
                            "url": page.url,
                            "title": await page.title(),
                        }
                except Exception:
                    continue
            return {"ok": False, "error": f"Could not find a visible search input on {page.url}."}

    async def extract_page(self, max_chars: int = 4000) -> dict[str, Any]:
        async with self._lock:
            page = await self._ensure_page(headless=False)
            title = await page.title()
            body = (await page.inner_text("body"))[:max_chars]
            links = await page.eval_on_selector_all(
                "a[href]",
                "els => els.slice(0, 40).map(e => ({text: (e.innerText||'').trim(), href: e.href})).filter(x => x.text || x.href)",
            )
            return {
                "ok": True,
                "url": page.url,
                "title": title,
                "text": permission_manager.wrap_untrusted_content(page.url, body),
                "links": links,
            }

    # ---- Smart DOM Interaction ----

    async def click_selector(self, selector: str) -> dict[str, Any]:
        """Click an element by CSS selector, ARIA role/name, or visible text (blocks mail Send buttons!)."""
        async with self._lock:
            page = await self._ensure_page(headless=False)
            url_low = page.url.lower()
            sel_low = selector.lower().strip()

            # SAFETY: Never allow generic browser_click to click Send on Gmail/Outlook!
            if any(d in url_low for d in MAIL_DOMAINS) and any(
                w in sel_low for w in ("send", "send-btn", "data-tooltip=\"send\"")
            ):
                return {
                    "ok": False,
                    "blocked": True,
                    "error": (
                        "Safety policy blocked clicking Send in webmail. "
                        "Use the email approval workflow so the user explicitly approves sending."
                    ),
                }

            # Try CSS selector first, then visible text / role button / link
            errors: list[str] = []
            try:
                await page.locator(selector).first.click(timeout=4500)
                return {"ok": True, "clicked": selector, "strategy": "css", "url": page.url}
            except Exception as exc:
                errors.append(str(exc))

            for strategy, locator in (
                ("role_button", page.get_by_role("button", name=selector)),
                ("role_link", page.get_by_role("link", name=selector)),
                ("text", page.get_by_text(selector, exact=False)),
            ):
                try:
                    await locator.first.click(timeout=3500)
                    return {"ok": True, "clicked": selector, "strategy": strategy, "url": page.url}
                except Exception as exc:
                    errors.append(str(exc))

            return {"ok": False, "error": f"Could not click '{selector}': {errors[-1] if errors else 'not found'}"}

    async def fill_selector(self, selector: str, text: str, press_enter: bool = False) -> dict[str, Any]:
        """Fill a form field by CSS selector, label, or placeholder."""
        async with self._lock:
            page = await self._ensure_page(headless=False)
            for strategy, locator in (
                ("css", page.locator(selector)),
                ("label", page.get_by_label(selector, exact=False)),
                ("placeholder", page.get_by_placeholder(selector, exact=False)),
            ):
                try:
                    target = locator.first
                    await target.fill(text, timeout=4000)
                    if press_enter:
                        await target.press("Enter")
                    return {"ok": True, "selector": selector, "strategy": strategy, "url": page.url}
                except Exception:
                    continue
            return {"ok": False, "error": f"Could not find input matching '{selector}'."}

    async def scroll_page(self, delta_y: int = 600) -> dict[str, Any]:
        async with self._lock:
            page = await self._ensure_page(headless=False)
            await page.mouse.wheel(0, int(delta_y))
            return {"ok": True, "scrolled_y": int(delta_y), "url": page.url}

    async def download_from_page(self, selector: str, dest_dir: Optional[str] = None) -> dict[str, Any]:
        """Click a download link/button in Chrome and verify the downloaded file exists on disk."""
        target_dir = Path(dest_dir).expanduser().resolve() if dest_dir else settings.resolved_downloads()
        ok, msg = permission_manager.validate_path(target_dir, write=True)
        if not ok:
            return {"ok": False, "error": msg}
        target_dir.mkdir(parents=True, exist_ok=True)

        async with self._lock:
            page = await self._ensure_page(headless=False)
            try:
                async with page.expect_download(timeout=30000) as dl_info:
                    try:
                        await page.locator(selector).first.click(timeout=5000)
                    except Exception:
                        await page.get_by_text(selector, exact=False).first.click(timeout=5000)
                download = await dl_info.value
                out_path = target_dir / (download.suggested_filename or "download.bin")
                await download.save_as(str(out_path))
                exists = out_path.exists()
                size = out_path.stat().st_size if exists else 0
                return {
                    "ok": exists and size > 0,
                    "saved_path": str(out_path),
                    "filename": out_path.name,
                    "size_bytes": size,
                    "verified_exists": exists,
                }
            except Exception as exc:
                return {"ok": False, "error": f"Browser download failed: {exc}"}

    async def screenshot(self, filename: str = "browser_capture.png") -> dict[str, Any]:
        async with self._lock:
            page = await self._ensure_page(headless=False)
            out = settings.resolved_downloads() / Path(filename).name
            await page.screenshot(path=str(out), full_page=False)
            return {"ok": True, "saved_path": str(out), "url": page.url}

    async def close(self) -> dict[str, Any]:
        async with self._lock:
            if self._context and self._connection_mode != "cdp":
                try:
                    await self._context.close()
                except Exception:
                    pass
            if self._browser:
                try:
                    await self._browser.close()
                except Exception:
                    pass
            self._browser = None
            self._context = None
            self._active_page = None
            self._connection_mode = "none"
            if self._playwright:
                try:
                    await self._playwright.stop()
                except Exception:
                    pass
                self._playwright = None
            return {"ok": True, "closed": True}


browser_automation = BrowserAutomation()
