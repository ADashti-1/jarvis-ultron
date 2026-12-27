"""Universal Website & Google Workspace URL Resolver.

Resolves natural-language website names, aliases, domains, URLs, and Google Workspace
actions (Gmail, Drive, Docs, Sheets, Slides, Calendar, Meet, Photos, Contacts, YouTube)
into canonical URLs with tab-matching hints for duplicate avoidance.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from datetime import date, timedelta
from typing import Any, Optional

from backend.memory.store import memory_store

CUSTOM_ALIASES_KEY = "custom_site_aliases"

# Canonical site registry: alias -> (url, canonical_label, tab_match_hints)
SITE_CATALOG: dict[str, tuple[str, str, list[str]]] = {
    # ---- Google Workspace ----
    "gmail": ("https://mail.google.com", "Gmail", ["mail.google.com", "gmail"]),
    "google mail": ("https://mail.google.com", "Gmail", ["mail.google.com", "gmail"]),
    "google drive": ("https://drive.google.com/drive/my-drive", "Google Drive", ["drive.google.com", "google drive"]),
    "drive": ("https://drive.google.com/drive/my-drive", "Google Drive", ["drive.google.com", "google drive"]),
    "google docs": ("https://docs.google.com/document/u/0/", "Google Docs", ["docs.google.com/document", "google docs"]),
    "docs": ("https://docs.google.com/document/u/0/", "Google Docs", ["docs.google.com/document", "google docs"]),
    "google sheets": ("https://docs.google.com/spreadsheets/u/0/", "Google Sheets", ["docs.google.com/spreadsheets", "google sheets"]),
    "sheets": ("https://docs.google.com/spreadsheets/u/0/", "Google Sheets", ["docs.google.com/spreadsheets", "google sheets"]),
    "google spreadsheet": ("https://docs.google.com/spreadsheets/u/0/", "Google Sheets", ["docs.google.com/spreadsheets", "google sheets"]),
    "google spreadsheets": ("https://docs.google.com/spreadsheets/u/0/", "Google Sheets", ["docs.google.com/spreadsheets", "google sheets"]),
    "google slides": ("https://docs.google.com/presentation/u/0/", "Google Slides", ["docs.google.com/presentation", "google slides"]),
    "slides": ("https://docs.google.com/presentation/u/0/", "Google Slides", ["docs.google.com/presentation", "google slides"]),
    "google calendar": ("https://calendar.google.com/calendar/u/0/r", "Google Calendar", ["calendar.google.com", "google calendar"]),
    "calendar": ("https://calendar.google.com/calendar/u/0/r", "Google Calendar", ["calendar.google.com", "google calendar"]),
    "google meet": ("https://meet.google.com/", "Google Meet", ["meet.google.com", "google meet"]),
    "meet": ("https://meet.google.com/", "Google Meet", ["meet.google.com", "google meet"]),
    "google photos": ("https://photos.google.com/", "Google Photos", ["photos.google.com", "google photos"]),
    "photos": ("https://photos.google.com/", "Google Photos", ["photos.google.com", "google photos"]),
    "google contacts": ("https://contacts.google.com/", "Google Contacts", ["contacts.google.com", "google contacts"]),
    "contacts": ("https://contacts.google.com/", "Google Contacts", ["contacts.google.com", "google contacts"]),
    "youtube": ("https://www.youtube.com/", "YouTube", ["youtube.com", "youtube"]),
    "yt": ("https://www.youtube.com/", "YouTube", ["youtube.com", "youtube"]),
    "youtube music": ("https://music.youtube.com/", "YouTube Music", ["music.youtube.com", "youtube music"]),
    "google": ("https://www.google.com/", "Google", ["www.google.com", "google"]),
    "google scholar": ("https://scholar.google.com/", "Google Scholar", ["scholar.google.com", "google scholar"]),
    "scholar": ("https://scholar.google.com/", "Google Scholar", ["scholar.google.com", "google scholar"]),
    "google keep": ("https://keep.google.com/", "Google Keep", ["keep.google.com", "google keep"]),
    "google maps": ("https://maps.google.com/", "Google Maps", ["maps.google.com", "google maps"]),
    "maps": ("https://maps.google.com/", "Google Maps", ["maps.google.com", "google maps"]),
    "google translate": ("https://translate.google.com/", "Google Translate", ["translate.google.com", "google translate"]),
    "google colab": ("https://colab.research.google.com/", "Google Colab", ["colab.research.google.com", "colab"]),
    "colab": ("https://colab.research.google.com/", "Google Colab", ["colab.research.google.com", "colab"]),
    "gemini": ("https://gemini.google.com/", "Google Gemini", ["gemini.google.com", "gemini"]),
    # ---- University, Dev & Productivity ----
    "github": ("https://github.com", "GitHub", ["github.com", "github"]),
    "gitlab": ("https://gitlab.com", "GitLab", ["gitlab.com", "gitlab"]),
    "ucl moodle": ("https://moodle.ucl.ac.uk", "UCL Moodle", ["moodle.ucl.ac.uk", "moodle"]),
    "moodle": ("https://moodle.ucl.ac.uk", "UCL Moodle", ["moodle.ucl.ac.uk", "moodle"]),
    "ucl": ("https://www.ucl.ac.uk", "UCL", ["ucl.ac.uk", "ucl"]),
    "ucl portico": ("https://evision.ucl.ac.uk", "UCL Portico", ["evision.ucl.ac.uk", "portico"]),
    "portico": ("https://evision.ucl.ac.uk", "UCL Portico", ["evision.ucl.ac.uk", "portico"]),
    "outlook": ("https://outlook.office.com/mail/", "Outlook", ["outlook.office.com", "outlook.live.com", "outlook"]),
    "outlook web": ("https://outlook.office.com/mail/", "Outlook Web", ["outlook.office.com", "outlook.live.com", "outlook"]),
    "arxiv": ("https://arxiv.org", "arXiv", ["arxiv.org", "arxiv"]),
    "overleaf": ("https://www.overleaf.com", "Overleaf", ["overleaf.com", "overleaf"]),
    "nvidia isaac sim": ("https://docs.isaacsim.omniverse.nvidia.com/latest/index.html", "NVIDIA Isaac Sim Docs", ["isaacsim", "nvidia"]),
    "isaac sim": ("https://docs.isaacsim.omniverse.nvidia.com/latest/index.html", "NVIDIA Isaac Sim Docs", ["isaacsim", "nvidia"]),
    "chatgpt": ("https://chatgpt.com", "ChatGPT", ["chatgpt.com", "chatgpt"]),
    "claude": ("https://claude.ai", "Claude", ["claude.ai", "claude"]),
    "notion": ("https://www.notion.so", "Notion", ["notion.so", "notion"]),
    "figma": ("https://www.figma.com", "Figma", ["figma.com", "figma"]),
    "linkedin": ("https://www.linkedin.com", "LinkedIn", ["linkedin.com", "linkedin"]),
    "reddit": ("https://www.reddit.com", "Reddit", ["reddit.com", "reddit"]),
    "wikipedia": ("https://en.wikipedia.org", "Wikipedia", ["wikipedia.org", "wikipedia"]),
    "stack overflow": ("https://stackoverflow.com", "Stack Overflow", ["stackoverflow.com", "stack overflow"]),
    "stackoverflow": ("https://stackoverflow.com", "Stack Overflow", ["stackoverflow.com", "stack overflow"]),
    "hugging face": ("https://huggingface.co", "Hugging Face", ["huggingface.co", "hugging face"]),
    "huggingface": ("https://huggingface.co", "Hugging Face", ["huggingface.co", "hugging face"]),
    "kaggle": ("https://www.kaggle.com", "Kaggle", ["kaggle.com", "kaggle"]),
    "spotify web": ("https://open.spotify.com", "Spotify Web", ["open.spotify.com", "spotify"]),
    "discord": ("https://discord.com/app", "Discord", ["discord.com", "discord"]),
    "slack": ("https://app.slack.com", "Slack", ["slack.com", "slack"]),
    "whatsapp": ("https://web.whatsapp.com", "WhatsApp Web", ["web.whatsapp.com", "whatsapp"]),
    "whatsapp web": ("https://web.whatsapp.com", "WhatsApp Web", ["web.whatsapp.com", "whatsapp"]),
    "netflix": ("https://www.netflix.com", "Netflix", ["netflix.com", "netflix"]),
    "amazon": ("https://www.amazon.co.uk", "Amazon", ["amazon.", "amazon"]),
    "bbc": ("https://www.bbc.co.uk", "BBC", ["bbc.co.uk", "bbc"]),
    "bbc news": ("https://www.bbc.co.uk/news", "BBC News", ["bbc.co.uk/news", "bbc news"]),
    "x": ("https://x.com", "X", ["x.com"]),
    "twitter": ("https://x.com", "X", ["x.com", "twitter"]),
    "instagram": ("https://www.instagram.com", "Instagram", ["instagram.com", "instagram"]),
    "desmos": ("https://www.desmos.com/calculator", "Desmos", ["desmos.com", "desmos"]),
    "wolfram alpha": ("https://www.wolframalpha.com", "Wolfram Alpha", ["wolframalpha.com", "wolfram"]),
    "leetcode": ("https://leetcode.com", "LeetCode", ["leetcode.com", "leetcode"]),
    "hacker news": ("https://news.ycombinator.com", "Hacker News", ["ycombinator.com", "hacker news"]),
    "hackernews": ("https://news.ycombinator.com", "Hacker News", ["ycombinator.com", "hacker news"]),
    "canvas": ("https://canvas.instructure.com", "Canvas", ["instructure.com", "canvas"]),
}

# Backwards-compatible flat map
KNOWN_SITES: dict[str, str] = {k: v[0] for k, v in SITE_CATALOG.items()}

_BROWSER_QUALIFIER_RE = re.compile(
    r"\b(?:in|on|using)\s+(?:my\s+|a\s+|the\s+)?(?:existing\s+|current\s+|open\s+)?(?:google\s+chrome\s+window|chrome\s+window|google\s+chrome|chrome|browser\s+window|browser|new\s+window|window|new\s+tab|current\s+tab|\w+\s+tab)\b",
    flags=re.IGNORECASE,
)

_WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


def get_custom_site_aliases() -> dict[str, str]:
    raw = memory_store.get_setting(CUSTOM_ALIASES_KEY, "{}")
    try:
        data = json.loads(raw) if isinstance(raw, str) else {}
        if isinstance(data, dict):
            return {str(k).lower().strip(): str(v).strip() for k, v in data.items() if k and v}
    except Exception:
        pass
    return {}


def save_custom_site_alias(alias: str, url: str) -> dict[str, Any]:
    key = alias.strip().lower()
    clean_url = url.strip()
    if not key or not clean_url:
        return {"ok": False, "error": "Alias and URL are required."}
    if not clean_url.startswith(("http://", "https://")):
        clean_url = "https://" + clean_url
    aliases = get_custom_site_aliases()
    aliases[key] = clean_url
    memory_store.set_setting(CUSTOM_ALIASES_KEY, json.dumps(aliases))
    return {"ok": True, "alias": key, "url": clean_url, "total_custom": len(aliases)}


def delete_custom_site_alias(alias: str) -> dict[str, Any]:
    key = alias.strip().lower()
    aliases = get_custom_site_aliases()
    existed = aliases.pop(key, None) is not None
    memory_store.set_setting(CUSTOM_ALIASES_KEY, json.dumps(aliases))
    return {"ok": existed, "alias": key}


def clean_site_target(raw: str) -> str:
    """Strip browser/tab filler words from a natural-language site target."""
    s = raw.strip(" .!?\"'")
    s = _BROWSER_QUALIFIER_RE.sub("", s).strip(" .!?\"'")
    s = re.sub(r"^(?:my|the)\s+", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+(?:website|site|web\s+page|webpage|page|web\s+app|portal)$", "", s, flags=re.IGNORECASE)
    return s.strip(" .!?\"'")


def is_known_website(target: str) -> bool:
    """Return True if target clearly refers to a URL, domain, custom alias, or known website."""
    cleaned = clean_site_target(target)
    low = cleaned.lower()
    if not low:
        return False
    if low.startswith(("http://", "https://")):
        return True
    if low in SITE_CATALOG or low in get_custom_site_aliases():
        return True
    if re.match(r"^(?:www\.)?[a-z0-9][a-z0-9\-]*(?:\.[a-z0-9\-]+)+(?:/\S*)?$", low):
        return True
    return False


def resolve_site(target: str) -> dict[str, Any]:
    """Resolve any URL, domain, custom alias, or natural-language website name."""
    raw = target.strip()
    cleaned = clean_site_target(raw)
    low = cleaned.lower()

    # 1. Custom user aliases
    custom = get_custom_site_aliases()
    if low in custom:
        u = custom[low]
        host = urllib.parse.urlparse(u).netloc.lower()
        return {
            "url": u,
            "label": cleaned,
            "kind": "custom_alias",
            "match_hints": [h for h in (host, low) if h],
        }

    # 2. Built-in site catalog (exact match)
    if low in SITE_CATALOG:
        url, label, hints = SITE_CATALOG[low]
        return {"url": url, "label": label, "kind": "catalog", "match_hints": list(hints)}

    # 3. Direct URL
    if raw.startswith(("http://", "https://")):
        parsed = urllib.parse.urlparse(raw)
        host = parsed.netloc.lower()
        return {
            "url": raw,
            "label": host or raw,
            "kind": "url",
            "match_hints": [host] if host else [raw.lower()],
        }

    # 4. Bare domain (e.g. docs.python.org/3/ or stripe.com)
    if re.match(r"^(?:www\.)?[a-z0-9][a-z0-9\-]*(?:\.[a-z0-9\-]+)+(?:/\S*)?$", low):
        url = "https://" + cleaned
        host = urllib.parse.urlparse(url).netloc.lower()
        return {
            "url": url,
            "label": host,
            "kind": "domain",
            "match_hints": [host, host.replace("www.", "")],
        }

    # 5. Fuzzy substring match on built-in catalog for multi-word phrases (e.g. "ucl moodle portal")
    for alias, (url, label, hints) in sorted(SITE_CATALOG.items(), key=lambda kv: -len(kv[0])):
        if len(alias) >= 4 and (alias == low or re.search(rf"\b{re.escape(alias)}\b", low)):
            return {"url": url, "label": label, "kind": "catalog_fuzzy", "match_hints": list(hints)}

    # 6. Fallback: Google Search URL for arbitrary natural-language site/topic
    q = urllib.parse.quote_plus(cleaned or raw)
    return {
        "url": f"https://www.google.com/search?q={q}",
        "label": cleaned or raw,
        "kind": "search_fallback",
        "match_hints": [low] if low else [],
    }


def resolve_url_or_site(target: str) -> str:
    """Backwards-compatible helper returning only the resolved URL string."""
    return resolve_site(target)["url"]


def _parse_calendar_date(date_hint: str, today: Optional[date] = None) -> Optional[date]:
    ref = today or date.today()
    h = (date_hint or "").strip().lower()
    if not h or h == "today":
        return ref
    if h == "tomorrow":
        return ref + timedelta(days=1)
    if h == "yesterday":
        return ref - timedelta(days=1)
    if re.match(r"^\d{4}-\d{2}-\d{2}$", h):
        try:
            y, m, d = (int(x) for x in h.split("-"))
            return date(y, m, d)
        except Exception:
            return None
    # "next monday", "friday", etc.
    for day_name, wd in _WEEKDAYS.items():
        if day_name in h:
            delta = (wd - ref.weekday()) % 7
            if delta == 0 or "next " in h:
                delta = delta + 7 if delta == 0 else delta
            return ref + timedelta(days=delta)
    return None


def resolve_google_workspace_url(
    service: str,
    action: str = "open",
    query: str = "",
    date_hint: str = "",
) -> dict[str, Any]:
    """Build the exact Google Workspace URL for natural-language actions."""
    svc_raw = service.strip().lower()
    svc_map = {
        "mail": "gmail",
        "email": "gmail",
        "gmail": "gmail",
        "google mail": "gmail",
        "drive": "drive",
        "google drive": "drive",
        "docs": "docs",
        "doc": "docs",
        "document": "docs",
        "google docs": "docs",
        "google doc": "docs",
        "sheets": "sheets",
        "sheet": "sheets",
        "spreadsheet": "sheets",
        "spreadsheets": "sheets",
        "google sheets": "sheets",
        "google sheet": "sheets",
        "slides": "slides",
        "slide": "slides",
        "presentation": "slides",
        "google slides": "slides",
        "calendar": "calendar",
        "google calendar": "calendar",
        "meet": "meet",
        "google meet": "meet",
        "photos": "photos",
        "google photos": "photos",
        "contacts": "contacts",
        "google contacts": "contacts",
        "youtube": "youtube",
        "yt": "youtube",
    }
    svc = svc_map.get(svc_raw, svc_raw)
    act = (action or "open").strip().lower()
    q = (query or "").strip()
    q_enc = urllib.parse.quote_plus(q) if q else ""

    if svc == "gmail":
        if act == "search" and q:
            url = f"https://mail.google.com/mail/u/0/#search/{q_enc}"
        elif act in ("compose", "new", "create"):
            url = "https://mail.google.com/mail/u/0/#inbox?compose=new"
        elif act == "sent":
            url = "https://mail.google.com/mail/u/0/#sent"
        else:
            url = "https://mail.google.com/mail/u/0/#inbox"
        return {"ok": True, "service": "gmail", "action": act, "url": url, "label": "Gmail", "match_hints": ["mail.google.com", "gmail"]}

    if svc == "drive":
        if act == "search" and q:
            url = f"https://drive.google.com/drive/search?q={q_enc}"
        elif act == "recent":
            url = "https://drive.google.com/drive/recent"
        elif act == "shared":
            url = "https://drive.google.com/drive/shared-with-me"
        else:
            url = "https://drive.google.com/drive/my-drive"
        return {"ok": True, "service": "drive", "action": act, "url": url, "label": "Google Drive", "match_hints": ["drive.google.com", "google drive"]}

    if svc == "docs":
        if act in ("new", "create"):
            url = "https://docs.new"
        elif act == "search" and q:
            url = f"https://drive.google.com/drive/search?q={urllib.parse.quote_plus('type:document ' + q)}"
        else:
            url = "https://docs.google.com/document/u/0/"
        return {"ok": True, "service": "docs", "action": act, "url": url, "label": "Google Docs", "match_hints": ["docs.google.com/document", "google docs"]}

    if svc == "sheets":
        if act in ("new", "create"):
            url = "https://sheets.new"
        elif act == "search" and q:
            url = f"https://drive.google.com/drive/search?q={urllib.parse.quote_plus('type:spreadsheet ' + q)}"
        else:
            url = "https://docs.google.com/spreadsheets/u/0/"
        return {"ok": True, "service": "sheets", "action": act, "url": url, "label": "Google Sheets", "match_hints": ["docs.google.com/spreadsheets", "google sheets"]}

    if svc == "slides":
        if act in ("new", "create"):
            url = "https://slides.new"
        elif act == "search" and q:
            url = f"https://drive.google.com/drive/search?q={urllib.parse.quote_plus('type:presentation ' + q)}"
        else:
            url = "https://docs.google.com/presentation/u/0/"
        return {"ok": True, "service": "slides", "action": act, "url": url, "label": "Google Slides", "match_hints": ["docs.google.com/presentation", "google slides"]}

    if svc == "calendar":
        if act in ("new", "create"):
            url = "https://calendar.new"
        elif date_hint:
            d_low = date_hint.strip().lower()
            if "week" in d_low:
                url = "https://calendar.google.com/calendar/u/0/r/week"
            elif "month" in d_low:
                url = "https://calendar.google.com/calendar/u/0/r/month"
            else:
                parsed = _parse_calendar_date(d_low)
                if parsed:
                    url = f"https://calendar.google.com/calendar/u/0/r/day/{parsed.year}/{parsed.month}/{parsed.day}"
                else:
                    url = "https://calendar.google.com/calendar/u/0/r"
        else:
            url = "https://calendar.google.com/calendar/u/0/r"
        return {"ok": True, "service": "calendar", "action": act, "url": url, "label": "Google Calendar", "match_hints": ["calendar.google.com", "google calendar"]}

    if svc == "meet":
        url = "https://meet.new" if act in ("new", "create") else "https://meet.google.com/"
        return {"ok": True, "service": "meet", "action": act, "url": url, "label": "Google Meet", "match_hints": ["meet.google.com", "google meet"]}

    if svc == "photos":
        url = f"https://photos.google.com/search/{urllib.parse.quote(q)}" if (act == "search" and q) else "https://photos.google.com/"
        return {"ok": True, "service": "photos", "action": act, "url": url, "label": "Google Photos", "match_hints": ["photos.google.com", "google photos"]}

    if svc == "contacts":
        url = f"https://contacts.google.com/search/{urllib.parse.quote(q)}" if (act == "search" and q) else "https://contacts.google.com/"
        return {"ok": True, "service": "contacts", "action": act, "url": url, "label": "Google Contacts", "match_hints": ["contacts.google.com", "google contacts"]}

    if svc == "youtube":
        url = f"https://www.youtube.com/results?search_query={q_enc}" if (act == "search" and q) else "https://www.youtube.com/"
        return {"ok": True, "service": "youtube", "action": act, "url": url, "label": "YouTube", "match_hints": ["youtube.com", "youtube"]}

    # Fallback to universal site resolver
    resolved = resolve_site(service)
    return {
        "ok": True,
        "service": svc,
        "action": act,
        "url": resolved["url"],
        "label": resolved["label"],
        "match_hints": resolved["match_hints"],
    }


def list_known_sites() -> dict[str, Any]:
    """Return built-in catalog + user custom aliases."""
    custom = get_custom_site_aliases()
    builtin = {k: {"url": v[0], "label": v[1]} for k, v in SITE_CATALOG.items()}
    return {"builtin": builtin, "custom": custom, "total": len(builtin) + len(custom)}
