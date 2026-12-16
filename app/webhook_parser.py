import json
import re
from typing import Any, Iterable

from app.models import ApprovalEvent


ALIASES = {
    "organization_id": ("organizationid", "organization_id", "orgid", "org_id"),
    "pipeline_id": ("pipelineid", "pipeline_id"),
    "pipeline_run_id": ("pipelinerunid", "pipeline_run_id", "runid", "run_id", "pipelineinstid"),
    "job_id": ("jobid", "job_id", "taskid", "task_id"),
    "pipeline_name": ("pipelinename", "pipeline_name"),
    "stage_name": ("stagename", "stage_name"),
    "task_name": ("taskname", "task_name", "jobname", "job_name"),
    "build_number": ("buildnumber", "build_number"),
    "pipeline_url": ("pipelineurl", "pipeline_url"),
    "message": ("message", "content", "description"),
    "pipeline_tags": ("pipelinetags", "pipeline_tags"),
    "pipeline_environment": ("pipelineenvironment", "pipeline_environment"),
    "pipeline_remark": ("pipelinemark", "build_remark", "flow_inst_running_comment"),
    "executor_name": ("executorname", "executor_name", "build_executor"),
}


def _expanded_payload(payload: dict[str, Any]) -> dict[str, Any]:
    expanded = dict(payload)
    params = payload.get("globalParams") or payload.get("global_params") or []
    if isinstance(params, list):
        for item in params:
            if isinstance(item, dict) and item.get("key") is not None:
                expanded[str(item["key"])] = item.get("value")
    return expanded


def _walk(value: Any) -> Iterable[tuple[str, Any]]:
    if isinstance(value, dict):
        for key, child in value.items():
            yield str(key).lower(), child
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _text(value: Any) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, list):
        parts = [_text(item) for item in value]
        return ", ".join(item for item in parts if item)
    if isinstance(value, dict):
        for key in ("name", "label", "value"):
            if value.get(key) not in (None, ""):
                return str(value[key]).strip()
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value).strip()


def _pick(payload: dict[str, Any], aliases: Iterable[str]) -> str:
    # 按别名优先级查找，例如运行备注优先使用 pipelineMark。
    walked = list(_walk(payload))
    for alias in aliases:
        wanted = alias.lower()
        for key, value in walked:
            if key == wanted:
                text = _text(value)
                if text:
                    return text
    return ""


def _split_people(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        result: list[str] = []
        for item in value:
            if isinstance(item, dict):
                for key in ("open_id", "openId", "accountId", "email", "name", "username"):
                    if item.get(key):
                        result.append(str(item[key]).strip())
                        break
            elif item:
                result.append(str(item).strip())
        return result
    if isinstance(value, dict):
        return _split_people(list(value.values()))
    return [item.strip() for item in re.split(r"[,;，；\s]+", str(value)) if item.strip()]


def _pick_people(payload: dict[str, Any], aliases: tuple[str, ...]) -> list[str]:
    wanted = {item.lower() for item in aliases}
    for key, value in _walk(payload):
        if key in wanted:
            people = _split_people(value)
            if people:
                return people
    return []


def _source_details(payload: dict[str, Any]) -> tuple[str, str, str]:
    sources = payload.get("sources") or []
    if not isinstance(sources, list):
        return "", "", ""
    for source in sources:
        if not isinstance(source, dict):
            continue
        data = source.get("data") or {}
        if not isinstance(data, dict):
            data = {}
        repository_url = _text(data.get("repo"))
        repository_name = _text(source.get("name"))
        if not repository_name and repository_url:
            repository_name = repository_url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")
        return repository_name, repository_url, _text(data.get("branch"))
    return "", "", ""


def parse_yunxiao_webhook(payload: dict[str, Any], default_organization_id: str = "") -> ApprovalEvent:
    if not isinstance(payload, dict):
        raise ValueError("Webhook 请求体必须是 JSON 对象")
    data = _expanded_payload(payload)
    values = {field: _pick(data, aliases) for field, aliases in ALIASES.items()}
    if not values["pipeline_id"]:
        raise ValueError("Webhook 中缺少 pipelineId")

    repository_name, repository_url, branch = _source_details(payload)
    approver_keys = _pick_people(data, ("approvers", "approver", "validators", "validator", "auditors"))
    approver_open_ids = _pick_people(
        data,
        ("feishuapproveropenids", "feishu_approver_open_ids", "approveropenids", "approver_open_ids"),
    )
    return ApprovalEvent(
        organization_id=values["organization_id"] or default_organization_id,
        pipeline_id=values["pipeline_id"],
        pipeline_run_id=values["pipeline_run_id"],
        job_id=values["job_id"],
        pipeline_name=values["pipeline_name"] or f"流水线 {values['pipeline_id']}",
        stage_name=values["stage_name"],
        task_name=values["task_name"],
        build_number=values["build_number"],
        pipeline_url=values["pipeline_url"],
        message=values["message"],
        pipeline_tags=values["pipeline_tags"],
        pipeline_environment=values["pipeline_environment"],
        pipeline_remark=values["pipeline_remark"],
        repository_name=repository_name,
        repository_url=repository_url,
        branch=branch,
        executor_name=values["executor_name"],
        approver_keys=approver_keys,
        approver_open_ids=approver_open_ids,
        raw=payload,
    )
