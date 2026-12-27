"""Natural-Language Command Normalization, Synonyms, Hedges, Negations & Alternatives.

Makes JARVIS command & multi-task recognition flexible and conversational:
- Handles polite prefixes & hedges: "maybe", "perhaps", "could you", "can you", "please",
  "try to", "just", "go ahead and", "hey jarvis", "if possible", etc.
- Handles natural verb synonyms: "pull up" -> "open", "look for" -> "find", "sum up"/"recap" -> "summarise",
  "put on" -> "play", "write back" -> "reply", "quit"/"exit" -> "close", "screengrab"/"snap" -> "screenshot", etc.
- Handles conjunctions & multi-task connectors: "and", "as well as", "also", "plus", "along with",
  "in addition", "oh and", "by the way", "then", "afterwards", "followed by", etc.
- Handles negations: "not", "don't", "do not", "never", "without", "except", "no need to", "forget", "leave out".
- Handles alternatives/fallbacks: "or", "otherwise", "if not", "if that fails", "alternatively", "else".
"""
from __future__ import annotations

import re
from typing import Optional

# Shared rich action-verb pattern (canonical + conversational synonyms)
ACTION_VERB_WORDS = (
    r"open|launch|start|run|boot(?:\s+up)?|fire\s+up|pull\s+up|bring\s+up|pop\s+open|load(?:\s+up)?|"
    r"head\s+to|hop\s+on|go\s+to|visit|navigate(?:\s+to)?|"
    r"check|find|search(?:\s+for)?|locate|look\s+(?:for|up)|dig\s+up|track\s+down|grab|fetch|get|"
    r"read|download|extract|"
    r"summari[sz]e|sum\s+up|recap|tl;?dr|brief\s+me\s+on|give\s+me\s+(?:the\s+gist|an?\s+overview)\s+of|"
    r"create|make|generate|save|store|export|write(?:\s+back)?|draft|compose|reply|respond|answer|get\s+back\s+to|forward|"
    r"move|copy|rename|delete|remove|organi[sz]e|"
    r"play|put\s+on|queue(?:\s+up)?|listen\s+to|blast|pause|resume|skip|switch(?:\s+to)?|"
    r"close|quit|exit|shut(?:\s+down)?|kill|minimi[sz]e|maximi[sz]e|focus|"
    r"click|press|right[- ]?click|double[- ]?click|scroll|zoom|"
    r"screenshot|screengrab|snap|capture|record|film|"
    r"inspect|compare|tell|ask|prompt|show\s+me|list|remember|send|fill|select|repeat|leave|"
    r"don'?t|do\s+not|not|never|avoid|skip|forget|ignore"
)

ACTION_VERB_RE = re.compile(rf"\b(?:{ACTION_VERB_WORDS})\b", flags=re.IGNORECASE)


def _mask_quotes(text: str) -> tuple[str, list[str]]:
    quotes: list[str] = []

    def _hide(m: re.Match[str]) -> str:
        quotes.append(m.group(0))
        return f"__Q_{len(quotes) - 1}__"

    return re.sub(r'"[^"]*"|\'[^\']*\'', _hide, text), quotes


def _unmask_quotes(text: str, quotes: list[str]) -> str:
    out = text
    for idx, val in enumerate(quotes):
        out = out.replace(f"__Q_{idx}__", val)
    return out


_LEADING_FILLERS = [
    # Wake words / greetings
    r"^(?:hey|hi|hello|ok|okay|yo)?\s*(?:jarvis|ultron)\b[,:\s]*",
    # Polite requests / intent frames
    r"^(?:please|kindly)\b[,:\s]*",
    r"^(?:could|can|would|will)\s+you\s+(?:please\s+|kindly\s+|maybe\s+|perhaps\s+|possibly\s+|just\s+)?",
    r"^(?:i\s+(?:want|need)\s+you\s+to|i'?d\s+like\s+you\s+to|let'?s)\s+",
    # Hedges / softeners
    r"^(?:maybe|perhaps|possibly|probably|actually|basically|honestly|just|quickly|briefly)\b[,:\s]*",
    r"^(?:go\s+ahead\s+and|try\s+(?:to|and)|be\s+sure\s+to|make\s+sure\s+to|feel\s+free\s+to)\s+",
]

_TRAILING_FILLERS = [
    r"[,:\s]+(?:please|thanks|thank\s+you|if\s+possible|if\s+you\s+can|when\s+you\s+can|for\s+me|maybe|perhaps)\s*[.!?]*$",
]


def strip_conversational_fillers(text: str) -> str:
    """Remove polite wrappers, wake words, and hedges ('maybe', 'could you', 'please', 'just', 'try to')
    while preserving quoted strings and core intent."""
    if not text:
        return ""
    masked, quotes = _mask_quotes(text.strip())
    # Iterate until stable (handles stacked fillers like "Hey Jarvis, maybe could you please just ...")
    for _ in range(5):
        prev = masked
        for pat in _LEADING_FILLERS:
            masked = re.sub(pat, "", masked, flags=re.IGNORECASE).strip()
        for pat in _TRAILING_FILLERS:
            masked = re.sub(pat, "", masked, flags=re.IGNORECASE).strip()
        if masked == prev:
            break
    return _unmask_quotes(masked, quotes).strip()


