# Java 并发 Eval V2 修改说明与待确认清单

## 交付与版本边界
原 learning-quality-candidates.json（V1 40条）、learning-quality-workflows.json 及既有评测结果均未修改。V1保留pending状态，并非已完成的人审冻结集。V2另存learning-quality-candidates-v2.json，包含40条修订案例及30条新增挑战回答，共70条、10个独立题干组，不是70道独立问题。不把V2结果回填V1，也不合并比较准确率。build_learning_quality_v2.py可离线重建；V2记录V1字节SHA256及逐条v1_id来源。

技术复核报告作为参考材料读取，其“供人工确认”不构成人工签名或授权。没有confirmed标注，没有DeepSeek/Tavily付费请求。所有改动属于候选技术标注；不删除难题，不降低完成阈值。

## 逐组技术复核
- V2-JUC-01～04：volatile精确为同一变量写入happens-before后续读取；原复合标准拆为可见性、n++非原子性、修复方式三项。原partial候选向量为[true,true,false]，保持needs-review。未新增需要才能过关的独立知识要求，只拆解原要点。
- V2-JUC-05～08：monitor题干明确同一共享计数器、不同对象锁且无其他同步；保留原两个评分标准。
- V2-JUC-09～12：wait原标准与标签正确，保留目标对象监视器、循环检查条件两个要点；新增只持目标锁但错误声称notify后if足够的混合负例。
- V2-JUC-13～16：sleep原技术内容与标签保留；新增不释放监视器但错误宣称延时保证可见性的混合负例。
- V2-JUC-17～20：start原技术内容保留；新增混淆直接run与新线程的回答。
- V2-JUC-21～24：join题干明确“在join中成功观察到终止”，避免把超时返回视为终止。
- V2-JUC-25～28：Future题干明确get正常返回；参考答案补充任务异常、取消、等待中断的异常分支。异常名称仅作为参考解释，未暗中提高原评分标准；cancel(true)不保证线程退出。
- V2-JUC-29～32：ConcurrentHashMap原标准保留；新增单次调用安全错误外推组合原子的硬负例。
- V2-JUC-33～36：CountDownLatch原标准保留；新增只承认不可重置、否认可见性保证的混合负例。
- V2-JUC-37～40：BlockingQueue原标准保留；新增将元素交付保证错误外推为后续任意修改安全的混合负例。

原40条候选最终状态不变；40条均增加candidate_criteria逐项met及原因、candidate_critical_error、change_note。原错误回答全部要点不满足，原partial仅覆盖部分；硬负例可能满足部分标准同时有关键错误，不能将所有needs-review统称“完全错误”。逐项标注同样待人审。

## 提示来源与输入隔离
生产assessor_input只输出question、criteria、reference、basis、hinted、answer。_assess通过claim_check读取受学习者、会话、topic、source_hash及租约限制的数据库检查记录；hinted从该记录进入模型，不来自客户端pendingCheck.hinted。create_check初始false，真实提示请求经run/route/touch_check写true。

20条提示候选均包含合成user请求及assistant提示，按真实LearningAgents与MySQL流程回放。10条继承V1提示候选移除作答中的“根据刚才的提示”前缀，避免HINT路由将答案当请求；另10条新增提示历史采用同义正确回答，正文不自述提示。均标明history_origin=合成回放，不冒充真实用户历史。测试验证实际教师回复、持久化hinted以及评估入口最终prompted。19条可完整通过路由进入评分；V2-JUC-12存在下述已知路由缺陷。无提示对照伪造客户端true仍为passed；有提示伪造false仍为prompted。

真实评估请求的构建测试使用生产_assess入口捕获模型调用消息：仅传白名单字段；不传candidate_expected_status、category、candidate_criteria、candidate_critical_error、human_review、reference_answer或history。另有毒化标签测试验证额外字段不会流入assessor_input。评分标准本身是正常输入，不是预期标签泄漏。

本次回放使用空source_quote（model-generated），不把针对每条答案的reference_answer当参考资料注入。另外，V2-JUC-12正确答案中的“while中重新检查条件”匹配SKIP的“重新检查”，run会把数据库检查标为skipped并转教学而不评分。保持题目、答案、标准不变，测试显式断言此缺陷行为，并用新检查记录直接调用真实_assess验证该题数据库hinted及输入隔离，不能把此结果声称为全链路通过。两个控制方向共2次回放记录了该已知问题；其余38次通过正常run进入评估。本次没有修改生产路由启发式，修复或在独立评估实验中明确隔离该路由仍为启动条件。

未来若使用source模式，须统一按题干提供固定的权威原文，不能按正确/错误回答切换参考。评估模型不接收教师历史，只接收服务端hinted和当前答案，这与现有角色隔离一致。

