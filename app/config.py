import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


def _csv(name: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in os.getenv(name, "").split(",") if item.strip())


def _json_map(name: str) -> dict[str, str]:
    raw = os.getenv(name, "{}")
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"环境变量 {name} 不是合法 JSON") from exc
    if not isinstance(value, dict):
        raise ValueError(f"环境变量 {name} 必须是 JSON 对象")
    return {str(k).strip().lower(): str(v).strip() for k, v in value.items() if str(v).strip()}


@dataclass(frozen=True)
class Settings:
    feishu_app_id: str = field(default_factory=lambda: os.getenv("FEISHU_APP_ID", ""))
    feishu_app_secret: str = field(default_factory=lambda: os.getenv("FEISHU_APP_SECRET", ""))
    feishu_chat_id: str = field(default_factory=lambda: os.getenv("FEISHU_CHAT_ID", ""))
    feishu_verification_token: str = field(default_factory=lambda: os.getenv("FEISHU_VERIFICATION_TOKEN", ""))
    feishu_api_base: str = field(default_factory=lambda: os.getenv("FEISHU_API_BASE", "https://open.feishu.cn/open-apis").rstrip("/"))
    default_approver_open_ids: tuple[str, ...] = field(default_factory=lambda: _csv("FEISHU_APPROVER_OPEN_IDS"))
    approver_mapping: dict[str, str] = field(default_factory=lambda: _json_map("APPROVER_MAPPING_JSON"))
    allow_any_approver: bool = field(default_factory=lambda: _bool("ALLOW_ANY_APPROVER", False))

    yunxiao_base_url: str = field(default_factory=lambda: os.getenv("YUNXIAO_BASE_URL", "https://openapi-rdc.aliyuncs.com").rstrip("/"))
    yunxiao_token: str = field(default_factory=lambda: os.getenv("YUNXIAO_TOKEN", ""))
    yunxiao_organization_id: str = field(default_factory=lambda: os.getenv("YUNXIAO_ORGANIZATION_ID", ""))
    yunxiao_webhook_token: str = field(default_factory=lambda: os.getenv("YUNXIAO_WEBHOOK_TOKEN", ""))
    resolve_missing_ids: bool = field(default_factory=lambda: _bool("YUNXIAO_RESOLVE_MISSING_IDS", True))

    database_path: Path = field(default_factory=lambda: Path(os.getenv("DATABASE_PATH", "./data/approvals.db")))
    request_timeout: float = field(default_factory=lambda: float(os.getenv("HTTP_TIMEOUT_SECONDS", "10")))
    callback_max_age_seconds: int = field(default_factory=lambda: int(os.getenv("CALLBACK_MAX_AGE_SECONDS", "300")))
    processing_stale_seconds: int = field(default_factory=lambda: int(os.getenv("PROCESSING_STALE_SECONDS", "30")))

    def require_feishu(self) -> None:
        missing = [name for name, value in {
            "FEISHU_APP_ID": self.feishu_app_id,
            "FEISHU_APP_SECRET": self.feishu_app_secret,
            "FEISHU_CHAT_ID": self.feishu_chat_id,
        }.items() if not value]
        if missing:
            raise ValueError("缺少飞书配置：" + ", ".join(missing))

    def require_yunxiao(self) -> None:
        if not self.yunxiao_token:
            raise ValueError("缺少云效配置：YUNXIAO_TOKEN")
        if not self.yunxiao_webhook_token:
            raise ValueError("缺少安全配置：YUNXIAO_WEBHOOK_TOKEN")
