import html
from urllib.parse import urlparse

from app.models import Approval


STATE_VIEW = {
    "pending": ("待审批", "orange", "⏳"),
    "processing": ("审批处理中", "blue", "🔄"),
    "approved": ("审批通过", "green", "✅"),
    "rejected": ("审批拒绝", "red", "⛔"),
    "failed": ("审批失败，可重试", "red", "❌"),
}


def _safe(value: str, empty: str = "未设置") -> str:
    return html.escape(value or empty, quote=True)


def _valid_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _at(open_id: str) -> str:
    return f'<at id={html.escape(open_id, quote=True)}></at>'


def build_approval_card(approval: Approval) -> dict:
    status_text, template, icon = STATE_VIEW.get(approval.state, (approval.state, "grey", "ℹ️"))
    mentions = " ".join(_at(open_id) for open_id in approval.approver_open_ids)
    elements: list[dict] = []
    if mentions:
        elements.append({"tag": "markdown", "content": f"{mentions} 你有一条云效流水线审批待处理"})

    elements.append(
        {
            "tag": "markdown",
            "content": "\n".join(
                [
                    f"**流水线：** {_safe(approval.pipeline_name)}",
                    f"**流水线标签：** {_safe(approval.pipeline_tags)}",
                    f"**流水线环境：** {_safe(approval.pipeline_environment)}",
                    f"**运行备注：** {_safe(approval.pipeline_remark, '未填写')}",
                    f"**代码仓库：** {_safe(approval.repository_name)}",
                    f"**部署分支：** {_safe(approval.branch)}",
                    f"**阶段：** {_safe(approval.stage_name)}",
                    f"**任务：** {_safe(approval.task_name)}",
                    f"**构建号：** {_safe(approval.build_number)}",
                    f"**触发人：** {_safe(approval.executor_name)}",
                    f"**审批状态：** {icon} **{status_text}**",
                ]
            ),
        }
    )
    if approval.message:
        elements.append({"tag": "markdown", "content": f"**通知内容：** {_safe(approval.message)}"})
    if approval.operator_name or approval.operator_open_id:
        # 飞书回调只提供 open_id；使用 at 标签让客户端渲染为真实用户名称。
        operator = _at(approval.operator_open_id) if approval.operator_open_id else _safe(approval.operator_name)
        verb = "已同意" if approval.action == "approve" else "已拒绝"
        elements.append({"tag": "markdown", "content": f"**审批人：** {operator}（{verb}）"})
    if approval.error_message:
        elements.append({"tag": "markdown", "content": f"**失败原因：** {_safe(approval.error_message)}"})

    if approval.state in {"pending", "failed"}:
        elements.append(
            {
                "tag": "column_set",
                "horizontal_spacing": "8px",
                "columns": [
                    {
                        "tag": "column",
                        "width": "weighted",
                        "weight": 1,
                        "elements": [
                            {
                                "tag": "button",
                                "text": {"tag": "plain_text", "content": "通过"},
                                "type": "primary",
                                "width": "fill",
                                "behaviors": [{"type": "callback", "value": {"approval_id": approval.id, "action": "approve"}}],
                                "confirm": {
                                    "title": {"tag": "plain_text", "content": "确认通过审批？"},
                                    "text": {"tag": "plain_text", "content": "确认后将调用云效 API 通过该人工卡点。"},
                                },
                            }
                        ],
                    },
                    {
                        "tag": "column",
                        "width": "weighted",
                        "weight": 1,
                        "elements": [
                            {
                                "tag": "button",
                                "text": {"tag": "plain_text", "content": "拒绝"},
                                "type": "danger",
                                "width": "fill",
                                "behaviors": [{"type": "callback", "value": {"approval_id": approval.id, "action": "reject"}}],
                                "confirm": {
                                    "title": {"tag": "plain_text", "content": "确认拒绝审批？"},
                                    "text": {"tag": "plain_text", "content": "确认后将调用云效 API 拒绝该人工卡点。"},
                                },
                            }
                        ],
                    },
                ],
            }
        )
    if _valid_url(approval.pipeline_url):
        elements.append(
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "查看云效流水线"},
                "type": "default",
                "width": "fill",
                "behaviors": [{"type": "open_url", "default_url": approval.pipeline_url}],
            }
        )

    return {
        "schema": "2.0",
        "config": {"update_multi": True, "wide_screen_mode": True},
        "header": {
            "template": template,
            "title": {"tag": "plain_text", "content": f"云效流水线审批 · {status_text}"},
        },
        "body": {"direction": "vertical", "padding": "12px 12px 12px 12px", "elements": elements},
    }
