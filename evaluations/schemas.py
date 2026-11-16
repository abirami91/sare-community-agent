from typing import Literal
from pydantic import BaseModel, ConfigDict, model_validator


class Duration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal[
        "EXACT",
        "APPROXIMATE",
        "RELATIVE",
        "UNKNOWN",
    ]

    value: int | None
    unit: Literal["DAYS", "WEEKS", "MONTHS"] | None
    expression: str | None

    @model_validator(mode="after")
    def validate_duration(self):
        if self.type == "EXACT":
            if self.value is None or self.unit is None:
                raise ValueError(
                    "EXACT duration requires a value and unit"
                )

            if self.value <= 0:
                raise ValueError(
                    "Duration value must be positive"
                )

        elif self.type == "UNKNOWN":
            if (
                self.value is not None
                or self.unit is not None
                or self.expression is not None
            ):
                raise ValueError(
                    "UNKNOWN duration must not contain details"
                )
        
        elif self.type in ("APPROXIMATE", "RELATIVE"):
            if not self.expression or not self.expression.strip():
                raise ValueError(
                    f"{self.type} duration requires an expression"
                )

            if self.value is not None or self.unit is not None:
                raise ValueError(
                    f"{self.type} duration must not contain "
                    "a numeric value or unit"
                )

        return self


class ComplaintExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Literal[
        "LIFT",
        "WATER",
        "STREETLIGHT",
        "ROAD",
        "GARBAGE",
        "OTHER",
    ]

    location: str | None

    issue: Literal[
        "NOT_WORKING",
        "NO_WATER",
        "OTHER",
    ]

    duration: Duration

    description: str