# Leading verb synonym replacements -> canonical JARVIS verbs
_VERB_SYNONYM_RULES: list[tuple[str, str]] = [
    (r"^(?:pull\s+up|bring\s+up|fire\s+up|boot(?:\s+up)?|pop\s+open|load(?:\s+up)?|head\s+(?:over\s+)?to|hop\s+on(?:to)?)\s+", "open "),
    (r"^(?:look\s+for|look\s+up|dig\s+up|track\s+down|hunt\s+for|search\s+out|fetch|grab)\s+", "find "),
    (r"^(?:sum\s+up|recap|tl;?dr|brief\s+me\s+on|give\s+me\s+(?:the\s+gist|an?\s+overview|a\s+summary)\s+of)\s+", "summarise "),
    (r"^(?:put\s+on|queue(?:\s+up)?|listen\s+to|blast)\s+", "play "),
    (r"^(?:write\s+back|get\s+back\s+to|answer)\b", "reply"),
    (r"^(?:quit|exit|shut\s+down|kill)\s+", "close "),
    (r"^(?:take\s+a\s+snap|screengrab|grab\s+a\s+screenshot|snap\s+(?:my\s+|the\s+)?screen)\b", "take a screenshot"),
    (r"^(?:film|capture\s+video\s+of)\s+", "record "),
    (r"^(?:store|export)\s+", "save "),
]


def normalize_verb_synonyms(clause: str) -> str:
    """Normalize conversational verb synonyms at the start of a clause into canonical command verbs."""
    if not clause:
        return ""
    cleaned = strip_conversational_fillers(clause)
    masked, quotes = _mask_quotes(cleaned)
    for pat, repl in _VERB_SYNONYM_RULES:
        new_masked = re.sub(pat, repl, masked, count=1, flags=re.IGNORECASE)
        if new_masked != masked:
            masked = new_masked
            break
    return _unmask_quotes(masked, quotes).strip()


_NEGATION_PREFIX_RE = re.compile(
    r"^(?:(?:but|and)\s+)?(?:actually\s+)?(?:please\s+)?"
    r"(?:don'?t|do\s+not|never|not|no\s+need\s+to|avoid|without|except(?:\s+for)?|leave\s+out|omit|forget(?:\s+about)?|ignore|skip)\b"
    r"[,:\s]*(.+)$",
    flags=re.IGNORECASE,
)


def detect_negation(clause: str) -> tuple[bool, str]:
    """Detect whether a clause is negated ('don't open Spotify', 'not Outlook', 'no need to check Drive').

    Returns (is_negated, target_text_without_negation).
    """
    t = strip_conversational_fillers(clause)
    if re.match(r"^skip\s+(?:this|the|current)?\s*(?:song|track)\b", t, flags=re.IGNORECASE):
        return False, t
    m = _NEGATION_PREFIX_RE.match(t)
    if not m:
        return False, t
    inner = m.group(1).strip(" .!?")
    return True, inner


_ALT_SPLIT_RE = re.compile(
    r"(?:,?\s+(?:otherwise|if\s+not|if\s+that\s+fails|alternatively|else)\s+|\s+or\s+(?:else\s+)?)",
    flags=re.IGNORECASE,
)


def split_alternative_or(clause: str) -> tuple[str, Optional[str]]:
    """Split '<primary> or <fallback>' / '<primary>, otherwise <fallback>' into (primary, fallback).

    Preserves quoted strings and inherits the leading verb when the fallback is just a noun
    (e.g. 'Open Chrome or Edge' -> ('Open Chrome', 'open Edge')).
    """
    masked, quotes = _mask_quotes(clause.strip())
    # Do not split common idioms like "yes or no", "more or less", "one or two"
    if re.search(r"\b(?:yes\s+or\s+no|more\s+or\s+less|one\s+or\s+two|true\s+or\s+false)\b", masked, flags=re.IGNORECASE):
        return clause.strip(), None

    parts = _ALT_SPLIT_RE.split(masked, maxsplit=1)
    if len(parts) < 2:
        return clause.strip(), None

    primary = _unmask_quotes(parts[0].strip(" ,.!?"), quotes)
    fallback = _unmask_quotes(parts[1].strip(" ,.!?"), quotes)
    if not primary or not fallback:
        return clause.strip(), None

    # If fallback has no leading action verb, inherit primary's leading verb
    # e.g. "Open Chrome or Edge" -> fallback becomes "open Edge"
    # e.g. "Check Gmail or Outlook" -> fallback becomes "check Outlook"
    # e.g. "Play Spotify or YouTube Music" -> fallback becomes "play YouTube Music"
    if not ACTION_VERB_RE.match(fallback):
        m_verb = re.match(r"^(" + ACTION_VERB_WORDS + r")\s+", primary, flags=re.IGNORECASE)
        if m_verb:
            fallback = f"{m_verb.group(1)} {fallback}"

    return primary, fallback
