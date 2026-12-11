"""
Questionnaire structure: which sheet columns hold the question, its id and section, and where
the answer goes; detection from the grid, and extraction of questions from a confirmed mapping.

Detection is deterministic: a known-template fingerprint (CAIQ v4-style headers) or a header
scan that classifies column titles by role. Its result is a *proposal*; the user confirms or
edits it in the mapping screen before any question is created (HLD §3.5). Unknown layouts get
a low-confidence proposal; the Flue workbook agent improves these in Phase 4.

Answer cells keep the file's own dropdown values (for example "NA" rather than "N/A"), so the
export writes exactly what the customer's validation accepts.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from raas_core.answering.formats import AnswerFormat
from raas_core.questionnaires.grid import Grid, Sheet, col_index, col_letter

Template = Literal["caiq_v4", "generic", "manual"]
COLUMN = r"^[A-Z]{1,3}$"
HEADER_SCAN_ROWS = 30
MAX_QUESTIONS = 5000
MAX_SECTION_CHARS = 300


class SheetMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sheet: str = Field(min_length=1, max_length=200)
    header_row: int | None = Field(default=None, ge=1)
    first_row: int = Field(ge=1)
    last_row: int | None = Field(default=None, ge=1)
    question_col: str = Field(pattern=COLUMN)
    id_col: str | None = Field(default=None, pattern=COLUMN)
    section_col: str | None = Field(default=None, pattern=COLUMN)
    answer_col: str | None = Field(default=None, pattern=COLUMN)
    narrative_col: str | None = Field(default=None, pattern=COLUMN)
    # Used where the answer cell has no dropdown of its own.
    allowed_values: list[str] | None = Field(default=None, max_length=50)

    @model_validator(mode="after")
    def _check(self) -> SheetMapping:
        if self.answer_col is None and self.narrative_col is None:
            raise ValueError("map an answer column, a narrative column, or both")
        if self.last_row is not None and self.last_row < self.first_row:
            raise ValueError("last_row is before first_row")
        cols = [
            c for c in (self.question_col, self.answer_col, self.narrative_col) if c is not None
        ]
        if len(set(cols)) != len(cols):
            raise ValueError("question, answer and narrative must be different columns")
        return self


class QuestionnaireStructure(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template: Template = "manual"
    confidence: float = Field(default=1.0, ge=0, le=1)
    sheets: list[SheetMapping] = Field(min_length=1, max_length=20)
    notes: list[str] = Field(default_factory=list)


class Locator(BaseModel):
    sheet: str
    row: int
    question_cell: str
    answer_cell: str | None
    narrative_cell: str | None


class ExtractedQuestion(BaseModel):
    ref: str
    section: str | None
    text: str
    locator: Locator
    answer_format: AnswerFormat


class StructureError(ValueError):
    """The mapping does not fit the file (unknown sheet, no questions, too many)."""


# ------------------------------------------------------------------------- detection -------

Role = Literal["id", "question", "answer", "narrative", "section"]

# Checked in order; the first match wins, so "Question ID" is an id, not a question.
_ROLES: list[tuple[Role, re.Pattern[str]]] = [
    (
        "id",
        re.compile(
            r"^(question\s*|control\s*|item\s*|req(uirement)?\s*)?"
            r"(id|ref(erence)?|#|no\.?|num(ber)?)$",
            re.I,
        ),
    ),
    ("question", re.compile(r"\bcontrol\s+(question|statement|description)\b", re.I)),
    (
        "narrative",
        re.compile(
            r"\b(comments?|explanation|notes?|details?|justification|evidence|description|"
            r"remarks|clarification|additional information)\b",
            re.I,
        ),
    ),
    (
        "answer",
        re.compile(r"\b(answer|response|yes\s*/\s*no|y\s*/\s*n|compliant|compliance)\b", re.I),
    ),
    ("section", re.compile(r"\b(section|domain|category|area|topic|family|group)\b", re.I)),
    ("question", re.compile(r"\b(question|requirement|query|criteria|item|control)\b", re.I)),
]
_YES_NO_HEADER = re.compile(r"yes\s*/\s*no|y\s*/\s*n|caiq answer", re.I)
_YES_NO_WORDS = {"yes", "no", "n/a", "na", "not applicable", "y", "n"}


def classify_header(text: str) -> Role | None:
    cleaned = " ".join(text.split())
    if not cleaned or len(cleaned) > 120:
        return None
    for role, pattern in _ROLES:
        if pattern.search(cleaned):
            return role
    return None


def _header_roles(sheet: Sheet, row: int) -> dict[Role, str]:
    found: dict[Role, str] = {}
    for index in range(1, min(sheet.max_col, 40) + 1):
        col = col_letter(index)
        value = sheet.cell(row, col)
        if value is None:
            continue
        role = classify_header(value)
        if role is not None and role not in found:
            found[role] = col
    return found


def _last_content_row(sheet: Sheet, col: str, start: int) -> int:
    last = start
    for row in range(start, sheet.max_row + 1):
        if sheet.cell(row, col) is not None:
            last = row
    return last


def _yes_no_values(values: list[str]) -> bool:
    lowered = {v.strip().casefold() for v in values}
    return lowered <= _YES_NO_WORDS and bool(lowered & {"yes", "y"}) and bool(lowered & {"no", "n"})


def _detect_sheet(sheet: Sheet) -> tuple[SheetMapping, float, Template, list[str]] | None:
    best: tuple[int, int, dict[Role, str]] | None = None
    for row in range(1, min(sheet.max_row, HEADER_SCAN_ROWS) + 1):
        roles = _header_roles(sheet, row)
        if "question" not in roles:
            continue
        score = len(roles)
        if best is None or score > best[0]:
            best = (score, row, roles)
    notes: list[str] = []
    if best is not None:
        _, header, roles = best
        question_col = roles["question"]
        first = header + 1
        headers = {sheet.cell(header, c) or "" for c in roles.values()}
        caiq = any("question id" in h.casefold() for h in headers) and any(
            "caiq answer" in h.casefold() for h in headers
        )
        answer_col = roles.get("answer")
        narrative_col = roles.get("narrative")
        if answer_col is None and narrative_col is None:
            # No answer column: propose the first empty column right of the question.
            answer_col = col_letter(max(col_index(question_col), sheet.max_col) + 1)
            notes.append(f"No answer column found; proposing empty column {answer_col}.")
        allowed: list[str] | None = None
        if (
            answer_col
            and sheet.allowed_values(answer_col, first) is None
            and _YES_NO_HEADER.search(sheet.cell(header, answer_col) or "")
        ):
            allowed = ["Yes", "No", "N/A"]
            notes.append("The answer column has no dropdown; assuming Yes / No / N/A.")
        mapping = SheetMapping(
            sheet=sheet.name,
            header_row=header,
            first_row=first,
            last_row=_last_content_row(sheet, question_col, first),
            question_col=question_col,
            id_col=roles.get("id"),
            section_col=roles.get("section"),
            answer_col=answer_col,
            narrative_col=narrative_col,
            allowed_values=allowed,
        )
        if caiq:
            return mapping, 0.95, "caiq_v4", notes
        confidence = 0.5 + 0.1 * min(len(roles), 4) - (0.1 if notes else 0)
        return mapping, round(confidence, 2), "generic", notes

    # No header: the column with the most question-like cells.
    counts: Counter[str] = Counter()
    first_seen: dict[str, int] = {}
    for row in range(1, min(sheet.max_row, 500) + 1):
        for index in range(1, min(sheet.max_col, 40) + 1):
            col = col_letter(index)
            value = sheet.cell(row, col)
            if value and (value.rstrip().endswith("?") or len(value) > 60):
                counts[col] += 1
                first_seen.setdefault(col, row)
    if not counts:
        return None
    question_col, hits = counts.most_common(1)[0]
    if hits < 3:
        return None
    first = first_seen[question_col]
    answer_col = col_letter(max(col_index(question_col), sheet.max_col) + 1)
    notes.append(
        f"No header row found; questions look like they are in column {question_col}. "
        f"Proposing empty column {answer_col} for answers."
    )
    mapping = SheetMapping(
        sheet=sheet.name,
        first_row=first,
        last_row=_last_content_row(sheet, question_col, first),
        question_col=question_col,
        answer_col=answer_col,
    )
    return mapping, 0.3, "generic", notes


def detect(grid: Grid) -> QuestionnaireStructure | None:
    """Propose a mapping, or None when no sheet looks like a questionnaire."""
    found = []
    for sheet in grid.sheets:
        if sheet.hidden:
            continue
        result = _detect_sheet(sheet)
        if result is not None:
            mapping, confidence, template, notes = result
            rows = (mapping.last_row or sheet.max_row) - mapping.first_row + 1
            found.append((template == "caiq_v4", confidence, rows, mapping, template, notes))
    if not found:
        return None
    # Prefer a template match, then confidence, then size; keep every sheet of the best kind.
    found.sort(key=lambda f: (f[0], f[1], f[2]), reverse=True)
    best = found[0]
    chosen = [best] + [
        f for f in found[1:] if f[4] == best[4] and f[1] >= best[1] - 0.2 and f[2] >= 3
    ]
    notes = [n for f in chosen for n in f[5]]
    if len(chosen) < len(found):
        skipped = sorted({f[3].sheet for f in found} - {f[3].sheet for f in chosen})
        notes.append("Not mapped (check them): " + ", ".join(skipped))
    return QuestionnaireStructure(
        template=best[4],
        confidence=min(f[1] for f in chosen),
        sheets=[f[3] for f in chosen],
        notes=notes,
    )


# ------------------------------------------------------------------------ extraction -------


def _format_for(sheet: Sheet, mapping: SheetMapping, row: int) -> AnswerFormat:
    if mapping.answer_col is None:
        return AnswerFormat()
    values = sheet.allowed_values(mapping.answer_col, row) or mapping.allowed_values
    if not values:
        # Free text goes to the answer cell when there is no separate narrative column.
        return AnswerFormat()
    values = list(dict.fromkeys(v.strip() for v in values if v.strip()))[:50]
    kind: Literal["yes_no", "enum"] = "yes_no" if _yes_no_values(values) else "enum"
    return AnswerFormat(type=kind, allowed_values=tuple(values))


def _is_heading(sheet: Sheet, mapping: SheetMapping, row: int, text: str) -> bool:
    if mapping.section_col is not None:
        return False
    if mapping.id_col is not None:
        return sheet.cell(row, mapping.id_col) is None and not text.rstrip().endswith("?")
    others = [
        sheet.cell(row, c) for c in (mapping.answer_col, mapping.narrative_col) if c is not None
    ]
    return (
        all(v is None for v in others)
        and not text.rstrip().endswith("?")
        and len(text) <= 80
        and len(text.split()) <= 10
    )


def extract(grid: Grid, structure: QuestionnaireStructure) -> list[ExtractedQuestion]:
    questions: list[ExtractedQuestion] = []
    seen_refs: Counter[str] = Counter()
    for mapping in structure.sheets:
        try:
            sheet = grid.sheet(mapping.sheet)
        except KeyError as exc:
            raise StructureError(f"The file has no sheet named {mapping.sheet!r}") from exc
        last = min(mapping.last_row or sheet.max_row, sheet.max_row)
        section: str | None = None
        for row in range(mapping.first_row, last + 1):
            text = sheet.cell(row, mapping.question_col)
            if mapping.section_col is not None:
                section = sheet.cell(row, mapping.section_col) or section
            if text is None:
                continue
            text = text.strip()
            if _is_heading(sheet, mapping, row, text):
                section = text[:MAX_SECTION_CHARS]
                continue
            ref = (sheet.cell(row, mapping.id_col) if mapping.id_col else None) or (
                f"{sheet.name}!{mapping.question_col}{row}"
            )
            ref = ref.strip()[:90]
            seen_refs[ref] += 1
            if seen_refs[ref] > 1:
                ref = f"{ref} ({seen_refs[ref]})"
            questions.append(
                ExtractedQuestion(
                    ref=ref,
                    section=section[:MAX_SECTION_CHARS] if section else None,
                    text=text,
                    locator=Locator(
                        sheet=sheet.name,
                        row=row,
                        question_cell=f"{mapping.question_col}{row}",
                        answer_cell=f"{mapping.answer_col}{row}" if mapping.answer_col else None,
                        narrative_cell=(
                            f"{mapping.narrative_col}{row}" if mapping.narrative_col else None
                        ),
                    ),
                    answer_format=_format_for(sheet, mapping, row),
                )
            )
            if len(questions) > MAX_QUESTIONS:
                raise StructureError(f"More than {MAX_QUESTIONS} questions: split the file")
    if not questions:
        raise StructureError("No questions found with this mapping")
    return questions


def sheet_summaries(grid: Grid, preview_rows: int = 12) -> list[dict[str, Any]]:
    """What the mapping screen shows: sheet sizes and the first rows of each sheet."""
    out = []
    for sheet in grid.sheets:
        width = min(sheet.max_col, 26)
        out.append(
            {
                "name": sheet.name,
                "hidden": sheet.hidden,
                "rows": sheet.max_row,
                "cols": sheet.max_col,
                "truncated": sheet.truncated,
                "preview": [
                    [(sheet.cell(r, col_letter(c)) or "")[:200] for c in range(1, width + 1)]
                    for r in range(1, min(sheet.max_row, preview_rows) + 1)
                ],
            }
        )
    return out
