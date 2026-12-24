# DeepSeek Eval 进程中断保护与安全恢复

基于41e9a0e；不调用真实DeepSeek，不修改V1/V2或人工审核状态。新增MySQL Alembic迁移0010_eval_ledger，包含eval_runs、eval_cases、eval_calls；只在TEST_DATABASE_URL隔离测试库使用。当前本地测试库已升级，alembic check无差异；测试库与已配置开发库的主机、端口和库名组合不同。其他环境须自行确认物理隔离，主机别名可能指向同一实例。

## 状态与恢复
run_id、案例ID、序号、请求次数、payload SHA256、预留金额、模型配置、检查关联和trace ID由MySQL保存。每个run使用MySQL GET_LOCK防止并发恢复。配置冻结数据集/Prompt/schema/Runner/评估Agent摘要、模型、temperature、输入输出限制、价格及预算，恢复不允许更改。运行开始先输出run_id；请保留它。测试用户和日志仅存独立测试库，密钥不写入台账或报告。

每次请求先事务提交PREPARED和预留金额，再提交SENDING，随后才执行HTTP。进程死亡后：
- PREPARED：确定未进入发送分支，标为CANCELLED并释放金额预留，再允许新尝试；原尝试保留并保守计入16次上限。
- SENDING：可能已送达或计费，恢复标记UNKNOWN，停止整个run，不自动重试。即使进程刚准备发送但实际未发送，也故意按UNKNOWN处理。
- RETURNED：响应正文和已知usage/估算费用已持久化；按payload hash重放，不再次发请求，继续走生产DeepSeek解析、评估校验及状态机。usage缺失时标记UNKNOWN，不能自动继续。
- COMPLETED：案例结果不可被后续写覆盖；恢复跳过。若业务评估已保存但案例结果尚未提交，复用相同请求ID与已有检查点/缓存恢复，避免再次付费。

若运行输出目录已存在而MySQL缺失对应run，或运行台账中的案例列表不完整，Runner拒绝继续并要求人工核查，不把可能的数据回滚当成新运行。案例初始化在建档前保存固定上下文，以固定operation ID幂等建档；进程在保存上下文、建档或创建检查后退出也能安全重新初始化。旧检查在真正发送前可被新的检查替代，不会产生外部调用。请求前保存Trace快照；正常情况下保存模型HTTP span，用量已在调用表和Trace留痕；进程死亡时恢复将未完成Trace标记interrupted，新Trace与call记录分别保留。中断后未必有完整业务Trace，不能伪称其正常结束。

UNKNOWN时恢复命令仅报告unknown_call_ids。只有人工检查提供方账单、对应Trace和MySQL记录后，若明确接受可能重复计费，才可使用对应call ID及--accept-duplicate-billing-risk继续；该动作保留原调用记录和预留，并占用原请求次数。该开关是操作方对风险的明示接受，不证明此前请求未计费。

## 进程级验证
backend/test_eval_process_recovery.py使用独立Python进程、os._exit(77)、真实隔离MySQL和HTTP MockTransport，不访问DeepSeek。覆盖发送前PREPARED、发送后SENDING、响应已保存但业务结果未完成、业务结果保存前、提示案例响应恢复，以及初始化上下文/建档/创建检查后退出。还验证第一题完成而第二题发送前崩溃时，只发送第二题；输出目录存在但数据库缺失run时拒绝调用。测试检查预留、请求尝试、同run恢复、返回值、双轨、完成结果不可覆盖、HTTP发送次数和旧Trace interrupted状态。另测UNKNOWN不自动重试、错误call ID拒绝、明确接受重复扣费风险才继续、跨实例预算限制、运行锁和过期状态写入拒绝。

backend/test_deepseek_eval_runner.py验证8题同路径Mock、服务器hinted、用户隔离、模型/temperature、逐项结果/双轨/Trace、无授权禁网、格式重试、未知usage和预算停止；backend/test_eval_infrastructure.py及backend/test_eval_quality_v2.py验证控制路由、学习业务、检查点、提示和题集保护。合并去重108项通过；先运行完整回归107项，再在最终运行状态修正后复跑Runner、预检和独立进程测试27项。精确逐项结果见data/test-runs/deepseek-eval-recovery-20261118/results.json与JUnit；两轮结果不简单相加。使用的Mock不是模型准确率。

