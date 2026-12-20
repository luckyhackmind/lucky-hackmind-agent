"""Automatic checks on what Claude wrote, BEFORE anything is formatted or posted.

These enforce your content rules in code, not just in the prompt:
  * no CVE IDs that are not in the source material
  * no statistics (percentages, money, big numbers) that are not in the sources
  * no URLs written by the model (links are inserted by code from the sources)
  * no long phrases copied from the source text (own-words summaries only)
  * no exploit code / attack commands
"""
from __future__ import annotations

import re
from typing import Any

from .research import CVE_RE

URL_RE = re.compile(r"https?://|www\.[a-z0-9-]+\.[a-z]", re.IGNORECASE)
# numbers that look like facts: 2+ digits, decimals, %, money, "3 million"
NUMBER_RE = re.compile(r"(?<![A-Za-z\-])(\$?\d[\d,]*(?:\.\d+)?%?)(?![A-Za-z])")
WORD_RE = re.compile(r"[a-z0-9']+")

ATTACK_PATTERNS = [
    r"```", r"\bmsfvenom\b", r"\bmeterpreter\b", r"\bshellcode\b", r"\breverse shell\b",
    r"\bbind shell\b", r"\bnc\s+-[a-z]*e\b", r"\bpython3?\s+-c\b", r"\bpowershell\s+-(?:enc|e|nop)\b",
    r"\bsqlmap\s+-", r"'\s*or\s*'1'\s*=\s*'1", r"<script>", r"\bsudo\s+\S+", r"\bcurl\s+-", r"\bwget\s+http",
    r"\bchmod\s+\+x\b", r"\bexploit code\b.*\bhere\b",
]
ATTACK_RE = re.compile("|".join(ATTACK_PATTERNS), re.IGNORECASE)

SMALL_NUMBER_OK = {str(i) for i in range(0, 13)}


def _strings(obj: Any, path: str = "") -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if isinstance(obj, str):
        out.append((path, obj))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            out.extend(_strings(v, f"{path}.{k}" if path else k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.extend(_strings(v, f"{path}[{i}]"))
    return out


def _norm_number(tok: str) -> str:
    return tok.replace(",", "").replace("$", "").rstrip("%")


TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9'\u2019]*")


def _tokens(text: str) -> list[str]:
    """Words for the copy check. A run of Capitalised words / numbers
    ("Section 702", "Foreign Intelligence Surveillance Act", "Claude Code") is
    one token: a name has to be repeated exactly, so it must not count as copying."""
    out: list[str] = []
    run: list[str] = []
    for w in TOKEN_RE.findall(text):
        if w[0].isupper() or w.isdigit():
            run.append(w)
            continue
        if run:
            out.append("_".join(run).lower())
            run = []
        out.append(w.lower())
    if run:
        out.append("_".join(run).lower())
    return out


def _ngrams(text: str, n: int) -> set[tuple[str, ...]]:
    words = _tokens(text)
    return {tuple(words[i:i + n]) for i in range(len(words) - n + 1)}


def check_components(components: dict[str, Any], source_text: str, allowed_numbers: set[str] | None = None,
                     copy_text: str | None = None, copy_ngram: int = 10) -> list[str]:
    """Return a list of human-readable problems. Empty list = passed.

    source_text: everything the model was given (facts may come from here).
    copy_text:   third-party text (articles, repo descriptions) that must not
                 be copied word-for-word. Defaults to source_text.
    """
    problems: list[str] = []
    allowed_numbers = set(allowed_numbers or set())
    src_cves = {c.upper() for c in CVE_RE.findall(source_text)}
    src_numbers = {_norm_number(t) for t in NUMBER_RE.findall(source_text)}
    src_ngrams = _ngrams(source_text if copy_text is None else copy_text, copy_ngram)

    for path, text in _strings(components):
        if path.startswith("hashtags"):
            if not re.fullmatch(r"#[A-Za-z][A-Za-z0-9_]{1,40}", text.strip()):
                problems.append(f"{path}: invalid hashtag {text!r}")
            continue
        for cve in CVE_RE.findall(text):
            if cve.upper() not in src_cves:
                problems.append(f"{path}: CVE {cve} is not in the source material (possible invented fact)")
        if URL_RE.search(text):
            problems.append(f"{path}: contains a URL; links are added automatically, remove it")
        for tok in NUMBER_RE.findall(text):
            n = _norm_number(tok)
            if not n or n in SMALL_NUMBER_OK or n in allowed_numbers:
                continue
            if CVE_RE.search(text) and any(n in c for c in CVE_RE.findall(text)):
                continue  # digits that belong to a verified CVE ID
            if n not in src_numbers and not re.search(r"(?<!\d)" + re.escape(n) + r"(?!\d)", source_text.replace(",", "")):
                problems.append(f"{path}: number '{tok}' does not appear in the sources (possible invented "
                                "statistic); remove it or use only numbers that appear in the item text")
        if ATTACK_RE.search(text):
            problems.append(f"{path}: looks like attack commands or exploit code, which is not allowed")
        copied = _ngrams(text, copy_ngram) & src_ngrams if src_ngrams else set()
        if copied:
            phrase = " ".join(sorted(copied)[0]).replace("_", " ")
            problems.append(f"{path}: copies {copy_ngram}+ words in a row from a source (\"{phrase}\"); "
                            "rewrite that part with different wording and sentence structure")
    return problems


def check_structure(components: dict[str, Any], news_refs: list[str], ai_refs: list[str],
                    want_tool: bool, want_lesson: bool) -> list[str]:
    problems: list[str] = []
    got_news = [n.get("ref") for n in components.get("news", []) if isinstance(n, dict)]
    if got_news != news_refs:
        problems.append(f"news refs must be exactly {news_refs} in that order, got {got_news}")
    got_ai = [n.get("ref") for n in components.get("ai", []) if isinstance(n, dict)]
    if got_ai != ai_refs:
        problems.append(f"ai refs must be exactly {ai_refs}, got {got_ai}")
    for section in ("news", "ai"):
        for i, n in enumerate(components.get(section, [])):
            for key in ("card_title", "summary", "why_it_matters"):
                if not str(n.get(key, "")).strip():
                    problems.append(f"{section}[{i}].{key} is empty")
            if len(str(n.get("card_title", ""))) > 70:
                problems.append(f"{section}[{i}].card_title longer than 70 characters")
    if want_tool:
        for key in ("card_title", "what_it_does", "who_its_for"):
            if not str((components.get("tool") or {}).get(key, "")).strip():
                problems.append(f"tool.{key} is empty")
    if want_lesson and not str((components.get("lesson") or {}).get("explanation", "")).strip():
        problems.append("lesson.explanation is empty")
    if not str(components.get("tip", "")).strip():
        problems.append("tip is empty")
    tags = components.get("hashtags", [])
    if not isinstance(tags, list) or len(tags) < 3:
        problems.append("need at least 3 hashtags")
    return problems