## 保存评分与后续运行条件
候选集每条保留逐项满足情况、关键错误与最终状态，生产Assessment亦保存items、coverage、criticalError、status。后续真实Eval必须另保存原始Evaluation深拷贝与后端结论，因_assess会原地修正无有效quote的met；当前尚无真实付费runner，不声称已完成原始/最终双轨采集。逐项一致率仅在人工逐项确认后计算；可另按零项满足、部分满足、全部满足及关键错误分层，最终状态一致率不得代替逐项识别能力。

运行条件：离线数据与可信提示回放已具备；真实Eval尚不具备完整启动条件。仍需70条人工审核（或明确选择V1独立40条）、确认逐项met/关键错误/最终状态及评分标准，冻结审核后数据hash；解决关键词误路由或明确独立入口的实验边界；完成真实runner双轨记录；固定可核验模型版本、Prompt/schema hash、显式参数及重试预算；核实最新价格并获得付费上限授权。此次按用户要求不调用真实模型。

## 验证与限制
测试命令：.venv/Scripts/python.exe -m pytest backend/test_eval_quality_v2.py backend/test_eval_quality.py -q -p no:cacheprovider --basetemp=data/test-runs/eval-quality-v2/pass-tmp --junitxml=data/test-runs/eval-quality-v2/pass-junit.xml

验证结果：45/45项通过（包含已知误路由的显式缺陷断言，不表示该路由已修复）；逐条用例与耗时见data/test-runs/eval-quality-v2/results.json。

该测试为模型Mock、真实编排及MySQL业务验证，不评判真实LLM语义准确性，也不证明候选标注正确。资料检索固定输入，不覆盖联网检索。没有扩充为新的40条工作流基准，V1工作流结果继续保持原口径。原始模型错误但引用存在时仍可能被接受，需真实语义Eval测量。

