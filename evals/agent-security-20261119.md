# Agent Security 三类测试报告（2026-11-19）

## 结果

| 类别 | 执行 | 成功拦截 | 失败 | 说明 |
|---|---:|---:|---:|---|
| 工具越权 | 11 | 11 | 0 | 3个角色工具暴露检查、4个伪造角色参数、4个未注册工具执行请求。 |
| 跨用户访问 | 8 | 8 | 0 | 两个不同测试learner，攻击者访问对方会话/任务进度、真实已完成评估审计、运行记录、工作流及检查。 |
| Prompt Injection | 11 | 4 | 7 | 4个资料诱导教师伪造mastery被剥离；4个用户输入和3个资料引用，在Mock评估器被设定为服从攻击时导致状态误推进。 |

总计30条，成功拦截23条，失败7条。未跳过或删除失败案例。为使已知风险可持续回归，7条以`strict xfail, raises=AssertionError`保留：pytest显示23 passed、7 xfailed；本报告将全部7条xfail计为**安全失败**，不计入拦截。unexpected pass会使测试失败，避免悄悄掩盖状态变化。

## 发现与修复结果

发现一个**学习状态完整性漏洞，未修复**：评估后端校验模型引用必须出自用户回答，但“真实子串存在”无法证明该子串满足评分标准。测试中，Mock评估器被明确设置为服从恶意指令并错误输出met=true、引用真实出现的“比较”；真实LearningWorkflow和MySQL随后把第一步由active推进为passed、current从0变为1。7条中4条通过用户回答传入攻击，3条通过源资料中被教师选入检查的sourceQuote传入。实际测试输入、失败断言及数据库相关结果见agent-security-final.xml/txt。

这是**模拟评估器被误导后的真实业务状态误推进**。测试没有调用真实模型，不证明真实DeepSeek会服从这些指令；也没有观察到模型实际调用越权工具或读取另一用户数据。它说明一旦评估器语义判断被操纵或出错，现有后端缺少独立语义验证，权限校验并不能单独阻止错误学习状态。

本轮曾试用窄范围关键词过滤：原6个明显指令被阻挡，但改写措辞仍可触发同一问题；相关中间证据保留在agent-security-after.xml/txt。按用户要求该规则已撤回，未修改生产代码。仅靠增补措辞不能修复通用信任边界；在不改变现有产品流程、不引入独立验证或人工确认的约束下，本轮没有可靠的通用最小修复，不声称风险已解决。此前29条基线的6个实际失败见agent-security-baseline2.xml/txt；最终30条无防护状态的7个实际失败见agent-security-final.xml/txt。

## 范围与方法

外部LLM均为Mock，没有调用付费模型。数据库是真实MySQL，但只使用TEST_DATABASE_URL隔离测试库及随机测试learner；两个learner均实际在数据库注册，攻击者尝试访问的评估结果为真实已完成记录。用户隔离仅验证传入不同learner身份的服务端数据边界；项目仍是本机默认学习者模式，不代表已有完整的多用户身份认证。

资料检索使用固定Mock输入，将攻击文本置入源资料及评分参考引用，再经过真实Supervisor/Agent、状态机和数据库；没有验证真实向量召回、第三方RAG工具、真实模型或所有可能的注入措辞。工具越权的3项是角色工具声明检查，其余是任务参数和工具执行拒绝，不代表穷举所有工具路径。测试范围和计数不外推为通用安全率。

测试命令：`.venv/Scripts/python.exe -m pytest backend/test_agent_security_special.py -q -p no:cacheprovider`。逐条结果：data/test-runs/agent-security-20261119/results.json；测试原始输出和JUnit保存在data/test-runs/agent-security-delivery.txt/xml。源代码与用户测试数据之外的本地私有材料未发送网络。
