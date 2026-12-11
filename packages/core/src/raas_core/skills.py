"""
Agent skills: `skills/<name>/SKILL.md` packs (YAML frontmatter + Markdown instructions).

`select_skills` routes a question to at most two skills, and their bodies become the drafter's
guidance. Routing is deterministic: whole-word keyword and phrase matches over the question
and its section, plus a template match (a CAIQ questionnaire always gets the CAIQ skill). This
is cheap, explainable and testable. A `fast`-model classifier over the skill descriptions can
replace it once the eval set shows keyword routing missing questions.

Skill bodies are instructions only. They never supply facts: every claim in an answer still
has to come from a cited passage.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import yaml

from raas_core.settings import get_settings

log = logging.getLogger(__name__)

MAX_SKILLS = 2
MAX_BODY_CHARS = 6000
_FRONTMATTER = re.compile(r"\A---\s*\n(?P<meta>.*?)\n---\s*\n(?P<body>.*)\Z", re.DOTALL)
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


class SkillError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Skill:
    name: str
    description: str
    topic: str | None
    keywords: tuple[str, ...]
    templates: tuple[str, ...]
    body: str

    def guidance(self) -> str:
        return f'<skill name="{self.name}">\n{self.body[:MAX_BODY_CHARS].strip()}\n</skill>'


def parse_skill(text: str, folder: str) -> Skill:
    match = _FRONTMATTER.match(text)
    if match is None:
        raise SkillError(f"{folder}: SKILL.md needs YAML frontmatter between --- lines")
    meta = yaml.safe_load(match.group("meta")) or {}
    if not isinstance(meta, dict):
        raise SkillError(f"{folder}: frontmatter must be a mapping")
    name, description = meta.get("name"), meta.get("description")
    if not isinstance(name, str) or not _NAME.match(name) or name != folder:
        raise SkillError(f"{folder}: name must match the folder and be lower-case-hyphenated")
    if not isinstance(description, str) or not description.strip():
        raise SkillError(f"{folder}: a description is required")
    extra = meta.get("metadata") or {}
    keywords = tuple(str(k).casefold().strip() for k in extra.get("keywords") or [] if str(k))
    templates = tuple(str(t) for t in extra.get("templates") or [])
    topic = extra.get("topic")
    return Skill(
        name=name,
        description=description.strip(),
        topic=str(topic)[:100] if topic else None,
        keywords=keywords,
        templates=templates,
        body=match.group("body").strip(),
    )


def _skills_dir() -> Path | None:
    configured = get_settings().skills_dir
    candidates = [Path(configured)] if configured else []
    # Source checkout: <repo>/packages/core/src/raas_core/skills.py -> <repo>/skills
    candidates.append(Path(__file__).resolve().parents[4] / "skills")
    return next((c for c in candidates if c.is_dir()), None)


@cache
def load_skills(directory: Path | None = None) -> tuple[Skill, ...]:
    root = directory or _skills_dir()
    if root is None:
        log.warning("no skills directory found; drafting without skills")
        return ()
    skills = []
    for path in sorted(root.glob("*/SKILL.md")):
        skills.append(parse_skill(path.read_text(encoding="utf-8"), path.parent.name))
    return tuple(skills)


def _hits(skill: Skill, text: str) -> int:
    return sum(1 for k in skill.keywords if re.search(rf"(?<![\w-]){re.escape(k)}(?![\w-])", text))


def select_skills(
    question: str,
    section: str | None = None,
    template: str | None = None,
    skills: tuple[Skill, ...] | None = None,
) -> list[Skill]:
    """At most two skills: template matches first, then by keyword hits (ties by name)."""
    pool = load_skills() if skills is None else skills
    text = f"{section or ''} {question}".casefold()
    scored = []
    for skill in pool:
        score = _hits(skill, text) + (100 if template and template in skill.templates else 0)
        if score:
            scored.append((-score, skill.name, skill))
    return [s for _, _, s in sorted(scored)[:MAX_SKILLS]]
