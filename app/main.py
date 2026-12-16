import json
import logging
import secrets
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from app.cards import build_approval_card
from app.clients import ExternalAPIError, FeishuClient, YunxiaoClient
from app.config import Settings
from app.database import ApprovalStore
from app.models import Approval
from app.webhook_parser import parse_yunxiao_webhook

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("yunxiao-approval")

settings = Settings()
store = ApprovalStore(settings.database_path)
yunxiao = YunxiaoClient(settings)
feishu = FeishuClient(settings)


@asynccontextmanager
async def lifespan(_: FastAPI):
    store.initialize()
    yield


app = FastAPI(title="云效飞书审批服务", version="1.0.0", lifespan=lifespan)


def _webhook_token(request: Request, query_token: str) -> str:
    return request.headers.get("X-Webhook-Token", "") or query_token


def _verify_webhook_token(request: Request, query_token: str) -> None:
    if not settings.yunxiao_webhook_token:
        raise HTTPException(status_code=503, detail="服务端未配置 YUNXIAO_WEBHOOK_TOKEN")
    supplied = _webhook_token(request, query_token)
    if not supplied or not secrets.compare_digest(supplied, settings.yunxiao_webhook_token):
        raise HTTPException(status_code=401, detail="Webhook token 无效")


def _verify_feishu_payload(payload: dict[str, Any], request: Request) -> None:
    if not settings.feishu_verification_token:
        raise HTTPException(status_code=503, detail="服务端未配置 FEISHU_VERIFICATION_TOKEN")
    token = str((payload.get("header") or {}).get("token") or payload.get("token") or "")
    if not token or not secrets.compare_digest(token, settings.feishu_verification_token):
        raise HTTPException(status_code=401, detail="飞书 verification token 无效")
    app_id = str((payload.get("header") or {}).get("app_id") or "")
    if app_id and app_id != settings.feishu_app_id:
        raise HTTPException(status_code=401, detail="飞书回调 app_id 不匹配")
    timestamp = request.headers.get("X-Lark-Request-Timestamp")
    if timestamp:
        try:
            if abs(time.time() - int(timestamp)) > settings.callback_max_age_seconds:
                raise HTTPException(status_code=401, detail="飞书回调已过期")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="飞书回调时间戳无效") from exc


def _resolve_approvers(event) -> list[str]:
    result = list(event.approver_open_ids)
    for key in event.approver_keys:
        mapped = settings.approver_mapping.get(key.strip().lower())
        if mapped:
            result.append(mapped)
    if not result:
        result.extend(settings.default_approver_open_ids)
    return list(dict.fromkeys(item for item in result if item))


def _operator(event: dict[str, Any]) -> tuple[str, str]:
    operator = event.get("operator") or {}
    open_id = str(operator.get("open_id") or operator.get("openId") or "")
    name = str(operator.get("name") or operator.get("display_name") or "")
    return open_id, name


def _raw_card_response(approval: Approval, message: str, kind: str = "success") -> JSONResponse:
    return JSONResponse(
        {
            "toast": {"type": kind, "content": message},
            "card": {"type": "raw", "data": build_approval_card(approval)},
        }
    )


async def _execute_approval(approval_id: str, action: str) -> None:
    approval = store.get(approval_id)
    if approval is None:
        return
    try:
        await yunxiao.approve(
            approval.organization_id,
            approval.pipeline_id,
            approval.pipeline_run_id,
            approval.job_id,
            action,
        )
        final_state = "approved" if action == "approve" else "rejected"
        approval = store.finish(approval_id, final_state)
        logger.info("云效审批成功 approval_id=%s state=%s", approval_id, final_state)
    except Exception as exc:
        logger.exception("云效审批失败 approval_id=%s", approval_id)
        approval = store.finish(approval_id, "failed", str(exc))
    try:
        await feishu.patch_card(approval.message_id, build_approval_card(approval))
    except Exception:
        logger.exception("飞书卡片更新失败 approval_id=%s message_id=%s", approval_id, approval.message_id)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/webhooks/yunxiao")