原有39项基线失败仍未修复：此前全部在d397192复现。本轮重跑与评估交接相关3项仍失败，具体为test_all_roles_use_one_executor_and_persist_typed_tasks、test_http_sse_runs_planning_teaching_and_failed_assessment_handoff、test_resume_reuses_completed_assessment_after_checkpoint_failure，旧测试无法取得check，见data/test-runs/eval-ledger-baseline-check.txt。当前8题冒烟明确使用空资料及服务端预建检查，已经由同一真实业务/评估/MySQL链路和Mock HTTP验证；提示教学回调仅返回固定文本，不调用真实教师模型；不覆盖这些失败涉及的RAG资料判断/SSE教学出题链路，不能据此宣称全后端通过。

## 费用及剩余风险
建议8题、最多16次请求、每次输入JSON最多12000 UTF-8字节、max_tokens=3000、temperature=0；最大输出请求量48000 tokens。按此前8题预检输入字节预算63452乘Runner的4倍代理、峰时未命中输入$1.32/百万和输出$3.96/百万，估算约$0.5251；按16次均达到单次输入上限的4倍代理，估算约$1.20384。默认应用预算$1.00会在预留不足时停止，但真实费用可能因token代理不准确、供应商计费/价格变化、响应丢失或实际用量超预留而超过应用预算；它不是供应商硬限额。人工接受UNKNOWN重试可能再计费，最多仍受同run 16条调用日志限制；另启新run会重置应用预算。定价核对来源：https://api-docs.deepseek.com/quick_start/pricing/ ，2026-11-18，真实调用前应再次确认。

DeepSeek模型别名deepseek-v4-pro、temperature=0和Prompt/schema固定并在请求中发送；服务端不可变模型版本无法保证，Trace记录提供方返回的model。未实际验证真实端点、凭据、价格或供应商使用量；第一次付费调用可能因网络、协议、余额或服务端配置失败。

UNKNOWN意味着结果可能丢失且可能已经计费，若提供方不提供可核对的单请求账单/响应，无法自动重建；不承诺零重复收费或零丢失。MySQL在发送中不可用、机器/数据库同时损坏、数据库备份恢复丢失最新事务或GET_LOCK连接中断造成的跨进程异常仍需人工核查；状态转换使用条件更新，已完成案例不可覆盖，但这不是分布式事务或供应商端幂等。中断Trace可能只有已保存的部分span。测试数据和Provider响应日志留在测试库，应按本地数据保留策略管理。

## 运行条件与命令
受控真实冒烟的本地技术路径和Mock故障验证已具备；仍需用户明确授权付费、核实费用、确认使用隔离测试库及运行前迁移0010；不可将8个pending候选的符合率作为正式准确率。测试库已在本机升级，其他环境不得对开发/生产库误执行迁移。执行时应用不会自动设置供应商账户的预算硬限额。

授权后的初次运行：
  .venv/Scripts/python.exe -m scripts.deepseek_eval_runner --authorize-paid --max-calls 16 --max-cost-usd 1.0

同run正常恢复（必须保持初次参数及代码/数据摘要一致）：
  .venv/Scripts/python.exe -m scripts.deepseek_eval_runner --authorize-paid --run-id <run_id> --max-calls 16 --max-cost-usd 1.0

若结果是UNKNOWN，先人工检查输出的unknown_call_ids。只有确认接受可能重复计费并另行授权时，才执行：
  .venv/Scripts/python.exe -m scripts.deepseek_eval_runner --authorize-paid --run-id <run_id> --max-calls 16 --max-cost-usd 1.0 --acknowledge-unknown <call_id> --accept-duplicate-billing-risk

这些均是未来操作说明；本轮未执行。每个run结果最终写data/test-runs/deepseek-eval-runs/<run_id>/result.json；异常退出时MySQL为权威记录，result.json可能不存在或不是最新状态。正式模型准确率依然需要人工确认标签和独立正式评测流程。
