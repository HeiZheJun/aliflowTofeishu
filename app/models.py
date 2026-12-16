from dataclasses import dataclass, field
from typing import Any


@dataclass
class ApprovalEvent:
    organization_id: str
    pipeline_id: str
    pipeline_run_id: str
    job_id: str
    pipeline_name: str
    stage_name: str
    task_name: str
    build_number: str
    pipeline_url: str
    message: str
    pipeline_tags: str
    pipeline_environment: str
    pipeline_remark: str
    repository_name: str
    repository_url: str
    branch: str
    executor_name: str
    approver_keys: list[str] = field(default_factory=list)
    approver_open_ids: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def external_key(self) -> str:
        return ":".join((self.organization_id or "region", self.pipeline_id, self.pipeline_run_id, self.job_id))


@dataclass
class Approval:
    id: str
    external_key: str
    organization_id: str
    pipeline_id: str
    pipeline_run_id: str
    job_id: str
    pipeline_name: str
    stage_name: str
    task_name: str
    build_number: str
    pipeline_url: str
    message: str
    pipeline_tags: str
    pipeline_environment: str
    pipeline_remark: str
    repository_name: str
    repository_url: str
    branch: str
    executor_name: str
    approver_open_ids: list[str]
    state: str
    action: str
    operator_open_id: str
    operator_name: str
    error_message: str
    message_id: str
    created_at: str
    updated_at: str