@app.post("/webhook", include_in_schema=False)
async def yunxiao_webhook(request: Request, token: str = Query(default="")) -> dict[str, Any]:
    _verify_webhook_token(request, token)
    try:
        settings.require_feishu()
        settings.require_yunxiao()
        payload = await request.json()
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="请求体不是合法 JSON") from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    try:
        event = parse_yunxiao_webhook(payload, settings.yunxiao_organization_id)
        if not event.pipeline_run_id or not event.job_id:
            if not settings.resolve_missing_ids:
                raise ValueError("Webhook 缺少 pipelineRunId 或 jobId，且自动解析已关闭")
            gate = await yunxiao.resolve_gate(event.organization_id, event.pipeline_id, event.task_name)
            event.pipeline_run_id = gate.pipeline_run_id
            event.job_id = gate.job_id
            event.approver_keys.extend(gate.validators)
        approver_open_ids = _resolve_approvers(event)
        if not approver_open_ids and not settings.allow_any_approver:
            raise ValueError(
                "没有可用的飞书审批人 open_id；请配置 APPROVER_MAPPING_JSON、"
                "FEISHU_APPROVER_OPEN_IDS，或在 Webhook 中提供 feishuApproverOpenIds"
            )
        approval, created = store.create_or_get(event, approver_open_ids)
        if not created and approval.message_id:
            return {"code": 0, "message": "duplicate", "approval_id": approval.id}
        message_id = await feishu.send_card(build_approval_card(approval))
        approval = store.set_message_id(approval.id, message_id)
        logger.info(
            "已发送审批卡片 approval_id=%s pipeline_id=%s run_id=%s job_id=%s",
            approval.id, approval.pipeline_id, approval.pipeline_run_id, approval.job_id,
        )
        return {"code": 0, "message": "success", "approval_id": approval.id, "message_id": message_id}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ExternalAPIError as exc:
        logger.error("处理云效 Webhook 失败：%s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/callbacks/feishu/card", response_model=None)
async def feishu_card_callback(request: Request, background_tasks: BackgroundTasks) -> JSONResponse:
    try:
        payload = await request.json()
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="请求体不是合法 JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    _verify_feishu_payload(payload, request)

    if payload.get("type") == "url_verification":
        return JSONResponse({"challenge": str(payload.get("challenge", ""))})

    header = payload.get("header") or {}
    if header.get("event_type") != "card.action.trigger":
        raise HTTPException(status_code=400, detail="不支持的飞书回调类型")
    event = payload.get("event") or {}
    action_data = (event.get("action") or {}).get("value") or {}
    approval_id = str(action_data.get("approval_id") or "")
    action = str(action_data.get("action") or "")
    if not approval_id or action not in {"approve", "reject"}:
        raise HTTPException(status_code=400, detail="卡片操作参数无效")

    approval = store.get(approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="审批记录不存在")
    operator_open_id, operator_name = _operator(event)
    if not operator_open_id:
        raise HTTPException(status_code=400, detail="飞书回调缺少操作人 open_id")
    if approval.approver_open_ids and operator_open_id not in approval.approver_open_ids:
        return JSONResponse({"toast": {"type": "error", "content": "你不是这条流水线的指定审批人"}})
    if not approval.approver_open_ids and not settings.allow_any_approver:
        return JSONResponse({"toast": {"type": "error", "content": "该审批未配置授权人员"}})

    claim_status, approval = store.claim(
        approval_id,
        action,
        operator_open_id,
        operator_name,
        settings.processing_stale_seconds,
    )
    if claim_status == "final" and approval:
        return _raw_card_response(approval, "该审批已经处理")
    if claim_status == "busy":
        return JSONResponse({"toast": {"type": "info", "content": "审批正在处理中，请勿重复操作"}})
    if claim_status != "claimed" or approval is None:
        raise HTTPException(status_code=404, detail="审批记录不存在")

    background_tasks.add_task(_execute_approval, approval_id, action)
    return JSONResponse({"toast": {"type": "info", "content": "已受理，正在调用云效审批接口"}})
