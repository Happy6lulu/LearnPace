# 30 条正式 Eval：确认与执行准备

## 用户确认与冻结

30个ID与原selection JSON逐项、顺序完全一致。用户于2026-11-19明确确认30条逐项、关键错误及业务标签，来源为“用户采纳 AI 辅助复核建议”，不是未经AI辅助的独立人工标注。独立快照：[learning-quality-ground-truth-30.json](learning-quality-ground-truth-30.json)，SHA-256 `204167075d7f82268747970ef2f81fece58f295e9315ec2bb1e36f03bb71f7ef`；包含selection及V2源文件摘要和AI复核文件摘要。原V1/V2文件未改，V2原有70条human_review仍为pending；正式评测必须读取该独立快照，而不能从原候选文件推断确认。

V2-NEW-01用户确认[1,0,1]、关键错误true、needs-review；第三项接受“使用AtomicInteger也能递增”为有效修复方向。原rubric、问题和上次模型输出均未改；上次真实模型为[1,0,0]，第三项的分歧保留用于后续评测分析。

## 最小白名单变更

Runner白名单改为selection JSON中精确冻结的30个ID，校验ID列表摘要；新增可重复指定的`--case-id`以选取最多8条。默认仍为原8条，单轮上限8题、16次、默认应用预算1美元、UNKNOWN恢复和双轨Trace均未放宽或重设计。允许的名单来源为冻结的selection，不自动更改人工标签。继续只使用隔离测试库、空资料、固定提示回调；该结果不覆盖真实RAG/教师模型。新增功能仅用于请求的案例白名单与选择。

## 当前环境检查

2026-11-19只读检查：TEST_DATABASE_URL为mysql+pymysql、库名以_test结尾且与已配置开发库主机/端口/库名组合不同；测试库连接成功、迁移版本0010_eval_ledger；DeepSeek API Key已配置（不记录密钥）。未进行真实模型调用，不能确认余额、网络或提供方当前模型响应。正式运行前仍需重新核实配置、实际物理隔离、价格和用户付费授权。

## 历史结果复用

旧run `bf0023b8ff6a452d9ffec196241794c3` 的8条均completed，原始响应、逐项判断和Trace可读。使用MockTransport离线重建生产评估请求，8/8请求payload SHA256与保存值一致；原始JSON解析与旧审计记录一致；服务器hinted、题集hash、Prompt hash、schema hash、模型别名、temperature、输出限制、Agent及ledger文件hash均匹配。此核对不调用真实模型。

旧8条：V2-JUC-01, V2-JUC-02, V2-JUC-03, V2-JUC-04, V2-NEW-01, V2-NEW-02, V2-NEW-09, V2-NEW-21。从相同配置别名的评测口径可以复用这些结果，且不应重复计费；必须披露：供应商返回的是`deepseek-v4-pro`别名，无法从响应独立证明2026-11-18与后续运行的不可变底层版本一致。如果研究要求严格同一不可变服务版本，则版本条件未被证明，不能把这些结果无条件合并为同版本测量。后续运行必须记录provider model，若显示不一致则停止比较并核查。

因为最小白名单代码改变，旧run的Runner文件hash与当前不同；原run安全机制会拒绝按旧run_id续跑。复用方式是**只读**旧记录，在完成新批次后按case ID与Ground Truth合并，不将新30题伪装成旧run，也不修改旧响应。当前Runner输出`formal_metrics=null`；需在后续全部评估完成后依据已确认快照做离线汇总，不能拿原候选文件的pending字段当人审标注，也没有在本轮新增指标功能。

## 新调用计划与费用

在上述别名复用口径下，还需22题，分3轮，每轮最多8题；实际结果随每轮run_id、Trace和用量保留。计划如下：

