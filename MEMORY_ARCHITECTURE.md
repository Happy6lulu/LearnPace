# 分层上下文、学习记录与耗时预测

本次在原有主Agent、统一call_agent工具和LangGraph学习闭环上增加forecaster角色。没有新增团队调度、远程Agent或另一个工作流框架。

## 执行流程

```text
用户提出学习目标
  → 校验服务端学习者与会话归属
  → MySQL完整消息 + Redis近期窗口 + 有覆盖范围的历史摘要
  → 主Agent/控制器选择任务
  → forecaster：理解任务 → calculate_duration查所属用户的合格记录
       有样本：程序计算区间、样本数、来源
       无样本：明确“缺少个人历史依据”的模型初估
  → 控制器接收预测并交给planner
  → planner使用该区间规划 → teacher教学并等待作答
  → assessor读取原题、原始答案和固定标准
  → 通过/补学/前置重新规划及返回，沿用原闭环
  → 保存结构化表现、计时和预测；未来相同目标可参考历史
```

控制器接收耗时结果并交接，不为转发结果额外调用一次昂贵的主模型。每个工作步骤仍通过唯一call_agent执行。新增调用示例：

```json
{"task":{"agent_type":"forecaster","task_message":"latest_user"}}
```

任务参数不能指定用户ID、原始历史或任意SQL。角色模型通过DEEPSEEK_FORECASTER_MODEL配置，默认继承DEEPSEEK_MODEL；摘要模型独立使用DEEPSEEK_SUMMARY_MODEL。

## 耗时计算与数据

现有算法主要位于前端，不能直接查询数据库。因此新增duration_service后端适配，沿用time-quality-v1的加权分位数、近期权重、异常值降权及保守区间；前后端使用同一数值用例验证。原有前端计算工具保留以兼容旧记录，但新请求不再从浏览器历史直接绕过后端；带服务端预测的练习恢复时，也不会被本地快捷估时覆盖。

- 口算直接查询原completions合格记录，匹配运算规则，按题数归一化；相关范围或题数会扩大区间。未合格、争议、计时无效、未来记录和当前会话不作为历史样本。
- 通用学习查询learning_records，按相同目标、domain/topic、难度、基础条件及有效计时口径筛选。难度不明确时不假装找到精确可比任务；基础未知时只保守参考同用户可比记录。原始答案不发送给预测模型，程序只返回区间、样本数量、来源ID和原因；规划/教学只接收区间和依据摘要。
- 无样本时使用预测Agent给出的初估，服务器固定标注缺少个人历史依据，不把“没有合格耗时样本”说成“用户没学过”，继续教学。
- 有既定任务时不覆盖原始预测。新增预测保存于duration_forecasts，主任务仍保留幂等和执行日志。

learning_records按不可变check_id去重，关联学习者/会话，保存目标、知识点、任务类型、预测规格及难度、累计记录用时、前台非等待用时、区间累计耗时、完成情况、原始答案和评估JSON。原agent_checks、messages、predictions、口算题目和作答等关系表继续保留。

elapsed_seconds沿用原累计会话计时：包括等待及后台，暂停时不累计；不是凭服务器时间戳推算的日历经过时间。effective_seconds为foreground-nonwaiting-v1前台非等待计时。duration字段记录相应学习区间，specification.scope说明是单次/知识点评估还是整个任务。缺失、计时倒退、分类不守恒、不确定计时都不编造有效时长。

只有完整计时覆盖、所有课程步骤独立通过且无跳过的整个任务，才成为通用预测候选样本；会汇总失败重试和前置补学实际投入，避免把单个小题时长当成整门课时长。旧课程中途接入、缺失测量、人工修正或有争议的记录保留但排除校准。难度是模型分类，未明确时记录unknown/NULL，不宣称是客观测量。计时来自客户端分类账，未实现防篡改计时认证。

## 三层上下文

1. **原始层**：MySQL保存完整聊天、原题、原始答案、评分标准、结构化结果和业务流程。Redis和摘要都不替代它。
2. **近期层**：Redis List保存可配置数量的最近已持久化消息，使用RPUSH/LTRIM/EXPIRE和事务更新；键包含数据库、服务端学习者和会话命名空间。先校验会话归属，再接触Redis。缓存范围与MySQL最新消息序号不一致、内容损坏、过期或Redis不可用时，从MySQL重建/降级。
3. **摘要层**：对话记忆接近预算时，调用LLM Summary整理较早消息，保存goal、progress、understanding、confusions、pendingTasks。context_summaries记录从0开始的连续覆盖范围及原文摘要哈希，校验后再衔接尚未覆盖的原文和近期窗口。更新同时比较版本、覆盖范围及来源摘要哈希，并在事务中核对完整批次原文和连续序号，避免并发写回旧摘要。摘要生成期间原文变化会拒绝写入；并发失败后重读服务端摘要和窗口。

