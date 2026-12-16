import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)


class ExternalAPIError(RuntimeError):
    pass


@dataclass
class ResolvedGate:
    pipeline_run_id: str
    job_id: str
    validators: list[str]


class YunxiaoClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def _headers(self) -> dict[str, str]:
        return {"x-yunxiao-token": self.settings.yunxiao_token, "Accept": "application/json"}

    def _flow_path(self, organization_id: str) -> str:
        root = "/oapi/v1/flow"
        if organization_id:
            root += f"/organizations/{quote(organization_id, safe='')}"
        return root

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        url = f"{self.settings.yunxiao_base_url}{path}"
        async with httpx.AsyncClient(timeout=self.settings.request_timeout) as client:
            response = await client.request(method, url, headers=self._headers, **kwargs)
        if response.is_error:
            detail = response.text[:500]
            raise ExternalAPIError(f"云效 API 返回 HTTP {response.status_code}: {detail}")
        return response

    async def approve(self, organization_id: str, pipeline_id: str, run_id: str, job_id: str, action: str) -> None:
        operation = "pass" if action == "approve" else "refuse"
        root = self._flow_path(organization_id)
        path = (
            f"{root}/pipelines/{quote(pipeline_id, safe='')}/pipelineRuns/"
            f"{quote(run_id, safe='')}/jobs/{quote(job_id, safe='')}/{operation}"
        )
        response = await self._request("POST", path)
        if not response.content:
            return
        try:
            result = response.json()
        except ValueError:
            raise ExternalAPIError(f"云效 API 返回了无法识别的内容：{response.text[:200]}")
        successful = result is True or (
            isinstance(result, dict)
            and (result.get("success") is True or result.get("successful") is True or result.get("code") in (0, 200, "0", "200"))
        )
        if not successful:
            raise ExternalAPIError(f"云效 API 未确认操作成功：{json.dumps(result, ensure_ascii=False)[:300]}")

    async def resolve_gate(self, organization_id: str, pipeline_id: str, task_name: str) -> ResolvedGate:
        root = self._flow_path(organization_id)
        response = await self._request(
            "GET", f"{root}/pipelines/{quote(pipeline_id, safe='')}/runs", params={"perPage": 10, "page": 1}
        )
        runs = response.json()
        if not isinstance(runs, list):
            raise ExternalAPIError("ListPipelineRuns 返回格式不是数组")
        runs = sorted(runs, key=lambda item: item.get("startTime", 0), reverse=True)[:5]
        candidates: list[ResolvedGate] = []
        for run in runs:
            run_id = str(run.get("pipelineRunId", ""))
            if not run_id:
                continue
            detail_response = await self._request(
                "GET", f"{root}/pipelines/{quote(pipeline_id, safe='')}/runs/{quote(run_id, safe='')}"
            )
            detail = detail_response.json()
            for job in self._jobs(detail):
                if str(job.get("status", "")).upper() != "WAITING":
                    continue
                if task_name and str(job.get("name", "")).strip() != task_name.strip():
                    continue
                action_types = {str(item.get("type", "")) for item in job.get("actions", []) if isinstance(item, dict)}
                if action_types and not ({"PassPipelineValidate", "RefusePipelineValidate"} & action_types):
                    continue
                validators: list[str] = []
                for item in job.get("actions", []):
                    if not isinstance(item, dict):
                        continue
                    params = item.get("params") or {}
                    if isinstance(params, dict) and isinstance(params.get("validators"), list):
                        validators.extend(str(value) for value in params["validators"])
                candidates.append(ResolvedGate(run_id, str(job.get("id", "")), validators))
        unique = {(item.pipeline_run_id, item.job_id): item for item in candidates if item.job_id}
        if len(unique) != 1:
            raise ExternalAPIError(
                f"无法唯一定位 WAITING 人工卡点（匹配到 {len(unique)} 个）；请在 Webhook 中提供 pipelineRunId 和 jobId"
            )
        return next(iter(unique.values()))

    @staticmethod
    def _jobs(detail: Any) -> list[dict[str, Any]]:
        jobs: list[dict[str, Any]] = []
        if not isinstance(detail, dict):
            return jobs
        for stage in detail.get("stages", []):
            if not isinstance(stage, dict):
                continue
            stage_info = stage.get("stageInfo") or {}
            if isinstance(stage_info, dict):
                jobs.extend(item for item in stage_info.get("jobs", []) if isinstance(item, dict))
        return jobs


class FeishuClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._token = ""
        self._token_expires_at = 0.0
        self._lock = asyncio.Lock()

    async def _tenant_token(self) -> str:
        if self._token and time.monotonic() < self._token_expires_at:
            return self._token
        async with self._lock:
            if self._token and time.monotonic() < self._token_expires_at:
                return self._token
            async with httpx.AsyncClient(timeout=self.settings.request_timeout) as client:
                response = await client.post(
                    f"{self.settings.feishu_api_base}/auth/v3/tenant_access_token/internal",
                    json={"app_id": self.settings.feishu_app_id, "app_secret": self.settings.feishu_app_secret},
                )
            data = response.json()
            if response.is_error or data.get("code") != 0:
                raise ExternalAPIError(f"获取飞书 tenant_access_token 失败：{data}")
            self._token = data["tenant_access_token"]
            self._token_expires_at = time.monotonic() + max(int(data.get("expire", 7200)) - 120, 60)
            return self._token

    async def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {await self._tenant_token()}", "Content-Type": "application/json"}

    async def send_card(self, card: dict[str, Any]) -> str:
        async with httpx.AsyncClient(timeout=self.settings.request_timeout) as client:
            response = await client.post(
                f"{self.settings.feishu_api_base}/im/v1/messages",
                params={"receive_id_type": "chat_id"},
                headers=await self._headers(),
                json={
                    "receive_id": self.settings.feishu_chat_id,
                    "msg_type": "interactive",
                    "content": json.dumps(card, ensure_ascii=False),
                },
            )
        data = response.json()
        if response.is_error or data.get("code") != 0:
            raise ExternalAPIError(f"发送飞书卡片失败：{data}")
        return str(data["data"]["message_id"])

    async def patch_card(self, message_id: str, card: dict[str, Any]) -> None:
        if not message_id:
            raise ExternalAPIError("缺少飞书 message_id，无法更新卡片")
        async with httpx.AsyncClient(timeout=self.settings.request_timeout) as client:
            response = await client.patch(
                f"{self.settings.feishu_api_base}/im/v1/messages/{quote(message_id, safe='')}",
                headers=await self._headers(),
                json={"content": json.dumps(card, ensure_ascii=False)},
            )
        data = response.json()
        if response.is_error or data.get("code") != 0:
            raise ExternalAPIError(f"更新飞书卡片失败：{data}")
