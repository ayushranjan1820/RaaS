"""Answer formats a questionnaire question can require."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

FormatType = Literal["yes_no", "enum", "free_text"]
YES_NO = ("Yes", "No", "N/A")


class AnswerFormat(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    type: FormatType = "free_text"
    allowed_values: tuple[str, ...] = Field(default=(), max_length=50)

    @model_validator(mode="after")
    def _values(self) -> AnswerFormat:
        if self.type == "yes_no" and not self.allowed_values:
            object.__setattr__(self, "allowed_values", YES_NO)
        if self.type == "enum" and not self.allowed_values:
            raise ValueError("an enum answer format needs allowed_values")
        if self.type == "free_text" and self.allowed_values:
            raise ValueError("free-text answers take no allowed_values")
        return self

    def match(self, value: str | None) -> str | None:
        """The allowed value `value` names (case- and space-insensitive), else None."""
        if value is None:
            return None
        wanted = " ".join(value.split()).casefold()
        return next((v for v in self.allowed_values if v.casefold() == wanted), None)
