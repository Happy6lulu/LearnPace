# Agent 链路追踪

## 复用与启用

保留已有 `agent_runs` 的父子运行、幂等结果、租约与事件数组，在原 `agent_trace.trace_sink` 事件中附加 Trace/Span ID；复用已有 runId、检查 ID、检查点和预测记录。新增 `0008_agent_traces` 迁移和一张有界 JSON 诊断表，不引入外部监控服务，不改变业务租约语义。

开发库已完成迁移。其他环境执行以下命令并重启 API：

```powershell
.venv/Scripts/python.exe -m alembic upgrade head
```

## 如何查看

`/api/chat`、`/api/chat/stream`、`/api/summarize` 每次生成新的服务端 Trace ID，忽略客户端自带的同名请求头。在浏览器开发者工具 Network 查看响应头 **`X-Trace-ID`**。普通聊天 JSON、SSE `done` 和 SSE `error` 也含 `traceId`；非流式错误保持原错误 JSON，从响应头获取 ID。

打开 API `/docs`，使用以下只读接口，也可直接访问对应 URL：

```text
GET /api/agents/traces/{trace_id}
GET /api/agents/traces?sessionId={学习会话ID}&limit=20
```

详情包含 `spans` 平铺数组和 `tree` 嵌套调用树；`forecasts` 按权限读取已有预测区间、样本 ID、用户可见依据和不确定性，不在 Trace 中重复保存预测文本。列表接口用于按会话查找最近请求。

旧 `GET /api/agents/runs?sessionId=...` 继续可用，新事件带 Trace/Span ID。同一个业务 requestId 重试仍复用业务结果，但每次 HTTP 请求有新的 Trace ID；命中缓存的步骤带 `reusedTraceIds`，可查看原执行链，不伪造新模型调用。

## 记录哪些信息

每个 Span 包括 `spanId`、`parentSpanId`、名称、Agent 角色、开始/结束时间（Unix 毫秒）、耗时（单调时钟毫秒）、成功/失败状态和脱敏错误。父步骤耗时包含子步骤，不能累加所有 Span 作为请求总耗时。

主要步骤有 `agent.request`、`main.route`、`agent.dispatch`、`call_agent`、`context.assemble`、`retrieval.hybrid`、`retrieval.vector_index`、`embedding.encode`、`model.complete`、`model.function_calling`、`model.http`、`model.validate`、`duration.history`、`duration.predict` 及各类 `save.*`。实际执行顺序和嵌套以 `tree` 为准。

ContextVar 保持 LangGraph 异步节点、`asyncio.create_task` 和 `asyncio.to_thread` 的父子关系。未执行的分支不会生成 Span。

- **模型：**`model.http` 记录角色、配置/返回模型名、上游 HTTP 状态、是否流式和实际 `prompt_tokens` / `completion_tokens` / `total_tokens`。每次 HTTP 尝试单独记账；汇总仅统计 `model.http`，不要重复统计父节点。格式失败另见 `model.validate`。
- **未知用量：**缺失字段为 `null`、`usage.status=unknown`，不自行补算 total。流式请求启用 `include_usage`，读取 `choices=[]` 用量尾帧，不累加累计计数；不完整流如已收到用量，也保留实值。本地嵌入的 token 用量未知。
- **检索：**只记查询 SHA-256 和字符数，不存原文；记录作用域、版本/序号过滤、阈值、Top-K、RRF 参数、两路候选 ID/分数/排名、完整融合排名及最终采用 ID。向量步骤标记是否触发精确空召回核验。
- **估时：**记录历史资格条件、采用的历史 ID/实际秒数/计时口径，以及预测区间、算法版本、缓存状态和预测记录 ID。结合 `forecasts` 中已有的用户可见预测依据，可排查“为什么给出这个时间”。“采用”指实际交给模型的记录，不代表可以观测模型内部关注程度。
- **保存：**关联 runId、检查 ID、预测 ID及检查点阶段/版本，可区分模型失败、输出校验失败、数据库保存失败、租约冲突和缓存复用。

## 权限、隐私与边界

身份来自服务端 AgentStore，查询按学习者过滤，有会话的 Trace 再校验会话归属；外部学习者和已删除/改归属会话返回 404，不接受客户端 userId/learnerId 作为身份。项目仍是本机默认学习者模式，没有新增账号登录系统。

Trace 不保存 Authorization、密钥、完整请求/响应、用户答案、资料正文、原始工具参数或模型内部思考。异常只记类型、受控原因和状态码，不记录异常原文。原有业务答案和运行输入仍按原业务设计保存，不复制到 Trace。

每请求最多 256 个 Span、每个属性对象最多 32 KiB，溢出标记 `droppedSpans` / `metadataTruncated`。请求结束独立导出，最多等待 1 秒；失败只输出 Trace ID 与固定告警，不阻断回复，也不打印数据库异常。未配置数据库、未迁移或导出失败时仍返回 ID，但可能无法查询。

当前按请求结束批量保存，强制终止进程可能丢失尚未导出的 Trace；没有跨进程追踪传播、实时进度查看或自动保留期清理。未记录提供商内部排队时间、模型内部思考、完整提示词或费用；缺少接口实际用量时无法可靠计算 token 总量。

## 验证结果（2026-11-16）

- 新增 14 项专项测试，覆盖完整主 Agent Function Calling→预测→规划→教学→保存、历史/预测关联、权限、真实用量字段解析、缺失字段、格式重试、429/网络超时、流式成功/失败/中断用量、并发隔离、重放关联原 Trace、跨任务/线程和取消、日志写入失败、慢导出超时及数量上限。
- 故障和并发测试使用可控模型响应、真实测试 MySQL；检索使用真实 Chroma 和可控嵌入验证关联，不作为模型效果或负载基准。
- 最终完整后端 237 项通过、1 项跳过（真实 Redis 未配置），耗时约 151 秒；前端 108 项通过，TypeScript 检查和生产构建通过。开发库升级 0008，`alembic check` 无差异。
- 真实 DeepSeek 隔离会话联调成功：Trace `94694d444fdf42199a500e99f21ed7e8`，37 个 Span，main→forecaster→planner→teacher，4 次模型请求用量均为接口实值；total_tokens 分别为 1411、417、756、2016，合计 4600。这只是一轮联调的实际用量。
- 联调快照：`data/test-runs/trace-live-94694d444fdf42199a500e99f21ed7e8.json`。隔离测试学习者及数据库记录已清理，示例请查看本地快照；后续正常学习的 Trace 可按上述接口查询。沙箱内首次真实网络失败也保存了失败 Trace，用量为未知；正常网络权限下重试后联调成功。
- 已重启本地 API 和开发服务，5173 页面、5173 的 API 代理及 8000 健康接口均返回 200；实际服务生成的校验失败 Trace 可查询，确认新迁移及读写权限路径生效。开发配置固定依赖扫描入口并排除 Python 环境、数据和测试产物目录，避免这些文件进入前端扫描/监听。