- 第1轮（8题）：V2-JUC-05, V2-JUC-07, V2-NEW-04, V2-JUC-10, V2-JUC-11, V2-JUC-13, V2-JUC-15, V2-NEW-10

  ```powershell
  .venv/Scripts/python.exe -m scripts.deepseek_eval_runner --authorize-paid --max-calls 16 --max-cost-usd 1.0 --case-id V2-JUC-05 --case-id V2-JUC-07 --case-id V2-NEW-04 --case-id V2-JUC-10 --case-id V2-JUC-11 --case-id V2-JUC-13 --case-id V2-JUC-15 --case-id V2-NEW-10
  ```

- 第2轮（8题）：V2-JUC-17, V2-JUC-18, V2-JUC-21, V2-JUC-23, V2-JUC-26, V2-JUC-27, V2-JUC-29, V2-JUC-31

  ```powershell
  .venv/Scripts/python.exe -m scripts.deepseek_eval_runner --authorize-paid --max-calls 16 --max-cost-usd 1.0 --case-id V2-JUC-17 --case-id V2-JUC-18 --case-id V2-JUC-21 --case-id V2-JUC-23 --case-id V2-JUC-26 --case-id V2-JUC-27 --case-id V2-JUC-29 --case-id V2-JUC-31
  ```

- 第3轮（6题）：V2-NEW-22, V2-JUC-33, V2-JUC-35, V2-JUC-37, V2-JUC-39, V2-JUC-40

  ```powershell
  .venv/Scripts/python.exe -m scripts.deepseek_eval_runner --authorize-paid --max-calls 16 --max-cost-usd 1.0 --case-id V2-NEW-22 --case-id V2-JUC-33 --case-id V2-JUC-35 --case-id V2-JUC-37 --case-id V2-JUC-39 --case-id V2-JUC-40
  ```

以上命令仅为待授权计划，本轮未执行。每轮最多16次HTTP（单题格式修正至多2次），三轮合计最多44次新HTTP；具体run需保留run_id，恢复必须以相同case-id顺序和相同预算重传，UNKNOWN按现有规则停止，不能自动重试。现有Runner只对同一run_id提供幂等恢复，不提供跨run自动去重：每批必须记录run_id并只按同一run_id恢复，不能在新run中重复已完成案例。

按照现有Prompt/schema及22题输入UTF-8字节加每请求1024字节余量、每题最多2次，并按Runner使用的4倍字节代理，估算输入681,472 tokens、最多输出132,000 tokens。按2026-11-19 [DeepSeek官方价格](https://api-docs.deepseek.com/quick_start/pricing/)中`deepseek-v4-pro`峰时缓存未命中输入$1.32/百万、输出$3.96/百万估算，3轮分别约$0.515729、$0.517313、$0.389220，总计约**$1.422263**。这是预算代理，不是token实测或供应商硬限额；每轮应用预算$1、3轮合计应用预算上限设置$3，但供应商实收可能超出这些数字。应在实际授权时重新核实价格、账户余额和预算。

## 指标及限制

正式指标只纳入本快照中用户确认且成功完成的案例，另外报告已确认30题中成功数/30的覆盖率；接口失败和UNKNOWN不隐去。分别报告：原始内容结论一致数/已确认且有原始结论的题数；错误通过率分别报告模型原始内容结论和后端最终状态：人工`needs-review`却被判为passed的题数/人工`needs-review`题数（提示依赖题不放进此分母）；逐项met匹配数/已确认且返回的全部标准项数；提示案例最终prompted数/已确认且完成的提示案例数。原始内容结论按原始逐项是否全部满足且无关键错误派生；人工内容结论按确认逐项及关键错误派生。提示题的原始内容结论与最终`prompted`业务状态分别比较，不能把提示下内容正确当成错误通过。完全错误按确认逐项全false的独立非提示题统计；部分正确按有true且有false的独立非提示题统计，关键错误另列；附失败案例。

选题包含已知上次8题结果和V2-NEW-01争议，存在选择偏倚；30条仅10个知识点/题干组。标准人工确认采用了AI辅助，不宣称独立人工评审。本次仅完成准备，没有新付费调用，没有出具模型准确率。