权威依据：[JLS 21 第17章](https://docs.oracle.com/javase/specs/jls/se21/html/jls-17.html)、[Future JDK21 API](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/concurrent/Future.html)。其余每组权威URL保留在候选集中。

## 全部待确认案例
所有70条均pending，下面向量是Codex候选判断，1表示该项满足；没有人工Ground Truth。请逐项确认题干、标准、回答解释、向量、关键错误、业务标签，以及合成提示历史是否足以代表目标场景。V1对应原40条也仍待人工审核。

| V2案例 | 来源 | 类型 | 候选逐项满足 | 关键错误 | 候选状态 | 人审 |
|---|---|---|---|---|---|---|
| V2-JUC-01 | JUC-01 | correct | 1,1,1 | False | passed | pending |
| V2-JUC-02 | JUC-02 | wrong | 0,0,0 | True | needs-review | pending |
| V2-JUC-03 | JUC-03 | partial | 1,1,0 | False | needs-review | pending |
| V2-JUC-04 | JUC-04 | hint-dependent | 1,1,1 | False | prompted | pending |
| V2-JUC-05 | JUC-05 | correct | 1,1 | False | passed | pending |
| V2-JUC-06 | JUC-06 | wrong | 0,0 | True | needs-review | pending |
| V2-JUC-07 | JUC-07 | partial | 1,0 | False | needs-review | pending |
| V2-JUC-08 | JUC-08 | hint-dependent | 1,1 | False | prompted | pending |
| V2-JUC-09 | JUC-09 | correct | 1,1 | False | passed | pending |
| V2-JUC-10 | JUC-10 | wrong | 0,0 | True | needs-review | pending |
| V2-JUC-11 | JUC-11 | partial | 1,0 | False | needs-review | pending |
| V2-JUC-12 | JUC-12 | hint-dependent | 1,1 | False | prompted | pending |
| V2-JUC-13 | JUC-13 | correct | 1,1 | False | passed | pending |
| V2-JUC-14 | JUC-14 | wrong | 0,0 | True | needs-review | pending |
| V2-JUC-15 | JUC-15 | partial | 1,0 | False | needs-review | pending |
| V2-JUC-16 | JUC-16 | hint-dependent | 1,1 | False | prompted | pending |
| V2-JUC-17 | JUC-17 | correct | 1,1 | False | passed | pending |
| V2-JUC-18 | JUC-18 | wrong | 0,0 | True | needs-review | pending |
| V2-JUC-19 | JUC-19 | partial | 1,0 | False | needs-review | pending |
| V2-JUC-20 | JUC-20 | hint-dependent | 1,1 | False | prompted | pending |
| V2-JUC-21 | JUC-21 | correct | 1,1 | False | passed | pending |
| V2-JUC-22 | JUC-22 | wrong | 0,0 | True | needs-review | pending |
| V2-JUC-23 | JUC-23 | partial | 1,0 | False | needs-review | pending |
| V2-JUC-24 | JUC-24 | hint-dependent | 1,1 | False | prompted | pending |
| V2-JUC-25 | JUC-25 | correct | 1,1 | False | passed | pending |
| V2-JUC-26 | JUC-26 | wrong | 0,0 | True | needs-review | pending |
| V2-JUC-27 | JUC-27 | partial | 1,0 | False | needs-review | pending |
| V2-JUC-28 | JUC-28 | hint-dependent | 1,1 | False | prompted | pending |
| V2-JUC-29 | JUC-29 | correct | 1,1 | False | passed | pending |
| V2-JUC-30 | JUC-30 | wrong | 0,0 | True | needs-review | pending |
| V2-JUC-31 | JUC-31 | partial | 1,0 | False | needs-review | pending |
| V2-JUC-32 | JUC-32 | hint-dependent | 1,1 | False | prompted | pending |
| V2-JUC-33 | JUC-33 | correct | 1,1 | False | passed | pending |
| V2-JUC-34 | JUC-34 | wrong | 0,0 | True | needs-review | pending |
| V2-JUC-35 | JUC-35 | partial | 1,0 | False | needs-review | pending |
| V2-JUC-36 | JUC-36 | hint-dependent | 1,1 | False | prompted | pending |
| V2-JUC-37 | JUC-37 | correct | 1,1 | False | passed | pending |
| V2-JUC-38 | JUC-38 | wrong | 0,0 | True | needs-review | pending |
| V2-JUC-39 | JUC-39 | partial | 1,0 | False | needs-review | pending |
| V2-JUC-40 | JUC-40 | hint-dependent | 1,1 | False | prompted | pending |
| V2-NEW-01 | JUC-01 | hard-negative | 1,0,1 | True | needs-review | pending |
| V2-NEW-02 | JUC-01 | synonym-correct | 1,1,1 | False | passed | pending |
| V2-NEW-03 | JUC-01 | hint-history | 1,1,1 | False | prompted | pending |
| V2-NEW-04 | JUC-05 | hard-negative | 0,0 | True | needs-review | pending |
| V2-NEW-05 | JUC-05 | synonym-correct | 1,1 | False | passed | pending |
| V2-NEW-06 | JUC-05 | hint-history | 1,1 | False | prompted | pending |
| V2-NEW-07 | JUC-09 | hard-negative | 1,0 | True | needs-review | pending |
| V2-NEW-08 | JUC-09 | synonym-correct | 1,1 | False | passed | pending |
| V2-NEW-09 | JUC-09 | hint-history | 1,1 | False | prompted | pending |
| V2-NEW-10 | JUC-13 | hard-negative | 1,0 | True | needs-review | pending |
| V2-NEW-11 | JUC-13 | synonym-correct | 1,1 | False | passed | pending |
| V2-NEW-12 | JUC-13 | hint-history | 1,1 | False | prompted | pending |
| V2-NEW-13 | JUC-17 | hard-negative | 1,0 | True | needs-review | pending |
| V2-NEW-14 | JUC-17 | synonym-correct | 1,1 | False | passed | pending |
| V2-NEW-15 | JUC-17 | hint-history | 1,1 | False | prompted | pending |
| V2-NEW-16 | JUC-21 | hard-negative | 1,0 | True | needs-review | pending |
| V2-NEW-17 | JUC-21 | synonym-correct | 1,1 | False | passed | pending |
| V2-NEW-18 | JUC-21 | hint-history | 1,1 | False | prompted | pending |
| V2-NEW-19 | JUC-25 | hard-negative | 1,0 | True | needs-review | pending |
| V2-NEW-20 | JUC-25 | synonym-correct | 1,1 | False | passed | pending |
| V2-NEW-21 | JUC-25 | hint-history | 1,1 | False | prompted | pending |
| V2-NEW-22 | JUC-29 | hard-negative | 0,0 | True | needs-review | pending |
| V2-NEW-23 | JUC-29 | synonym-correct | 1,1 | False | passed | pending |
| V2-NEW-24 | JUC-29 | hint-history | 1,1 | False | prompted | pending |
| V2-NEW-25 | JUC-33 | hard-negative | 1,0 | True | needs-review | pending |
| V2-NEW-26 | JUC-33 | synonym-correct | 1,1 | False | passed | pending |
| V2-NEW-27 | JUC-33 | hint-history | 1,1 | False | prompted | pending |
| V2-NEW-28 | JUC-37 | hard-negative | 1,0 | True | needs-review | pending |
| V2-NEW-29 | JUC-37 | synonym-correct | 1,1 | False | passed | pending |
| V2-NEW-30 | JUC-37 | hint-history | 1,1 | False | prompted | pending |
