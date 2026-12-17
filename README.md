# 云效 Flow × 飞书卡片审批（无 UI 版）

`yunxiao_Review` 是一个轻量的 FastAPI 服务：接收阿里云云效 Flow 的流水线通知，由飞书自建应用在群里发送审批卡片。授权用户点击「通过」或「拒绝」后，服务调用云效人工卡点 API，并更新原卡片。

本版**没有网页后台**，通过 `.env` 或进程环境变量配置。飞书审批人可通过默认名单、云效身份映射或 Webhook 指定，但**所有云效审批都使用同一个 `YUNXIAO_TOKEN`**，不会按操作人切换令牌。需要网页配置、群成员选择、审批日志页面或为每位审批人绑定个人 PAT 时，请使用独立项目 `yunxiao_Review_UI`。

## 快速开始

先在项目目录从模板创建 `.env`，再填写飞书和云效的真实参数：

```bash
test -f .env || cp .env.example .env
```

### Docker Compose

仓库中的 Compose 使用 `build: .` 构建镜像，通过 `env_file: .env` 注入运行时环境变量，对外映射 `8080` 端口。镜像已包含源码，且 `.dockerignore` 排除了 `.env`，不会把真实凭据打进镜像。

当前 Compose 仍有 `./:/app` 的整目录挂载，会用宿主机源码盖住镜像内源码，也会让容器看到宿主机的 `.env`。**如果部署时想运行镜像内的代码，保留 `env_file`，把 `./:/app` 改成仅挂载 `./data:/app/data`**，并保留其他需要的挂载。这样容器无需读取 `.env` 文件本身。若部署机直接使用已发布的镜像，再将 Compose 的 `build` 换成 `image`，部署机就不需要源码。

默认 SQLite 路径是 `/app/data/approvals.db`。在普通 Linux Docker 环境里，容器以 UID `10001` 运行；首次部署如果还没有 `./data`，可先创建可写目录。已有数据不要覆盖，先检查目录和数据库文件权限。

```bash
if [ ! -d ./data ]; then sudo install -d -m 0700 -o 10001 ./data; fi
docker compose up -d --build
docker compose logs -f yx_webhook
```

如果与 UI 版部署在同一台机器，请确认两边使用不同的 `container_name`，避免都叫 `yx_webhook`；两边也不要共用 SQLite 文件或数据目录。

### 本地运行

在本工作区使用顶层共享 Python 环境 `$HOME/data/.venv`，不在项目里另建虚拟环境。确认 `requirements.txt` 所列依赖可用、填好 `.env` 后执行：

```bash
"$HOME/data/.venv/bin/python" main.py
```

### `.env` 如何生效

- **程序直接运行时**：Python 启动时调用 `load_dotenv()` 查找并读取 `.env`，再通过 `os.getenv()` 获取配置。若同名变量已在进程环境里设置，默认不覆盖。
- **使用 Compose 的 `env_file: .env` 时**：Compose 在创建容器时把 `.env` 中的值注入容器环境。Compose 自动读取项目目录 `.env` 用于 `${变量}` 替换，并不等同于注入容器；注入依赖服务里的 `env_file` 或 `environment`。
- **修改 `.env` 后**：使用当前 Compose 的 `env_file` 时，执行 `docker compose up -d --force-recreate` 重新创建容器，不用重建镜像。只执行 `docker compose restart` 不会刷新已注入的环境变量。若是旧部署，**没有** `env_file`、只依靠挂载后的 `.env` 由 Python 直接读取，重启进程即可。

## 飞书应用与审批人配置

1. 创建并发布飞书**自建应用机器人**，授予以应用身份发送消息和更新卡片所需的权限，并将机器人加入目标群。不要用飞书群 Webhook 机器人代替自建应用，因为更新卡片必须使用与发送时一致的应用身份。
2. 在 `.env` 填写 `FEISHU_APP_ID`、`FEISHU_APP_SECRET` 和 `FEISHU_CHAT_ID`（`oc_…`）。在飞书「事件与回调」添加 `卡片回传交互（card.action.trigger）`，回调地址填 `https://你的域名/callbacks/feishu/card`，将 Verification Token 填入 `FEISHU_VERIFICATION_TOKEN`。本版使用明文回调和 Verification Token，不配置 `Encrypt Key`，对外部署请使用 HTTPS。
3. 按需要指定审批人：
   - **默认名单**：在 `FEISHU_APPROVER_OPEN_IDS` 填飞书用户的 `ou_…`，多个用英文逗号隔开。
   - **身份映射**：用 `APPROVER_MAPPING_JSON` 把云效账号、姓名或 `aliyunPk` 映射为飞书 Open ID。例如 `APPROVER_MAPPING_JSON='{"example":"ou_example"}'`。它只用于定位飞书审批人，不会绑定个人令牌。
   - **随通知指定**：Webhook 可传 `feishuApproverOpenIds`，也可用 `approvers` 或 `validators` 传可映射的云效身份。当没有从通知或映射获得审批人时，才使用默认名单。

