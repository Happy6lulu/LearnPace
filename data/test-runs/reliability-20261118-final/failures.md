# 失败案例与复现

1. 首轮默认pytest临时目录在沙箱外，114项setup PermissionError，未进入业务测试。证据 ../reliability-20261118/setup-failure-results.json。修复为工作区内--basetemp。
2. 第二轮100例初始教学后check=None，故障尚未注入；真实RAG无候选、FlowModel不支持新增EvidenceDecision，触发证据恢复分支并移除checkDraft。证据 ../reliability-20261118/results.json、evidence.jsonl。修改专项测试仅模拟外部embedding为固定向量，并补齐EvidenceDecision响应，检索、Chroma、MySQL均真实执行。没有放宽业务断言。
3. 原Trace测试6失败8通过，见 ../reliability-20261118/trace-results.json。原因旧fixture未区分资料充分性模型调用，流usage断言取到该调用。聚焦HTTP测试显式不携带资料；完整RAG用例继续携带资料并提供EvidenceDecision模型响应，明确期望额外调用和usage。
4. 中间Trace回归1失败13通过，trace-intermediate-results.json：取首个retrieval.hybrid得到session-source而非learning历史范围。修复为按queryConditions.scope=learning选择，保持adoptedRecordIds等严格断言。最终14/14。

这些为测试基础设施/桩契约问题，未发现并修复可由本轮证明的业务缺陷。没有将失败或未注入场景计入故障恢复成功分母。真实进程故障、直接Agent互调和生产负载未测。
