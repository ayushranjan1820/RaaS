"""Skill packs (parsing, routing) and library ACL inheritance."""

from __future__ import annotations

from pathlib import Path

import pytest

from raas_core.library import inherit_acl, library_key
from raas_core.skills import Skill, SkillError, load_skills, parse_skill, select_skills

REPO_SKILLS = Path(__file__).resolve().parents[3] / "skills"


def _skill(name: str, keywords: tuple[str, ...], templates: tuple[str, ...] = ()) -> Skill:
    return Skill(name, f"{name} skill", name.title(), keywords, templates, f"Body of {name}.")


def test_repo_skills_parse() -> None:
    skills = load_skills(REPO_SKILLS)
    names = {s.name for s in skills}
    assert {"soc2", "iso27001", "caiq", "gdpr-privacy"} <= names
    for s in skills:
        assert s.description
        assert s.keywords
        assert s.topic
        assert s.body.startswith("#")
        assert s.guidance().startswith(f'<skill name="{s.name}">')
    caiq = next(s for s in skills if s.name == "caiq")
    assert caiq.templates == ("caiq_v4",)


def test_parse_rejects_bad_frontmatter() -> None:
    with pytest.raises(SkillError, match="frontmatter"):
        parse_skill("# no frontmatter", "x")
    with pytest.raises(SkillError, match="name must match"):
        parse_skill("---\nname: other\ndescription: d\n---\nbody", "x")
    with pytest.raises(SkillError, match="description"):
        parse_skill("---\nname: x\n---\nbody", "x")
    ok = parse_skill("---\nname: x\ndescription: d\nmetadata:\n  keywords: [SOC 2]\n---\nbody", "x")
    assert ok.keywords == ("soc 2",)
    assert ok.topic is None


def test_select_skills_routes_by_keywords_and_template() -> None:
    pool = (
        _skill("soc2", ("soc 2", "audit report")),
        _skill("privacy", ("gdpr", "dpa")),
        _skill("caiq", ("ccm",), templates=("caiq_v4",)),
    )
    assert [s.name for s in select_skills("Do you have a SOC 2 audit report?", skills=pool)] == [
        "soc2"
    ]
    # Whole words only: "dpa" must not match inside "update".
    assert select_skills("How often do you update firmware?", skills=pool) == []
    # The template always routes, and wins over keyword hits; at most two skills.
    picked = select_skills(
        "Is GDPR in scope of your SOC 2 report?", "Privacy", "caiq_v4", skills=pool
    )
    assert picked[0].name == "caiq"
    assert len(picked) == 2


def test_inherit_acl_takes_max_classification_and_group_intersection() -> None:
    assert inherit_acl([], 1) == (1, ["all"])
    assert inherit_acl([(0, {"all"}), (2, {"all"})], 0) == (2, ["all"])
    # "all" is neutral; restricted docs intersect.
    assert inherit_acl([(1, {"all"}), (1, {"security", "legal"})], 0) == (1, ["legal", "security"])
    assert inherit_acl([(1, {"security", "legal"}), (3, {"security"})], 0) == (3, ["security"])
    # Disjoint groups: nobody may reuse it (an empty group list matches no scope).
    assert inherit_acl([(1, {"security"}), (1, {"legal"})], 0) == (1, [])


def test_library_key_normalises_question_and_includes_format() -> None:
    yes_no = {"type": "yes_no", "allowed_values": ["Yes", "No"]}
    assert library_key("Is data encrypted at rest?", yes_no) == library_key(
        "  is DATA encrypted   at rest ", yes_no
    )
    assert library_key("Is data encrypted at rest?", yes_no) != library_key(
        "Is data encrypted at rest?", {"type": "free_text"}
    )