保持 `ALLOW_ANY_APPROVER=false`。没有可用审批人时，默认拒绝发卡；卡片上的随机审批 ID 不替代服务端的操作人权限校验。

## 云效配置与 Webhook

1. 创建具备目标组织及流水线读写和审批所需权限的云效个人访问令牌（PAT），填入 `YUNXIAO_TOKEN`。中心版默认使用 `https://openapi-rdc.aliyuncs.com` 并填写 `YUNXIAO_ORGANIZATION_ID`；Region 版使用对应地域的 `YUNXIAO_BASE_URL`，组织 ID 通常留空。
2. 为 `YUNXIAO_WEBHOOK_TOKEN` 设置独立的强随机密钥。将云效任务通知指向 `https://你的域名/webhooks/yunxiao`，优先用 `X-Webhook-Token` 请求头传该密钥，**不是**传 `YUNXIAO_TOKEN`。若调用方只能传 URL，也支持 `?token=<Webhook 密钥>`；带密钥的 URL 可能进入代理或应用访问日志，应避免记录或公开完整 URL。
3. 建议在通知中明确传 `pipelineRunId` 和 `jobId`。如果缺失，且 `YUNXIAO_RESOLVE_MISSING_IDS=true`，服务查询最近的运行实例，只在能唯一定位匹配的 `WAITING` 人工卡点时补齐。

流水线通知示例：

```json
{
  "task": {
    "pipelineId": "183",
    "pipelineName": "生产发布",
    "stageName": "部署",
    "taskName": "生产审批",
    "buildNumber": "19",
    "message": "等待人工审批"
  },
  "globalParams": [
    {"key": "pipelineRunId", "value": "991"},
    {"key": "jobId", "value": "21212"},
    {"key": "feishuApproverOpenIds", "value": "ou_example"}
  ]
}
```

## 验证服务和配置

```bash
curl -fsS http://127.0.0.1:8080/health
```

健康检查成功只代表进程在运行。要检查**当前进程是否已读取 Webhook 密钥**，可发送一次带错误验证值的请求；它不会触发审批：

```bash
curl -sS -o /dev/null -w 'HTTP %{http_code}\n' \
  -X POST http://127.0.0.1:8080/webhooks/yunxiao \
  -H 'X-Webhook-Token: invalid-check-only'
```

返回 `401` 表示服务已配置密钥并拒绝该请求；返回 `503` 表示当前未配置 `YUNXIAO_WEBHOOK_TOKEN`。此检查不能验证真实飞书凭据或云效 PAT 是否有效，实际联调请使用测试流水线。

| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/health` | 检查进程是否运行 |
| `POST` | `/webhooks/yunxiao` | 接收云效任务通知并发送审批卡片 |
| `POST` | `/callbacks/feishu/card` | 接收飞书 URL 校验与卡片操作回调 |
| `POST` | `/webhook` | 兼容旧版的云效 Webhook 路径 |

## 审批记录与部署注意事项

- 审批记录默认写入 `data/approvals.db`。同一个组织、流水线、运行实例和任务的通知在已成功发卡后不会再次发送；并发点击由 SQLite 协调处理权。云效返回成功后更新卡片，失败则显示错误并允许重试。
- 部署时持久化数据目录，通过 HTTPS 反向代理接收回调，并避免在日志里记录密钥。当前以单实例运行；需要多实例时，应先改造共享审批存储和后台任务机制。
- `.env`、真实飞书和云效凭据以及数据库不要提交到仓库。可以提交 `.env.example`，但只能保留占位值。两个版本迁移数据时使用独立的 SQLite 备份，不直接共用数据库。
