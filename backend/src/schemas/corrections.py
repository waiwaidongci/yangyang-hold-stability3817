from pydantic import BaseModel, ConfigDict, Field, constr
from typing import Annotated

from src.domain.corrections import CORRECTABLE_FIELDS


class CorrectionCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    dataset_id: int = Field(gt=0)
    record_id: Annotated[str, constr(min_length=1, max_length=80)]
    field: Annotated[str, constr(min_length=1, max_length=48)]
    new_value: float
    reason: Annotated[str, constr(min_length=4, max_length=1000)]


class CorrectionInfo(BaseModel):
    id: int
    dataset_id: int
    record_id: str
    field: str
    old_value: float
    new_value: float
    reason: str
    signature: str
    affected_features: list[str]
    created_by: int
    created_at: str


class CorrectionReceipt(CorrectionInfo):
    suspended_features: list[str]
    recomputed_runs: list[dict]


CORRECTABLE = list(CORRECTABLE_FIELDS)
