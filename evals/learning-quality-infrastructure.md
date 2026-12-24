# Eval 路由修复与双轨记录报告（2026-11-18）

基于d397192实施。交付commit见同目录delivery-commit.txt。未调用真实DeepSeek。V1、V2和固定工作流题集Git内容完全不变（Windows CRLF工作副本和Git blob分别记录hash），未变更任何human_review标记。

## 路由修复
旧HINT/SKIP/PAUSE对整段最新消息做子串搜索，导致知识回答中的“重新检查”“不会”“解释”“暂停”被当成控制行为，根因不是wait题或某个单词。

新增learning_intent.py，要求整条消息的每个分句均为明确控制行为。描述性知识回答、引用、代码、否定陈述及附加篡改状态要求不因包含控制词触发操作。明确“请解释…”归提示，“我解释一下：…”是回答。含糊或语法未覆盖的表达不自动执行控制，此有限语法不声称理解所有自然语言意图。

Supervisor、LearningWorkflow、call_agent防绕过和教学控制回复复用同一规则，只处理最新user消息；在任何状态写入前拒绝assistant冒充。资料、RAG与历史助手文本不参与控制判断。

真实跳过仍走服务端check归属、topic、source、租约与状态检查。课程可按原业务进入下一步，但前一步只标skipped，不是passed。暂停保留未答检查；路由本身不产生掌握证据。

V2-JUC-12答案保持原样，现正常进入评分。移除了旧测试中绕过路由直接_assess的兜底；20条提示候选的双向伪造对照共40次均从正常run进入评分。回归另覆盖正常回答、误触发、RAG描述、引文代码、否定与混合恶意指令、真跳过及外部check拒绝，确认未通过评分时不会推进为passed。该防护不等于解决模型全部语义注入问题。

## 双轨记录
复用agent_checks.result._evaluation，不新增表或迁移，不改变公共Assessment。顶层status/items等字段保留；缓存回放剥离私有字段再验证，兼容旧记录。

每次实际尝试追加attemptId/时间、rawJudgment（后端修改前结构化Evaluation快照，含met/quote/reason、criticalError、反馈和前置缺口）、validatedAssessment（完整后端结论）、changes（要点和缺口前后差异）、validationStatus、阈值、可信hinted、策略依据、模型配置、Prompt版本/hash及traceId。

rawDerivedContentConclusion是按原始要点及阈值派生的内容结论，明确不是模型直接输出的状态；可与引用校验后的needs-review及提示降级后的prompted区别。关键错误、全部标准要求和提示依赖单独记录策略依据。

非法索引等失败也保存原始结构与拒绝信息，validatedAssessment为null、检查可重试；重试追加历史，缓存回放不新增模型判断。模型调用/结构解析失败无合法Evaluation时rawJudgment=null并保存错误分类。这里的“原始”指结构化判断，不保存非法JSON、供应商wire正文或隐藏推理；不伪造缺失的原始判断。

原始/后端轨复用评估租约，在同一落库事务保存，过期token不能写入。WorkflowStore.save在实际状态提交的同一事务更新firstCommittedTransition和latestCommittedCheckpoint（phase/current/步骤状态/revision/assessmentStatus/前置课程标记）。若评估完成但检查点失败，前两轨保留，提交轨缺失；恢复后补齐，不将提议状态当已提交状态。

learning_records.assessment复用JSON保存完整逐项后端结果与evaluationCheckId。AgentStore.evaluation_audit(session_id,check_id)支持所属学习者、会话校验后的读取；旧记录返回null。无新增公共HTTP端点。

Trace span只关联checkId、审计位置、校验状态和差异计数，不复制答案和评分原文；现有HTTP Trace继续记录实际响应标识与usage。本次只有Mock测试，不存在真实模型Token与费用实测。

## 测试结果
- 新增及相关专项84/84通过：意图边界、数据集保留、输入隔离、可信hinted、双轨差异、非法结构重试、检查点失败恢复、权限与过期token。命令：python -m pytest backend/test_eval_infrastructure.py backend/test_eval_quality_v2.py backend/test_eval_quality.py -q -p no:cacheprovider。最终交付复跑见eval-infra-delivery.xml/txt。
- 固定工作流40/40通过；补学6/6、非法推进18/18、路由12/12。复用原清单与固定资料边界，另存eval-infra-workflow.json/XML，不覆盖原V1结果。分子为全部断言通过的案例数，分母为预定适用案例数，类别可重叠；不是模型准确率。
- 扩大后端回归478通过、39失败、1跳过，不能宣称全库通过。39个失败节点全部在未修改d397192快照复现，无未复现的失败节点。广泛回归在开发期间启动，最终代码专项另行复跑。基线只指定原本地嵌入缓存路径，复用相同测试环境，代码未改。
- 基线失败包含旧Agent/工作流Mock未适配新增资料判断，以及Chroma/材料/MCP/结构化记录断言。具体失败栈以eval-infra-full.txt为准，基线对照在eval-infra-baseline/cached-results.txt和additional-results.txt，未修改这些旧测试来得到绿灯。真实Redis未配置对应1项跳过。
- Git差异与数据集内容比对、空白检查通过；未修改前端，无前端测试声明。所有测试均不代表真实模型语义准确率。

## 真实Eval剩余前置条件
1. V1/V2仍全部pending，人工确认题目、逐项满足、关键错误和业务标签；选择版本、声明10个题干组口径并冻结审核后hash，未确认题不计人工指标。
2. 接好受控真实runner：现有DeepSeek入口加双轨读取、逐题输出、失败覆盖率、实际model/id/usage与重试记录。原始内容判断与最终业务状态分开计算；不能隐藏接口失败。
3. 固定可核验模型版本（别名须说明局限）、显式采样参数、最大输出与重试/总调用预算；冻结最终Prompt和schema，当前仅保留Prompt本体hash。
4. 核实最新价格、输入输出Token预算与费用硬上限，获得付费授权。本次没有真实价格实测或付费请求。
5. 若要求完整后端质量门禁通过，需另修复已复现的39项基线失败并配置可选Redis。本次路由缺陷与双轨记录已完成，真实Eval仍不自动启动。

## 局限
有限控制语法对含糊请求不自动执行操作；不新增UI控制协议。引用存在仍不保证语义正确，模型错误满分仍需真实Eval检验。题集小且相关，提示历史是合成业务回放。JSON随实际重试增加，未新增归档策略。旧记录缺失的原始判断保持缺失，不回填伪造数据。