摘要只覆盖实际输入的完整消息，不把未处理消息宣称为已经压缩。一次处理受预算限制的较早批次；特别长历史来不及处理或摘要失败时，保留旧摘要及原文，按预算选择近期内容，并记录未覆盖数量。历史不完整时不能断言用户没有学过。当前用户消息在12000字符输入上限内完整保留；特别长的旧消息可按消息上限裁剪，原文仍在MySQL，诊断中记录对应序号。

同时执行 Token 预算与兼容字符预算，任一阈值达到即可压缩。Token 计数使用 UTF-8 字节数的保守上界（并预留每条消息开销），不是供应商 tokenizer 的精确计数，中文可能提前触发压缩。该预算只覆盖对话记忆，不等于资料、系统提示词和固定业务状态合计的总窗口。摘要最大6000字符、单次摘要最多25秒；摘要失败不阻断必要的教学/评估。摘要可以遗漏细节，因此只作派生线索，不能用作独立掌握证据或评分标准。

## 按角色组装

| 角色 | 输入 |
| --- | --- |
| main | 当前问题、任务摘要、知识点概况、可用检查ID |
| forecaster | 本次目标/任务、基础线索、少量资料；历史样本由服务端程序查询，不提供整段聊天 |
| planner | 目标、课程进度、预测区间和样本数、相关经历及历史摘要 |
| teacher | 当前步骤、近期对话、理解/困惑摘要和评估薄弱点 |
| assessor | 原题、用户原始答案、固定评分要点、提示依赖和原文引用；不依赖摘要评分 |

前置补学的returnTo、步骤ID、待答题和评估结果仍独立保存于learning_flows。摘要不能修改或替代它们。已有测试覆盖先压缩，再前置补学，最后返回原知识点。

## 配置与运行

安装backend/requirements.txt并执行：

```powershell
.venv/Scripts/python.exe -m alembic upgrade head
```

0006_learning_memory只新增duration_forecasts、learning_records、context_summaries三张表，不改写旧迁移，不回填虚构难度或有效耗时。重启API加载新角色和上下文管理。

| 配置 | 默认值 | 用途 |
| --- | --- | --- |
| REDIS_URL | redis://127.0.0.1:6379/0 | 为空可停用缓存，安全降级MySQL |
| CONTEXT_WINDOW_MESSAGES | 12 | 近期窗口，支持2–100条 |
| CONTEXT_BUDGET_CHARS | 24000 | 对话记忆字符预算，支持12000–120000 |
| CONTEXT_SUMMARY_TRIGGER_RATIO | 0.8 | 摘要触发比例 |
| CONTEXT_SUMMARY_INPUT_CHARS | 24000 | 单次较早消息批次预算 |
| CONTEXT_REDIS_TTL_SECONDS | 86400 | 缓存有效期 |

已有Docker及MySQL Compose配置时，可用compose.yaml的memory profile启用Redis。也可单独启动本机缓存，不需要改MySQL：

```powershell
docker run -d --name time-agent-redis -p 127.0.0.1:6379:6379 redis:7-alpine redis-server --maxmemory 128mb --maxmemory-policy allkeys-lru
```

Redis只保留缓存，可以删除后从MySQL恢复；仅连接可信的本机或私网实例。当前仍是本机默认学习者模式，没有新增登录系统。服务层按服务器提供的学习者隔离；客户端传入不同learnerId/userId会被拒绝，模型不能选择用户身份。

真实Redis集成测试通过REDIS_TEST_URL显式启用；测试只操作自身命名空间，不执行flushdb。没有Redis时该项跳过，其余降级、窗口、摘要范围和数据隔离测试照常运行。


## 版本化压缩与状态优先级（2026-11-17）

执行 ` .venv/Scripts/python.exe -m alembic upgrade head` 应用 0009_context_versions：现有摘要初始化 version=1，后续成功更新递增；learning_checkpoints 独立保存最近一次压缩前的服务端 learning_flows 状态及 agent_checks 原题/答案/评估记录。快照失败则不调用摘要模型。快照只复制服务端记录，不采信客户端或摘要生成的流程状态；它是最近一次快照，原始业务表仍为恢复权威来源，不是历史版本档案。

上下文优先级沿用角色白名单：服务端流程/原题与评分依据、当前用户原文优先；历史摘要次之；未覆盖原文按近期优先纳入预算。摘要仅覆盖实际完整输入批次，当前消息永不压缩；超预算或读取上限产生的遗漏通过 omittedUncovered 明示。assessor 始终接收原题、固定标准和原始答案，teacher/planner 接收摘要，forecaster 不接收整段历史。

新增配置：CONTEXT_BUDGET_TOKENS（默认 24000，最小 256）、CONTEXT_SUMMARY_INPUT_TOKENS（默认 24000，最小 256）。原 CONTEXT_BUDGET_CHARS 和 CONTEXT_SUMMARY_INPUT_CHARS 继续作为附加上限。contextInfo 返回 budgetTokens 和 tokenCounting，learningSummary 返回 version 与覆盖范围。摘要并发冲突后重新读取服务端状态，避免把旧摘要拼接进已更新的窗口。
