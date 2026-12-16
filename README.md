# 云效 Flow × 飞书卡片审批

一个 FastAPI 服务：接收云效 Flow Webhook，使用飞书自建应用向群聊发送审批卡片；指定审批人点击“通过”或“拒绝”后，服务调用云效人工卡点 API，并在云效返回成功后更新原卡片。

## 处理流程

1. 云效向 `POST /webhooks/yunxiao` 发送任务通知。
2. 服务解析 `pipelineId`、`pipelineRunId`、`jobId` 和审批人。
3. 飞书应用向指定群聊发送交互卡片并 `@` 审批人。
4. 审批人点击按钮，飞书向 `POST /callbacks/feishu/card` 发送 `card.action.trigger` 回调。
5. 服务先校验回调和操作人权限，再在后台调用：
   - 通过：`PassPipelineValidate`
   - 拒绝：`RefusePipelineValidate`
6. 云效确认成功后，卡片变为绿色“审批通过”或红色“审批拒绝”，按钮消失。
7. 云效调用失败时，卡片显示“审批失败”和错误摘要，并保留按钮以便重试。

审批记录保存在 SQLite 中。相同 `organizationId + pipelineId + pipelineRunId + jobId` 的重复 Webhook 不会重复发卡；并发点击也只会有一个请求获得处理权。

## 一、飞书应用配置

### 1. 开通能力和权限

在飞书开放平台为自建应用启用机器人，并确保应用已发布且机器人已加入目标群。开通以下消息相关权限（后台名称可能随版本略有变化）：

- 以应用身份发送消息；
- 获取与更新群组中的消息；
- 更新应用发送的消息卡片。

本服务必须使用**应用机器人**发送卡片，不能继续用群 Webhook 机器人发送，因为更新卡片时调用身份必须与发送身份一致。

### 2. 配置卡片回调

在“事件与回调”中添加回调：

- 回调地址：`https://你的域名/callbacks/feishu/card`
- 回调类型：`卡片回传交互（card.action.trigger）`
- 将后台的 `Verification Token` 配置到 `FEISHU_VERIFICATION_TOKEN`

当前版本支持**明文回调 + Verification Token**。请不要在飞书后台配置 `Encrypt Key`；服务应部署在 HTTPS 反向代理之后。

### 3. 获取群 chat_id 和用户 open_id

- `FEISHU_CHAT_ID`：目标群的 `oc_...`。
- `FEISHU_APPROVER_OPEN_IDS`：默认审批人的 `ou_...`，多个用英文逗号分隔。
- 如果不同云效审批人对应不同飞书用户，用 `APPROVER_MAPPING_JSON` 建立映射，例如：

```env
APPROVER_MAPPING_JSON={"云效账号或姓名":"ou_xxx","aliyunPk":"ou_yyy"}
```

映射同时用于卡片 `@` 和点击权限控制。默认不允许未被指定的群成员审批。

## 二、云效配置

### 1. 创建个人访问令牌

创建云效 Personal Access Token，至少授予流水线运行任务读写权限，写入 `YUNXIAO_TOKEN`。中心版填写 `YUNXIAO_ORGANIZATION_ID`，Region 版留空并将 `YUNXIAO_BASE_URL` 改成对应地域接入点。

### 2. 配置 Webhook

Webhook 地址建议使用：

```text
https://你的域名/webhooks/yunxiao?token=<YUNXIAO_WEBHOOK_TOKEN>
```

如果调用方支持自定义 Header，更推荐：

```text
X-Webhook-Token: <YUNXIAO_WEBHOOK_TOKEN>
```

不要把飞书群机器人的 Webhook 地址填在云效里；应改为本服务地址。

云效标准任务通知示例通常只有 `pipelineId`、任务名和构建号，没有审批 API 必需的 `pipelineRunId` 与 `jobId`。本服务会查询最近的运行实例，并且**只在能够唯一定位同名且状态为 `WAITING` 的人工卡点时**自动补全，避免批错流水线。

更稳妥的方式是在 Webhook 的 `globalParams` 中传入以下字段（如果你的流水线模板能提供这些运行变量）：

```json
{
  "task": {
    "pipelineId": "183",
    "pipelineName": "生产发布",
    "stageName": "部署",
    "taskName": "生产审批",
    "buildNumber": "19",
    "pipelineUrl": "https://...",
    "message": "等待人工审批"
  },
  "globalParams": [
    {"key": "pipelineRunId", "value": "991"},
    {"key": "jobId", "value": "21212"},
    {"key": "feishuApproverOpenIds", "value": "ou_xxx,ou_yyy"}
  ]
}
```

审批人也可以通过 `approvers` / `validators` 字段传云效身份，再由 `APPROVER_MAPPING_JSON` 转成飞书 open_id。

## 三、运行

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# 编辑 .env 后直接启动；程序会自动加载该文件
python main.py
```

健康检查：

```bash
curl http://127.0.0.1:8080/health
```

测试 Webhook：

```bash
curl -X POST 'http://127.0.0.1:8080/webhooks/yunxiao' \
  -H 'Content-Type: application/json' \
  -H 'X-Webhook-Token: replace-with-a-long-random-secret' \
  --data-binary @sample.json
```

### Docker

```bash
docker compose up -d --build
```

代码或依赖更新后重新构建：

```bash
docker compose up -d --build --force-recreate
```

查看运行日志：

```bash
docker logs -f yx_webhook
```

生产环境应使用 HTTPS，并持久化 `/app/data`。如果运行多个实例，SQLite 共享方式不合适，应将审批存储和后台任务迁移到 Redis/PostgreSQL + 任务队列。

## 接口

| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/health` | 健康检查 |
| `POST` | `/webhooks/yunxiao` | 接收云效 Webhook 并发卡 |
| `POST` | `/callbacks/feishu/card` | 接收飞书 URL 校验和卡片操作回调 |
| `POST` | `/webhook` | 兼容原程序的旧路径 |

## 安全说明

- 云效入口必须配置强随机 `YUNXIAO_WEBHOOK_TOKEN`。
- 飞书回调会校验 `Verification Token`、`app_id` 和回调时间戳（若飞书发送该 Header）。
- 卡片中的随机 `approval_id` 只负责定位记录；服务端仍会校验点击者的飞书 `open_id`。
- 云效 token、飞书 App Secret 和 `.env` 不应提交到代码仓库。
- 默认 `ALLOW_ANY_APPROVER=false`；不要为了省配置在生产环境随意开启。
