> 历史阶段记录；最新恢复机制与运行条件见 deepseek-eval-recovery.md。

# DeepSeek Eval Runner 联调报告

本轮实现scripts/deepseek_eval_runner.py，默认拒绝付费请求；只有显式--authorize-paid会允许真实网络。实际没有调用DeepSeek。原V1/V2及人工审核状态未修改。

Runner按固定V2预选8题逐题创建独立测试学习者和MySQL会话，只接受TEST_DATABASE_URL且库名须以_test结尾；若配置了开发库，拒绝相同主机、端口、数据库。程序复用现有DeepSeek.complete、LearningAgents.run、LearningWorkflow检查点、AgentStore评估双轨与TraceStore。初始课程及检查由Runner构造，提示案例先走真实提示请求写入服务器检查状态，然后提交答案；评估输入为空reference，不能将候选标签、分类或标准答案作为模型输入。使用固定空资料来隔离资料检索，因此不覆盖RAG环节。Runner目前复用backend.test_mysql/notebook和backend.test_learning_agents/request作为测试数据构造器，部署环境需要测试依赖。

每个运行使用唯一run_id、独立输出目录及按题学习者、会话、检查和trace ID，result.json记录数据集及Prompt/schema hash、参数、逐题最终评分、原始判断与后端校验差异、流程提交结果、Trace ID及用量。运行中用原子替换写入清单。测试用合成用户与运行记录保留在隔离测试库，以便检查Trace；不会删除或修改普通用户数据。不要把该数据库用于真实用户业务。

控制：max 8题、16次HTTP请求、单次JSON输入12000 UTF-8字节、单次max_tokens=3000、temperature=0、模型deepseek-v4-pro。按输入字节的4倍及输出上限以峰时未命中单价预留预算，逐次使用响应usage估算实际费用。超过调用次数、输入大小或应用预算，在发出下一次请求前停止；网络失败或usage缺失时停止，避免继续扩大未知支出。4倍字节仅为预算代理，不是准确token计数或供应商硬费用上限；已发送请求的计费、供应商价格变动与潜在超额不可由本程序保证。供应商别名可能变更版本，Trace记录响应模型字段，不能锁定不可变模型版本。密钥只来自现有Settings，不写入结果。

16次请求×单次12000字节×4倍代理=768000输入token代理上界；输出上限48000 token。按2026-11-18官方峰时未命中输入$1.32/百万、输出$3.96/百万，对应约$1.20384，默认应用max-cost-usd=1.00会在代理预算不足时提前停止。旧预检约$0.274是实际8题内容的另一种字节代理估算，均不是承诺的实际收费上限。正式真实运行前需重新核实价格并明确预算。

离线验证：backend/test_deepseek_eval_runner.py及backend/test_deepseek_eval_preflight.py共10项，含8题Mock同路径、MySQL写入与跨用户拒绝、服务器hinted、原始/最终评分及持久化流程、Trace模型HTTP span、固定temperature和模型名、候选标签隔离、未授权拒绝、格式错误一次重试、usage缺失停止、预算不足不发HTTP。测试数据仍为合成数据，Mock不测真实模型质量。结果XML：data/test-runs/runner-final4.xml。

基线39项：此前完整回归中39个失败节点均在d397192基线复现，清单和栈见data/test-runs/eval-infrastructure-20261118/results.json及data/test-runs/eval-infra-full.txt。此次8题使用真实学习评估和数据库路径、外部模型Mock，绕开RAG资料检索并通过；这隔离了这些基线失败对当前空资料冒烟路径的影响，不证明有RAG的生产完整链路全部正常。39项并未修复，也不应声称全库通过。

重要未完成：Runner能在单进程内调用生产模型并做格式重试，但尚未实现进程中断后的同run_id恢复或事前持久化每次已预留调用预算；进程崩溃后不能安全判断请求是否已计费，不能直接恢复或自动重跑。Trace保存失败时也尚无完整恢复方案。现有业务层检查点恢复测试不能替代Runner级恢复测试。因此离线功能可运行，但在补齐恢复机制和对应验证前，不建议实际付费运行。正式人工准确率统计未接入Runner；所有预选案例仍pending，结果不能计为正式准确率。

授权并解决上述恢复缺口后，计划命令：
  .venv/Scripts/python.exe -m scripts.deepseek_eval_runner --authorize-paid --max-calls 16 --max-cost-usd 1.00
该命令不是供应商计费硬限额；本轮不要执行。输出在data/test-runs/deepseek-eval-runs/<run_id>/result.json。需要用户确认8题技术标注、预算与付费调用授权后才能实际调用；正式指标必须另选已人工确认案例。

定价依据：https://api-docs.deepseek.com/quick_start/pricing/
