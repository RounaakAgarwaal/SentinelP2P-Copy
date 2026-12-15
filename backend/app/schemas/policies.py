from pydantic import BaseModel, Field


class PolicyRuleInput(BaseModel):
    rule_id: str = Field(min_length=1, max_length=100)
    enabled: bool = True
    threshold: float | None = Field(default=None, ge=0)
    tolerance: float | None = Field(default=None, ge=0)
    period_days: int | None = Field(default=None, ge=0, le=3650)
    severity: str = Field(default="medium", pattern="^(low|medium|high|critical)$")
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    description: str | None = Field(default=None, max_length=2000)


class PolicyUpdateRequest(BaseModel):
    rules: list[PolicyRuleInput] = Field(min_length=1, max_length=50)
    change_reason: str = Field(min_length=1, max_length=500)


class PolicyTestRequest(BaseModel):
    rule_id: str = Field(min_length=1, max_length=100)
    actual_value: float = Field(ge=0)

