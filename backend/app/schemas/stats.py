from pydantic import BaseModel


class StageDurationStats(BaseModel):
    stage: str
    count: int
    avg_ms: float
    p95_ms: float


class ErrorCodeCount(BaseModel):
    error_code: str
    count: int


class StatsResponse(BaseModel):
    documents_by_status: dict[str, int]
    invoices_by_review_status: dict[str, int]
    total_documents: int
    success_rate: float
    failure_rate: float
    stage_durations: list[StageDurationStats]
    top_error_codes: list[ErrorCodeCount]
    queue_depth: dict[str, int]
