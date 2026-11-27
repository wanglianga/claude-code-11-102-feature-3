from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, Field, field_validator

from .constants import MODE_SPLIT, MODE_WHOLE


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)


class ScoreItemInput(BaseModel):
    point_key: str = Field(min_length=1, max_length=20)
    score: Decimal | None = None
    comment: str | None = None


class DraftRequest(BaseModel):
    items: list[ScoreItemInput]

    @field_validator("items")
    @classmethod
    def items_bounded(cls, value: list[ScoreItemInput]) -> list[ScoreItemInput]:
        if len(value) > 32:
            raise ValueError("评分项过多")
        return value


class SubmitRequest(BaseModel):
    items: list[ScoreItemInput]

    @field_validator("items")
    @classmethod
    def items_bounded(cls, value: list[ScoreItemInput]) -> list[ScoreItemInput]:
        if len(value) > 32:
            raise ValueError("评分项过多")
        return value


class DispatchRequest(BaseModel):
    mode: str
    point_keys: list[str] | None = None

    @field_validator("mode")
    @classmethod
    def mode_valid(cls, value: str) -> str:
        if value not in {MODE_WHOLE, MODE_SPLIT}:
            raise ValueError("派发模式只能是整卷双评或拆点评阅")
        return value


class AssignTaskRequest(BaseModel):
    reviewer_user_id: int


class AssignAdjudicatorRequest(BaseModel):
    adjudicator_user_id: int


class CancelTaskRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


class AdjudicationRequest(BaseModel):
    final_score: Decimal
    reason: str = Field(min_length=5, max_length=2000)


class PublishRequest(BaseModel):
    explanation: str = Field(min_length=10, max_length=2000)
    expected_snapshot_hash: str | None = Field(default=None, max_length=80)


class QualificationRequest(BaseModel):
    user_id: int
    subject_id: int
    point_key: str
    capability: str = "REVIEW"

    @field_validator("capability")
    @classmethod
    def capability_valid(cls, value: str) -> str:
        if value not in {"REVIEW", "ADJUDICATE"}:
            raise ValueError("资格类型只能是 REVIEW 或 ADJUDICATE")
        return value


class RevokeQualificationRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


# ---------------------------------------------------------------------------
# scoring-rule change governance
# ---------------------------------------------------------------------------
class RuleDefinitionInput(BaseModel):
    criteria: str = Field(min_length=1, max_length=4000)
    max_score: Decimal = Decimal("6")
    step: Decimal = Decimal("1")
    weights: dict[str, Decimal] | None = None
    conditions: dict[str, str] | None = None


class MappingSpecInput(BaseModel):
    detail_keys: list[str] = Field(min_length=1, max_length=16)
    formula: str = "weighted_flags"
    weights: dict[str, Decimal]
    cap: Decimal | None = None
    step: Decimal | None = None
    no_new_judgment: bool = False
    proof: str = Field(min_length=10, max_length=2000)

    @field_validator("formula")
    @classmethod
    def formula_valid(cls, value: str) -> str:
        if value != "weighted_flags":
            raise ValueError("目前仅支持按细目判定标志加权的映射 weighted_flags")
        return value


class CreateRuleChangeRequest(BaseModel):
    code: str | None = Field(default=None, max_length=40)
    title: str = Field(min_length=3, max_length=200)
    subject_id: int
    rubric_id: int
    point_key: str = Field(min_length=1, max_length=20)
    change_summary: str = Field(min_length=5, max_length=4000)
    changed_conditions: list[str] = Field(default_factory=list)
    weight_change: dict | None = None
    effective_scope: str = Field(min_length=2, max_length=2000)
    scope_session_ids: list[int] = Field(min_length=1, max_length=500)
    new_rule: RuleDefinitionInput
    mapping_spec: MappingSpecInput | None = None


class StartTrialRequest(BaseModel):
    reviewer_user_ids: list[int] = Field(min_length=1, max_length=20)
    script_ids: list[int] | None = Field(default=None, max_length=500)


class ReturnTrialRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


class CloseTrialRequest(BaseModel):
    trial_summary: str | None = Field(default=None, max_length=4000)


class TrialOpinionRequest(BaseModel):
    score: Decimal
    findings: dict[str, bool | int | None] = Field(default_factory=dict)
    comment: str = Field(min_length=2, max_length=4000)


class ApproveChangeRequest(BaseModel):
    approval_note: str = Field(min_length=5, max_length=2000)
    mapping_approved: bool = False
    mapping_spec: MappingSpecInput | None = None
    default_route: str = "AUTO"  # AUTO | MAPPING | RETRIAL
    routes: dict[int, str] | None = None

    @field_validator("default_route")
    @classmethod
    def default_route_valid(cls, value: str) -> str:
        if value not in {"AUTO", "MAPPING", "RETRIAL"}:
            raise ValueError("default_route 只能是 AUTO/MAPPING/RETRIAL")
        return value


class ItemRouteRequest(BaseModel):
    route: str

    @field_validator("route")
    @classmethod
    def route_valid(cls, value: str) -> str:
        if value not in {"MAPPING", "RETRIAL"}:
            raise ValueError("路线只能是 MAPPING 或 RETRIAL")
        return value


class ScopeAmendRequest(BaseModel):
    add_script_ids: list[int] = Field(default_factory=list)
    remove_script_ids: list[int] = Field(default_factory=list)
