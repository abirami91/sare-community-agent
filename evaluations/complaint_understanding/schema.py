"""Data contracts for offline complaint understanding experiments."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

Category = Literal['WATER', 'LIFT', 'ELECTRICAL', 'PLUMBING', 'CLEANLINESS', 'SECURITY', 'OTHER']

class ComplaintUnderstanding(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    category: Category | None = None
    location: str | None = None
    duration: str | None = None
    emergency_risk: Literal['none', 'suspected', 'ambiguous']
    required_clarification: list[Literal['category', 'location']] = Field(default_factory=list)

class GoldenCase(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str
    split: Literal['development', 'held_out']
    language: Literal['english', 'tamil', 'hindi', 'malayalam', 'telugu', 'kannada', 'code_mixed']
    text: str = Field(min_length=1)
    expected: ComplaintUnderstanding
