import json
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.models import Approval, ApprovalEvent


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ApprovalStore:
    DETAIL_COLUMNS = {
        "pipeline_tags": "TEXT NOT NULL DEFAULT ''",
        "pipeline_environment": "TEXT NOT NULL DEFAULT ''",
        "pipeline_remark": "TEXT NOT NULL DEFAULT ''",
        "repository_name": "TEXT NOT NULL DEFAULT ''",
        "repository_url": "TEXT NOT NULL DEFAULT ''",
        "branch": "TEXT NOT NULL DEFAULT ''",
        "executor_name": "TEXT NOT NULL DEFAULT ''",
    }

    def __init__(self, path: Path):
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS approvals (
                    id TEXT PRIMARY KEY,
                    external_key TEXT NOT NULL UNIQUE,
                    organization_id TEXT NOT NULL,
                    pipeline_id TEXT NOT NULL,
                    pipeline_run_id TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    pipeline_name TEXT NOT NULL,
                    stage_name TEXT NOT NULL,
                    task_name TEXT NOT NULL,
                    build_number TEXT NOT NULL,
                    pipeline_url TEXT NOT NULL,
                    message TEXT NOT NULL,
                    pipeline_tags TEXT NOT NULL DEFAULT '',
                    pipeline_environment TEXT NOT NULL DEFAULT '',
                    pipeline_remark TEXT NOT NULL DEFAULT '',
                    repository_name TEXT NOT NULL DEFAULT '',
                    repository_url TEXT NOT NULL DEFAULT '',
                    branch TEXT NOT NULL DEFAULT '',
                    executor_name TEXT NOT NULL DEFAULT '',
                    approver_open_ids TEXT NOT NULL,
                    state TEXT NOT NULL,
                    action TEXT NOT NULL DEFAULT '',
                    operator_open_id TEXT NOT NULL DEFAULT '',
                    operator_name TEXT NOT NULL DEFAULT '',
                    error_message TEXT NOT NULL DEFAULT '',
                    message_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            # 自动升级已有数据库，不需要删除历史审批记录。
            existing = {row["name"] for row in db.execute("PRAGMA table_info(approvals)")}
            for name, definition in self.DETAIL_COLUMNS.items():
                if name not in existing:
                    db.execute(f"ALTER TABLE approvals ADD COLUMN {name} {definition}")

    @staticmethod
    def _from_row(row: sqlite3.Row | None) -> Approval | None:
        if row is None:
            return None
        data = dict(row)
        data["approver_open_ids"] = json.loads(data["approver_open_ids"])
        return Approval(**data)

    def create_or_get(self, event: ApprovalEvent, approver_open_ids: list[str]) -> tuple[Approval, bool]:
        now = _now()
        values = {
            "id": secrets.token_urlsafe(24),
            "external_key": event.external_key,
            "organization_id": event.organization_id,
            "pipeline_id": event.pipeline_id,
            "pipeline_run_id": event.pipeline_run_id,
            "job_id": event.job_id,
            "pipeline_name": event.pipeline_name,
            "stage_name": event.stage_name,
            "task_name": event.task_name,
            "build_number": event.build_number,
            "pipeline_url": event.pipeline_url,
            "message": event.message,
            "pipeline_tags": event.pipeline_tags,
            "pipeline_environment": event.pipeline_environment,
            "pipeline_remark": event.pipeline_remark,
            "repository_name": event.repository_name,
            "repository_url": event.repository_url,
            "branch": event.branch,
            "executor_name": event.executor_name,
            "approver_open_ids": json.dumps(approver_open_ids, ensure_ascii=False),
            "created_at": now,
            "updated_at": now,
        }
        with self._connect() as db:
            cursor = db.execute(
                """
                INSERT OR IGNORE INTO approvals (
                    id, external_key, organization_id, pipeline_id, pipeline_run_id, job_id,
                    pipeline_name, stage_name, task_name, build_number, pipeline_url, message,
                    pipeline_tags, pipeline_environment, pipeline_remark, repository_name,
                    repository_url, branch, executor_name, approver_open_ids, state, created_at, updated_at
                ) VALUES (
                    :id, :external_key, :organization_id, :pipeline_id, :pipeline_run_id, :job_id,
                    :pipeline_name, :stage_name, :task_name, :build_number, :pipeline_url, :message,
                    :pipeline_tags, :pipeline_environment, :pipeline_remark, :repository_name,
                    :repository_url, :branch, :executor_name, :approver_open_ids, 'pending',
                    :created_at, :updated_at
                )
                """,
                values,
            )
            created = cursor.rowcount == 1
            row = db.execute("SELECT * FROM approvals WHERE external_key = ?", (event.external_key,)).fetchone()
        approval = self._from_row(row)
        assert approval is not None
        return approval, created

    def get(self, approval_id: str) -> Approval | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        return self._from_row(row)

    def set_message_id(self, approval_id: str, message_id: str) -> Approval:
        with self._connect() as db:
            db.execute(
                "UPDATE approvals SET message_id = ?, updated_at = ? WHERE id = ?",
                (message_id, _now(), approval_id),
            )
        approval = self.get(approval_id)
        assert approval is not None
        return approval

    def claim(
        self,
        approval_id: str,
        action: str,
        operator_open_id: str,
        operator_name: str,
        stale_seconds: int,
    ) -> tuple[str, Approval | None]:
        now = datetime.now(timezone.utc)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            approval = self._from_row(row)
            if approval is None:
                db.rollback()
                return "missing", None
            if approval.state in {"approved", "rejected"}:
                db.commit()
                return "final", approval
            if approval.state == "processing":
                updated = datetime.fromisoformat(approval.updated_at)
                if (now - updated).total_seconds() < stale_seconds:
                    db.commit()
                    return "busy", approval
            db.execute(
                """
                UPDATE approvals
                SET state = 'processing', action = ?, operator_open_id = ?, operator_name = ?,
                    error_message = '', updated_at = ?
                WHERE id = ?
                """,
                (action, operator_open_id, operator_name, now.isoformat(), approval_id),
            )
            db.commit()
        return "claimed", self.get(approval_id)

    def finish(self, approval_id: str, state: str, error_message: str = "") -> Approval:
        if state not in {"approved", "rejected", "failed"}:
            raise ValueError(f"不支持的审批状态：{state}")
        with self._connect() as db:
            db.execute(
                "UPDATE approvals SET state = ?, error_message = ?, updated_at = ? WHERE id = ?",
                (state, error_message[:500], _now(), approval_id),
            )
        approval = self.get(approval_id)
        assert approval is not None
        return approval
