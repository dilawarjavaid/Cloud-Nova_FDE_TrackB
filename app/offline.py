"""Offline mode: answer by keyword-matching one of the stakeholder SQL templates.

Implements specs/agent_spec.md, "Offline mode". Used when ANTHROPIC_API_KEY is not set.
No API calls and no guessing: a question must match exactly one template and must not
mention a filter the template doesn't apply; otherwise it is refused.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

TEMPLATE_KEYS = ("name", "question", "keywords", "allows", "sql", "answer")


class OfflineNoMatch(Exception):
    """The question can't be answered offline. The message says why."""


class OfflineConfigError(Exception):
    """config/sql_templates.yaml is missing or malformed."""


@dataclass
class Template:
    name: str
    question: str
    keywords: list[list[str]]
    allows: list[str]
    sql: str
    answer: str
    flag: dict | None = None


@dataclass
class TemplateSet:
    templates: list[Template]
    filter_terms: list[str]
    year_pattern: re.Pattern


def _term_regex(term: str) -> re.Pattern:
    """Whole-word match, case-insensitive; a trailing '*' means 'word starting with'."""
    term = term.strip().lower()
    if term.endswith("*"):
        return re.compile(r"\b" + re.escape(term[:-1]) + r"\w*")
    return re.compile(r"\b" + re.escape(term) + r"\b")


def has_term(question: str, term: str) -> bool:
    return bool(_term_regex(term).search(question.lower()))


def load_templates(path: Path) -> TemplateSet:
    """Load and validate the template file. Fails loudly on anything missing."""
    if not path.exists():
        raise OfflineConfigError(f"Offline templates not found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    for key in ("templates", "filter_terms", "year_pattern"):
        if key not in data:
            raise OfflineConfigError(f"{path.name} is missing '{key}'")
    templates = []
    for i, t in enumerate(data["templates"]):
        missing = [k for k in TEMPLATE_KEYS if k not in t]
        if missing:
            raise OfflineConfigError(f"{path.name} template #{i + 1} is missing {missing}")
        templates.append(Template(
            name=t["name"], question=t["question"],
            keywords=[[str(w) for w in group] for group in t["keywords"]],
            allows=[str(a) for a in t["allows"]], sql=t["sql"], answer=t["answer"],
            flag=t.get("flag")))
    return TemplateSet(templates, [str(f) for f in data["filter_terms"]],
                       re.compile(data["year_pattern"]))


def _mentioned_filters(question: str, ts: TemplateSet) -> set[str]:
    """Filter terms (as written in config) and years that appear in the question."""
    found = {term for term in ts.filter_terms if has_term(question, term)}
    found |= {m.group(0) for m in ts.year_pattern.finditer(question)}
    return found


def match_template(question: str, ts: TemplateSet) -> Template:
    """Return the single template that matches, or raise OfflineNoMatch with the reason."""
    candidates = [t for t in ts.templates
                  if all(any(has_term(question, w) for w in group) for group in t.keywords)]
    if not candidates:
        raise OfflineNoMatch("it doesn't match any of the six stakeholder question templates")
    if len(candidates) > 1:
        names = ", ".join(t.name for t in candidates)
        raise OfflineNoMatch(f"it matches several templates ({names}), so the meaning is unclear")
    template = candidates[0]
    unsupported = sorted(_mentioned_filters(question, ts) - set(template.allows))
    if unsupported:
        raise OfflineNoMatch(f"it is closest to template '{template.name}', which can't apply "
                             f"the filter(s) {unsupported}")
    return template


def format_answer(template: Template, columns: list[str], rows: list[tuple]) -> str:
    """Fill the template's answer sentence from the result rows (no LLM)."""
    dict_rows = [dict(zip(columns, r)) for r in rows]
    flagged = "none"
    if template.flag:
        col, label = template.flag["column"], template.flag["label"]
        names = [str(r[label]) for r in dict_rows if r.get(col) == 1]
        flagged = ", ".join(names) if names else "none"
    try:
        return template.answer.format(rows=dict_rows, flagged=flagged)
    except (KeyError, IndexError, ValueError, TypeError) as exc:
        raise OfflineConfigError(f"Answer template for '{template.name}' doesn't fit the result "
                                 f"({type(exc).__name__}: {exc})") from exc
