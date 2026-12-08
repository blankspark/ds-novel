# 叙光 · 小说创作助手

一个聚焦小说写作的流式对话助手，支持多轮上下文、原生思考内容、创作模式、服务端历史记录和长内容连续阅读。

## 启动

项目需要 Python 3.12+，推荐使用 [uv](https://docs.astral.sh/uv/)。

```powershell
# 首次使用时复制模板，填写 OPENAI_API_KEY，并把 APP_PASSWORD 改成强密码
Copy-Item .env.example .env
uv sync
uv run python server.py
```

浏览器打开 <http://127.0.0.1:8010>。前端静态资源和后端 API 都由根目录的 `server.py` 启动，不需要再开第二个进程。

也可指定监听地址、端口和开发重载：

```powershell
uv run python server.py --host 0.0.0.0 --port 8010 --reload
```

## 远端部署

`deploy/` 目录提供一键部署脚本，服务以登录账号运行，只监听 `127.0.0.1:8010`；公网 HTTPS 由 Tailscale Funnel 提供，PWA 可直接安装。完整步骤见 [deploy/DEPLOY.md](deploy/DEPLOY.md)。

## 模型配置

模型与生成参数统一维护在 `config/llm.json`：

```json
{
  "model": "gpt-4.1-mini",
  "base_url": null,
  "max_tokens": 4096
}
```

`model` 是接口使用的模型名称；使用 OpenAI 兼容服务时设置 `base_url`，官方 OpenAI 可保持 `null`；`max_tokens` 是单次回复的最大输出。访问密钥从根目录 `.env` 的 `OPENAI_API_KEY` 读取，不进入模型配置和 Git。后端通过 LangChain `ChatOpenAI` 请求模型。

当前硅基流动模型默认关闭思考：`enable_thinking` 为 `false`，省略时也默认为 `false`。设置 `base_url` 时，该参数随请求发送；兼容服务需支持此参数。需要开启时，将 `config/llm.json` 中的 `enable_thinking` 改为 `true`。修改配置后需重启后端服务。

## 提示词结构

提示词全部直接放在 `prompts/` 根目录，并按职责合并：`novel_writer.md` 保存默认小说能力，`modes.md` 保存创作模式。`system.md` 专门留给用户填写，并在系统提示词末尾拼接，优先级高于默认创作规则。整个组合结果作为模型的 system 消息发送，优先于普通对话历史。

参考项目的实现，`ChatOpenAI` 转换层会保留兼容模型流中的 `reasoning_content`，并将它完整输出到前端的折叠思考区域，不再额外发起一次构思请求。

## 会话与历史

- LangGraph 使用 `.data/checkpoints.sqlite` 保存 checkpoint，以会话 ID 作为 `thread_id` 承载模型上下文。
- 页面历史保存在 `.data/sessions/<会话ID>.json`，包含标题、状态、用户消息、完整思考内容和正文。
- 左侧历史列表从服务端读取，不再依赖浏览器 `localStorage`。
- `.data/` 是运行数据目录，已加入 `.gitignore`。

## 目录

```text
backend/       FastAPI、LangChain 模型、LangGraph 与历史存储
config/        模型名称、密钥、地址和输出上限
deploy/        一键部署脚本与运维手册
frontend/      原生 HTML/CSS/JS 页面与流式渲染
prompts/       按职责拆分的 Markdown 提示词模块
.data/         SQLite checkpoint 与 sessions JSON（运行时生成）
tests/         基础测试
server.py      唯一启动入口
```

流式接口采用 NDJSON，每行一个事件。目前包含 `reasoning-*`、`text-*`、`tool-delta`、`notice`、`error` 和 `done`。第一轮不启用真实工具，但前端和协议已为工具调用卡片预留独立样式。

## 第一轮边界

- 暂不包含知识库、角色卡、文件上传、联网搜索或小说工程管理。
- 暂不执行模型工具调用；工具事件只完成协议与 UI 基础设施。
- 后续适合优先增加“作品项目 / 设定集 / 章节上下文”，而不是扩展通用 Agent 功能。
