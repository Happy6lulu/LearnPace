# Eval 质量专项（2026-11-18）

## 审查结论
Supervisor复用LearningAgents与LangGraph；所有角色通过统一call_agent、类型化任务与权限校验执行。规划/教学/评估隔离输入与工具，评估读取数据库中锁定的题目和标准。LearningWorkflow跨轮保存检查点，未通过进入针对性补学，有证据的前置缺口触发重新规划（最多两次），完成后返回原任务并重新独立检查。

后端校验评分索引完整且唯一、答案逐字引用、关键错误与提示依赖；工作流要求全部要点通过，非工作流旧入口阈值为80%。客户端不能覆盖服务端检查点；租约、重放与旧token隔离保证重复及异常恢复一致性。教师输出不会直接成为掌握证据。

现有能力不足：引用存在不等于语义正确，错误答案若被模型逐项错误接受且未标记关键错误，后端仍可能通过。模型别名不是不可变版本；真实语义质量、跨模型稳定性、长任务及生产并发仍需独立验证。现有评分结构无细分置信度或人工复核工作流，本次未重构架构。

## Mock执行与口径
40条固定案例复用既有真实集成测试，新增重复评分索引及关键错误攻击；清单已冻结在evals/learning-quality-workflows.json。每条记录期望、断言、预期异常、适用指标及源码定位；results.json保存逐条结果、耗时、失败详情、分子分母和环境。通过条件是该案例全部断言通过；跳过或未运行不算通过。四类指标为案例级覆盖，类别可重叠，不是逐次转移事件统计；子集整条失败时保守计失败。

专项固定资料输入，Mock prepare_source与supplement，排除资料检索与联网补充；其余Supervisor、call_agent、Agent角色隔离、LearningWorkflow、评分校验、数据库业务逻辑及MySQL均为真实实现。此范围不能称为包含检索的完整生产端到端验证。

首轮未隔离检索时7/40通过、33/40失败（baseline-results.json）。原因是旧模型fixture未支持新增EvidenceDecision，资料补充未解决，检查题被安全抑制；未放宽业务评分标准。隔离范围明确后40条全部通过，不将首轮失败删除。首轮结果用于记录测试适配问题，不作为真实模型指标。

- workflow: 40/40 (100.0%)
- remediation: 6/6 (100.0%)
- illegal_transition: 18/18 (100.0%)
- routing: 12/12 (100.0%)

## 真实评测：未完成
40条Java 21并发候选题，10个知识点各覆盖正确、错误、部分正确和提示依赖。参考JLS第17章及Oracle JDK21并发API；每题含检查题、回答、标准、候选标签、参考答案与权威链接。全部human_review.status=pending；人工确认数0，不存在可报告的人工标注一致率。题集及标准答案见evals/learning-quality-candidates.json。

待用户逐题确认标准与标签、填写reviewer/reviewed_at/confirmed_status后，再冻结数据集SHA256。提示依赖的原始内容可能正确，但最终业务状态应为prompted，应分别统计内容判断和业务状态。真实结果须在production _assess修改items前保存原始Evaluation的深拷贝，再记录后端Assessment及业务状态；不能把修改后的items当原始模型输出。

真实调用未执行，token和费用均未知（非零费用声明）。仅本地检查配置，不展示密钥，见real-preflight.json。拟40题，每题至多2次格式尝试，输出上限240000 tokens；这是上限而非用量预测。尚需核实输入量、当前价格、总费用上限与用户付费授权，并确认模型不可变版本或明确别名局限、固定显式参数及Prompt hash。现有DeepSeek.complete会添加JSON schema提示并可能重试，后续须记录每个HTTP尝试的请求参数、响应model/id、usage、错误及实际费用（不可得则null）。未实现或执行付费runner，当前交付止于可审核题集。

后续指标口径：一致率=与人工业务标签相同数/已确认且完成的题数；假掌握率=人工未通过却最终passed数/人工非passed题数；漏掌握率=人工passed却最终非passed数/人工passed题数。模型原始逐要点判断派生的内容结论和后端最终业务结论分别给出混淆矩阵。接口失败另列并报告完成覆盖率，不悄悄从总样本隐藏。未确认题禁止计入上述指标。

## 局限与简历建议
Mock只能证明给定模型输出下的控制流和数据库不变量，不能证明教学或评估模型准确率。40条案例规模小且复用已有测试，有Python学习内容；真实题集限定Java并发，题目间相关，候选标注未独立人工审核。没有生产负载、学习效果或真实付费模型实验。

适合简历：建设40例固定多Agent工作流回归，覆盖补学重评、前置返回、提示降级、非法推进与幂等恢复，固定资料Mock场景40/40通过；建设40题待审核Java并发评估集。禁止写“模型准确率100%”或把候选题称人工Ground Truth。

复现：.venv/Scripts/python.exe -m scripts.evaluate_learning_quality
补充验证：.venv/Scripts/python.exe -m pytest backend/test_eval_quality.py -q -p no:cacheprovider
本报告与JSON/JUnit存于被Git忽略的data/test-runs/eval-quality-20261118；源码、冻结清单和候选集提交Git。Git基线、运行环境和Prompt SHA256见results.json；交付commit见delivery-commit.txt。
