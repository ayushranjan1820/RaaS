"""Python caller (what the agent-worker would do): POST the workbook, validate the reply."""

from __future__ import annotations

import base64
import json
import sys
import urllib.request
from typing import Literal

from pydantic import BaseModel, Field


class Columns(BaseModel):
    id: str | None = None
    section: str | None = None
    question: str = Field(pattern=r"^[A-Z]{1,3}$")
    answer: str = Field(pattern=r"^[A-Z]{1,3}$")
    comment: str | None = None


class AnswerFormat(BaseModel):
    type: Literal["enum", "text", "yes_no"]
    allowedValues: list[str]


class QuestionnaireStructure(BaseModel):
    sheet: str
    headerRow: int = Field(ge=1)
    firstQuestionRow: int = Field(ge=1)
    lastQuestionRow: int = Field(ge=1)
    columns: Columns
    answerFormat: AnswerFormat
    confidence: float = Field(ge=0, le=1)
    notes: list[str]


def main(url: str, path: str) -> None:
    with open(path, "rb") as f:
        payload = {"filename": "sample.xlsx", "contentBase64": base64.b64encode(f.read()).decode()}
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - local spike
        body = json.loads(resp.read())
    structure = QuestionnaireStructure.model_validate(body["structure"])
    print(json.dumps({"status": "valid", "structure": structure.model_dump(), "text": body["text"]}, indent=2))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
