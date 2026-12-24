# Time Agent：MVP 技术方案

## 1. 总体设计

采用前后端分离的单体应用：React 展示学习过程，FastAPI 提供业务接口，MySQL 保存学习档案，SQLAlchemy 负责访问，Alembic 管理结构。LangGraph 已接入单请求教学编排；持久化执行检查点仍为规划，实际实现边界以第 11 节为准。

第一版服务单用户 Java 知识学习，以接入大模型的连续问答式教学为基础，支持带着学和自由提问。核心技术重点是教学决策、工具调用、学习记忆、个性化校准和效果评测，与 [产品方案](PRODUCT_PLAN.md) 保持一致。

```mermaid
flowchart TD
    UI[React 学习界面] --> API[FastAPI 接口]
    API --> Agent[LangGraph 学习 Agent]
    API --> Service[计时与任务服务]
    Agent --> Model[大模型 API]
    Agent --> Tools[资料检索 / 历史查询 / 估时校准工具]
    Tools --> DB[(MySQL 业务数据)]
    Service --> DB
    Agent --> Checkpoint[(持久化执行检查点)]
```

## 2. 技术选型

| 层次 | 选择 | 用途 |
|---|---|---|
| 前端 | React + TypeScript + Vite | 实现资料与估时、学习、学习记录三个页面 |
| 后端 | Python + FastAPI | 文件上传、任务管理、计时、Agent 调用和结果查询 |
| 数据校验 | Pydantic | 校验接口、工具参数以及模型生成的知识点、评分和计划 |
| Agent 编排 | LangGraph | 管理状态、条件分支、等待用户回答和恢复执行 |
| 模型接入 | LangChain 模型适配层 | 接入一个支持工具调用和结构化输出的模型，隔离供应商差异 |
| 数据存储 | MySQL + SQLAlchemy + Alembic | 保存业务数据；原始文件存本地目录，数据库保存路径和元信息 |
| 执行状态 | LangGraph SQLite checkpointer | 保存当前执行的检查点，与长期学习档案分开管理 |
| 文档处理 | pypdf + 文本读取 | 提取文字 PDF、Markdown 和 TXT 内容 |
| 测试 | pytest + HTTPX；Vitest | 后端逻辑和接口测试；前端关键交互测试 |

先接入一个可用模型，通过环境变量配置模型名称、接口地址和密钥；用小样例验证中文复述评分、工具调用及结构化输出后确定具体型号。密钥仅存服务端，不进入前端或 Git。

初始化时选择相互兼容的稳定依赖并提交锁文件。当前按求职展示项目采用 MySQL；单体应用内以事务、索引和版本控制支撑可靠持久化，不提前引入微服务。

## 3. Agent 执行流程

资料解析 → 知识点提取 → 查询学习档案 → 可选前测 → 初始估时与任务生成 → 讲解／答疑 → 接收用户追问或回答 → 更新理解证据 → 继续讲解、举例、纠错或阶段性复述检查 → 更新档案与剩余计划。

资料解析、计时、数据库操作和数值计算由程序执行。模型负责理解材料、讲解、答疑、生成问题及判断回答，在允许的动作中选择换种解释、举例、追问、补学或继续。用户可以要求直接解释或跳过，不强制每轮测评。

会话状态保存当前资料、任务、知识点、教学模式、近期对话、已用提示和待检查要点。模型分别返回面向用户的教学回复和内部结构化观察；观察包含证据消息 ID、知识点、提示程度、判断依据及证据充分程度，经业务校验后更新档案。“听懂了”、消息数量及回复间隔不能直接作为掌握或理解能力的结论。

第一版提供四个主要工具：

- `get_source_chunks`：获取当前任务关联的原文片段，供讲解、答疑、提问和评分引用；资料外补充内容明确标识。
- `get_learning_history`：按知识点、任务类型和时间筛选相关学习记录。
- `calibrate_estimate`：用合格历史样本修正初始估时，返回依据和样本数量。
- `propose_plan_update`：生成计划调整建议，由业务层校验后保存新版本。

用户回答通过接口恢复对应执行，不保持一个持续数小时的 HTTP 请求。等待回答时保存检查点；业务数据通过独立服务落库。恢复或重试时按操作 ID 去重，避免重复写入评分、耗时和计划。

限制每轮工具调用次数和重试次数。结构化输出校验失败、工具失败或模型超时时，记录原因并允许用户重试。前端通过任务状态查询展示进度。

## 4. 文档与记忆设计

资料按标题、段落和长度分块，保存文件、页码或段落位置。模型生成知识点时必须关联有效原文片段 ID，程序检查引用确实存在。

初版通过当前任务关联片段、知识点 ID、主题标签及名称别名查询资料与历史。跨文档知识点匹配不确定时保留为新知识点，不自动继承掌握状态。资料增多且检索效果不足后，再引入向量检索。

长期学习档案保存明确的掌握证据和耗时记录，按需选取相关信息放入上下文。Agent 检查点只负责恢复当前执行，不替代长期档案；不把全部聊天记录反复传给模型。

教学对话单独持久化，记录所属任务、消息和提示行为；档案保存当前主题理解表现、误区、教学偏好及其证据。上下文按需载入近期对话、摘要和相关证据，摘要保留原始消息引用。只对当前主题作有证据的判断，不生成全局理解能力标签。

## 5. 个性化估时

第一步，由模型根据内容、学习目标、用户自报基础及可选前测，生成任务级初始时间区间。保留不使用个人历史的基线预测，用于后续对比。

第二步，查询相近主题、任务类型和起始掌握程度的历史。仅使用已达到目标、计时有效、评分无争议且在本次预测之前完成的记录。

初版采用可解释的规则校准：

- 计算历史任务的“实际有效耗时 ÷ 未个性化的基线预测中点”，汇总为稳健的速度修正系数。
- 样本少或相关性低时，让系数更接近 1；只有可靠证据增加后才提高修正幅度。
- 已掌握内容先调整任务范围，速度系数用于剩余可比任务，避免重复扣减同一份掌握收益。
- 输出修正后的时间区间、使用的记录、样本数量和调整原因；没有合格历史时使用初始估计。

具体权重和上下限通过真实记录调整并保存算法版本。初版时间区间属于经验估计，不宣称为统计置信区间，不承诺每次使用都会更准。

本次对话证据用于调整教学方式和剩余任务；完成知识点或发现前置缺口时更新剩余时间，保存预测时刻、已用有效时间及计划版本。剩余时间预测与该时刻之后的实际剩余有效耗时比较；范围外扩展内容单独记录，用户选择纳入计划后再变更目标。

## 6. 数据与计时

| 数据 | 主要内容 |
|---|---|
| 资料、片段与知识点 | 文件信息、原文、位置、知识点及对应关系 |
| 学习任务与计时事件 | 任务范围、状态、开始/暂停/继续/完成事件、耗时修正记录 |
| 教学对话与过程观察 | 消息、所属知识点、教学动作、提示程度、理解表现、误区和证据引用 |
| 测评与掌握证据 | 问题、预先确定的参考要点、回答、评分、原文引用、争议状态 |
| 预测与计划版本 | 基线区间、个性化区间、采用的历史记录 ID、生成时间和版本 |
| Agent 执行记录 | 执行 ID、步骤、工具调用、耗时、错误、模型和提示词版本 |

计时由服务端事件计算，前端计时器只负责显示；暂停和系统等待不计入有效学习时间。页面刷新不重置已保存进度，断线或重启后的不确定时段交由用户确认或修正，保留修正痕迹。

评分沿用产品方案：没有进一步提示时，被测关键要点覆盖至少 80%，且无关键概念错误。程序依据模型返回的逐项判断计算结果，只更新被检测知识点；提示后答对标记为“提示下理解”，后续独立复述通过再标记“已验证掌握”。跳过不等于掌握，有争议的评分暂不进入校准样本。有效学习时间包含阅读模型讲解、思考和输入，排除模型生成等系统等待时间。

## 7. 测试与效果评测

- **逻辑测试**：无历史回退、少量样本校准、争议及未完成样本排除、计时暂停恢复、重复请求去重。
- **接口测试**：文件解析、任务状态、评分入库、预测版本保存，以及超时和重试。
- **Agent 流程测试**：用固定模型响应验证带着学、自由提问、换种解释、前测、追问、补学和完成分支，检查对话恢复与非法输出处理；验证“听懂了”、提示后答对和跳过均不直接更新为已掌握。
- **前端测试**：上传反馈、计时操作、回答提交及失败重试等关键交互。
- **真实效果评测**：用真实学习记录对比基线与个性化预测，报告中点绝对误差、区间覆盖率、区间宽度及样本数；抽样人工检查教学解释、答疑相关性、原文依据和复述评分，分别评估初始总时间与过程剩余时间。

自动化测试默认使用模拟模型，不依赖付费 API。真实模型验证单独执行并记录结果；模拟测试通过不能代替实际效果验证。每次改动更新测试信息、通过相关检查并创建 Git commit。

## 8. 实施顺序与范围

1. 搭建前后端、数据库和模型适配层，完成上传、初始估时及连续教学对话。
2. 接入计时、过程理解判断、问答评分、对话和检查点恢复，以及长期学习档案。
3. 接入教学适应、个性化校准、预测对比及执行记录，完成全流程测试和真实教学验证。

第一版采用单个 Agent，不引入微服务、Redis、独立任务队列、向量数据库、多智能体或模型训练。本文描述目标技术架构；模拟界面不能替代真实模型教学与后端验收，实际完成情况以代码和测试结果为准。

## 9. 官方参考

- [FastAPI：数据校验与接口能力](https://fastapi.tiangolo.com/features/)
- [LangGraph：状态与流程编排](https://docs.langchain.com/oss/python/langgraph/overview)
- [LangGraph：持久化、检查点与长期记忆](https://docs.langchain.com/oss/python/langgraph/persistence)
- [LangChain：结构化输出](https://docs.langchain.com/oss/python/langchain/structured-output)
- [pypdf：PDF 文本提取](https://pypdf.readthedocs.io/en/stable/user/extract-text.html)

### 档案可移植性（2026-11-14 已实现）

浏览器持久化之外，增加版本化 JSON 备份封装（format=time-agent-backup、version=1、exportedAt、notebook）。导出先同步全部对话计时，再在副本上暂停；导入校验格式、大小及会话关键结构，先暂停计时再执行现有恢复迁移。按会话 ID 合并，新会话加入归档，本机同 ID 优先，不用旧备份覆盖纠正。成功写入 localStorage 后才更新界面；失败保留原状态。导入的画像与耗时随原会话恢复，切换对话沿用共享历史合并逻辑。本次不引入 Agent 拆分或后端权威状态。

## 11. MySQL 持久化实现与边界（2026-11-14）

本节覆盖前文目标架构中的存储选择：实际实现为 FastAPI + SQLAlchemy Core 2.0 + PyMySQL + MySQL，Alembic 管理结构；不引入 Redis、微服务或复杂队列。LangGraph/checkpointer、多 Agent 与完整测评参考要点仍未实现。

### 表结构与关系

| 表 | 主要列与关系 |
| --- | --- |
| learners | 固定开发学习者、revision、current_session_id；current_session_id 为逻辑指针，读取时仅从该学习者所属对话中解析 |
| conversations | learner_id FK、title、created_ms、updated_ms、archive_order、current_topic、seconds、timer_started；归档不删除 |
| materials / source_chunks | 每会话一份资料，LONGTEXT 原文；片段关联 material、topic，保存当前按标题拆分的原文，不虚构页码 |
| tasks | 每会话一项任务，learner/conversation FK、kind、goal、total_units、max_number、基础和初始个性化区间、timing_basis；规格扩展 JSON |
| topics | task FK、稳定 local_id、ordinal、status、seconds、base_minutes、hints、skipped；被替换的旧目标保留为非活动行，原引用不丢失 |
| messages | conversation/task/topic FK、local_id、ordinal、role、text、at_ms；旧目标消息可保留原 topicId，无法定位的引用不伪造 |
| github_sources | conversation FK、repo/path/url、LONGTEXT content、truncated；候选搜索列表属于局部扩展 JSON |
| evidence | learner/task/topic/message FK、kind、strength、text、disputed、at_ms；自述基础、偏好、误区和掌握均保留证据类型 |
| completions | learner/task/topic FK、signature、kind、passed、disputed、time_valid、calibration_eligible、timing_basis、seconds、两种初始区间、at_ms |
| predictions / prediction_basis | task FK、ordinal、时间、当时耗时、剩余区间、原因、algorithm_version；依据表关联预测前已完成的合格记录 |
| practice_progress | task FK、completed/correct/first_correct、分组计时锚点及测得秒数 |
| practice_questions / practice_attempts | task FK、当前/错题桶、题面、程序答案、提示订正标记；分组记录关联提交消息及次数、正确数、秒数 |
| timer_events / time_corrections | task FK、operation_id、检查点类型、观测时间与累计秒数；修正前后值及时间不可覆写 |
| operations | learner FK、幂等 ID 的哈希主键、请求哈希、提交 revision、迁移结果与时间；不存整份档案 |

共 18 张业务表。ID 使用原 UUID 或基于所属资源与稳定 local_id 的 SHA-256（64 字符、区分大小写）；跨对话相同知识点 ID 通过所属任务隔离。FK 均为 RESTRICT，不提供级联删除 API。对话消息序号、任务知识点序号、预测序号及稳定 local_id 具有唯一约束。证据/完成记录的旧来源缺失时保留原始来源 ID、可空 FK，并暂停可靠校准，不能伪造完整关系。

所有 `*_ms` 是 Unix 毫秒；耗时为秒，预测为分钟。时间戳用 BIGINT，耗时和区间用 DOUBLE；接口校验非负和区间顺序。资料、消息、片段用 LONGTEXT，JSON 只存局部可选扩展，例如展示来源、待检查上下文、计算解释和 GitHub 候选。当前只有待检查状态和用户消息，没有预先确定的逐项参考要点，不能宣称已落地完整测评模型。

### 索引与访问路径

- conversations `(learner_id, updated_ms, id)`：学习者最近对话列表，带 ID 稳定排序。
- messages UNIQUE `(conversation_id, ordinal)`：按会话消息游标分页；UNIQUE `(conversation_id, local_id)` 防重复。
- evidence `(task_id, at_ms, id)`：任务证据回看；topic_id FK 索引支持知识点定位。
- predictions UNIQUE `(task_id, ordinal)`、UNIQUE `(task_id, local_id)`：阶段预测顺序及去重。
- completions `(learner_id, kind, calibration_eligible, at_ms, id)`：先限定学习者、任务类型和合格状态，再筛选预测前记录；signature 和 timing_basis 做可比性过滤。
- operations PK 是服务端学习者和客户端 operationId 的组合哈希，数据库唯一约束保障幂等。

### 事务、恢复与迁移

每请求从 Engine 取得 Connection；`engine.begin()` 统一提交或异常回滚，连接归还池。使用 pool_pre_ping 与 pool_recycle 处理失效连接。锁定默认学习者行执行 FOR UPDATE，校验 revision，再一次提交相关消息、证据、进度、预测及完成记录；最后更新 revision 和操作结果。模型 HTTP 请求与数据库事务完全分离，模型失败时不提交成功结果。相同 operationId 与相同请求返回原结果；同 ID 改内容或过时 revision 返回 409。

读取从关系表重建兼容 Notebook 视图，保证一次读取的一致快照。兼容提交 API 接收前端候选视图，不以 JSON blob 存储；首阶段未将 TypeScript 的出题、判分、估时规则全面迁移到 Python。下一阶段应以服务端“发题、交卷、记录提示、提交复述、修正时间”等命令替代候选视图，并将模型结果按任务版本应用；当前不是防客户端篡改的考试系统。

前端只保留必要的待确认提交日志、旧迁移来源及 UI 状态。15 秒计时批次与业务事件入库；读取时暂停，避免把关闭/断线时间直接累加。遗留导入使用同一事务和稳定 ID、保留原始预测/争议/修正；迁移成功前后均不自动清除旧 localStorage。导入过的缺字段历史不能因后续保存就升级为合格样本。

Alembic `0001_learning_archive` 由冻结 schema_v1 创建关系表和索引；应用启动不建表。测试只接受与开发库不同且名称以 `_test` 结尾的真实 MySQL，随机 test-* 学习者作用域限定清理范围，禁止 drop/truncate 数据库。启动与迁移命令见 README。

## 12. 持久化资料导入任务（2026-11-14）

本阶段把文件解析、原文片段和摘要处理从浏览器同步弹窗迁至独立 worker。原有 materials 与会话一对一关系保留，作为资料容器；新增上传资料版本关联其 material_id 与 origin_session_id，每次明确上传创建一个版本。后台任务与版本一对一，学习会话通过 material_uses 显式采用就绪版本。后台完成不改变当前对话、计时或估时。

结构由 Alembic 0002 管理，schema_v1 保持冻结；schema_v2 复制原 metadata 后定义四张新表，schema.py 提供当前 metadata。新增表包括：

- material_versions：learner/material/origin_session FK、原文件展示名、生成的 file_key、SHA-256、字节数、扩展名、解析文本、标题摘要、各阶段完成时间。文件内容保存在专用目录，不写普通文本列；提取后的文字使用 LONGTEXT。
- material_version_chunks：version FK、ordinal、page、section、start_char/end_char、content；UNIQUE(version_id, ordinal)。字符范围使用 Python/Unicode 码点偏移，end 为不含末尾位置，不能直接当作 JavaScript UTF-16 偏移；PDF 页码从 1 开始，DOCX 无可靠页码时只记章节。
- import_jobs：learner/version FK、submission_id、请求哈希、status/stage/state_version、总尝试和当前阶段尝试数、手动重试次数、错误摘要、租约 token/deadline、退避时间与创建更新时间。UNIQUE(learner_id, submission_id) 区分网络重试；UNIQUE(version_id) 保证一个版本一个任务。索引(status, available_ms, created_ms) 支持领取，(learner_id, created_ms, id) 支持状态列表。
- material_uses：version/conversation FK，UNIQUE(conversation_id)，保存资料版本到学习对话的归属。服务端校验版本归属、就绪状态和原文一致性。

领取采用短事务 + FOR UPDATE SKIP LOCKED；每个 worker 进程默认两个槽位，最多四个。租约使用数据库时钟，30 秒到期，5 秒心跳；每次领取新 token。完成/失败/心跳更新均检查 token、状态、阶段和有效租约，因此网络迟到、进程重启或租约接管不能让旧执行覆写新状态。解析和摘要阶段分别提交，成功阶段结果不可重复插入；摘要失败只重试摘要。每阶段最多三次自动尝试，手动重试携带失败 stateVersion，以免旧重试再次调度。

解析在可杀死的子进程中执行，有限文件/解压/页数/文字上限及解析超时防止单任务占用槽位。模型请求复用现有 DeepSeek 配置和结构校验，模型调用期间不持有 DB 事务；默认测试模拟摘要。重启恢复依赖持久化租约，不使用 FastAPI 进程内 BackgroundTasks 充当可靠任务队列。

前端先等待原会话档案写入确认，再上传，防止文件任务引用尚不存在的会话。ArchiveSync 补齐真正等待既有在途写入的 flush 屏障。提交成功即可离开弹窗，任务列表独立轮询；按每个任务 stateVersion 合并响应，不让较早轮询覆盖新状态。用户显式采用就绪资料才建立确定的学习会话 ID；重复采用恢复会话，异步读取期间用户切换则不替换新对话。上传错误与聊天错误分别保存。

API、启动及限制见 README 的“后台资料导入”。不新增向量库、OCR、多 Agent；学习计时和估时算法口径保持本次改动前的规则。文件目录和数据库需要共同备份；文件落盘与数据库事务无法跨系统原子提交，回滚可能产生孤立文件，本版不自动删除。

## 13. LangGraph 教学编排与上下文边界（2026-11-14）

实际 /api/chat 已由 LangGraph StateGraph 编排，上下文筛选节点、条件分支（普通教学或 GitHub 学习）、执行节点、结果校验节点构成单请求图。流程 API 参考官方 https://reference.langchain.com/python/langgraph/graph/state/StateGraph 。节点异常直接传播到原有接口错误处理，不把失败转换为成功，不在图中自动写入掌握状态；口算模型越权出题/自称作废或评分会被结果节点拦截。

近期对话与结构化长期证据分开选取：近期最多 12 条、总计 24000 字符；当前主题或明确偏好证据最多 8 条，每条说明 300 字符，排除有争议记录。任务上下文仅保留目标、类型、范围、题数和初始区间等必要字段，不携带全部历史依据对象。长原文采用最多五段、每段 1800 字符的简单字面相关片段，保留原文位置并标明未覆盖全文。选择过程不另调用模型，不生成无依据的记忆摘要。字符限额不等于精确 token 计数。

图运行状态只在当前请求存在；业务档案仍使用 MySQL，没有启用重复保存整段对话的 MemorySaver/checkpointer，不声称断点恢复或自动长对话摘要已实现。当前 GitHub 工具循环仍封装在既有执行函数中，教学评估分离、图内细粒度工具节点及服务端权威记忆检索属于后续工作。默认导出改为不含聊天原文的学习概览，完整备份单独明确标识，原始数据不自动删除。

## 14. 原始耗时优先与异常样本（2026-11-14）

耗时数据保留原始值，本次学习的秒数、分组秒数、用户修正和预测版本分别保存，不把异常降权误写为修改实际时间。新增 estimate-quality 模块将随机题目特征统计、特征相似度、稳健加权分位数分离。跨次按已有任务签名筛选，同学习者匹配；新增记录保存 learnerId、difficulty、algorithmVersion。旧记录缺特征仅按有限信息参考，不补造难度。

随机生成保持不变，统计 count/easy/advanced/carry/division；本次已有题目后才有实测分布。可比历史按分布距离与计时质量参考，当前速度随新计时组累积调整。异常保留，至少四个样本时按中位数及绝对偏差识别明显离群，权重降为原值的 0.15，再结合质量及轻量近期权重计算分位数；单次慢不决定上界，连续慢样本会改变中心。跨次预测保存算法版本和权重说明。本阶段没有跨领域通用难度模型或真实准确率验收。

新增 POST /api/archive/recover，复用原有事务导入服务。与当前数据库不同的本机记录采用基于内容的稳定恢复 ID，拥有自己的证据/完成 ID 与资源关联；原始记录和耗时不覆盖，副本旧样本暂停校准。相同内容重复恢复不复制第二份。恢复后前端采用返回的服务端 revision 并恢复操作，完整备份不再是操作前提。恢复与正常提交仍使用版本校验，并不静默合并两条并发作答分支。

## 15. 主子Agent执行架构（2026-11-15）

teaching_graph以prepare_context → main_agent → call_agent → validate_result组织单请求图；LearningAgents负责上下文分离、统一委派执行、结果处理与任务持久化。主Agent普通场景为程序路由，含糊的学习选择只注册call_agent，通过类型化task.agent_type选择planner/teacher/assessor；仅存在合法服务端检查时允许进入assessor，不允许子角色再委派。角色定义、提示词和工具权限集中在agent_definitions，输入协议和校验位于agent_tool，详见AGENT_ARCHITECTURE.md。

AgentStore是执行记录和检查标准的唯一写入入口。冻结schema_v4及0004_learning_agents新增agent_runs、agent_checks；沿用MySQL事务、learner/conversation外键及限定归属。请求摘要与稳定ID去重，90秒租约隔离旧结果；外层请求总截止55秒。取消/失败状态持久化，完成请求重放已保存结果；失败评估保持原始答案与评分标准以便重试，不持有事务等待模型。

标准化的Curriculum、CheckDraft、PublicCheck、Evaluation、Assessment由Pydantic校验。checkDraft不序列化给前端，PublicCheck仅公开ID、题目、知识点和提示状态；评估不携带教师对学生的肯定语或全部历史。覆盖率由程序从逐项结果计算，仅接受逐字存在于答案的正向引用。检查绑定目标、资料/仓库和知识点指纹；新检查使旧检查失效。源资料题目需逐字引用实际原文，无来源标记model-generated。客户端学习状态仅接受匹配当前检查ID及角色的结果，单次通过只增加被测证据，保留任务未完成及估时校准限制。

trace_sink按请求/角色隔离，记录模型操作和只读工具元信息，不记录授权头；每角色至多100事件。GET /api/agents/runs提供所属会话最近50条元信息，结果和原始答案保存在关系表对应记录。Graph无checkpointer；这是业务执行日志及幂等重试，不是任意节点自动续跑。

JSON备份不包含agent_checks与agent_runs，导入或恢复为新会话的副本清除服务端pendingCheck引用，保留消息与课程。兼容未发送sessionId的旧API调用不写角色运行记录，也无法创建持久化检查；现行界面始终发送sessionId/requestId。固定默认开发学习者及全档案候选业务边界仍适用。

参考：https://code.claude.com/docs/en/sub-agents ，https://github.com/langchain-ai/docs/blob/main/src/oss/langgraph/graph-api.mdx 。

## 16. 角色隔离与有界并发（2026-11-15）

Settings.for_role/DeepSeek.for_role按main/planner/teacher/assessor实例化模型配置，复用HTTPX连接与结构化输出适配器。环境读取默认main/assessor=deepseek-v4-pro，planner/teacher继承DEEPSEEK_MODEL；显式Settings未指定角色则保持model兼容。角色日志prompt_version为unified-agent-tool-v3，失败重试更新实际配置模型，成功幂等结果不重复调用。

agent_context.py为每角色构建模型输入白名单。编排和持久化继续使用原body，教师模型只获得筛选后的副本，保持检查归属和指纹不受裁剪影响；planner和assessor不发送工具声明。teacher对话8条/12000字符、单条6000，原文/长期证据沿用公共限额；没有精确token估算或独立子进程隔离。ContextVar隔离运行轨迹，子任务不共享可随意修改的完整聊天状态。

agent_execution.parallel_reads使用Semaphore(2)与gather并发只读操作，结果保持输入顺序；异常/取消时显式取消并等待同批所有子任务。原生多函数批次先整体核对预算/ID再启动，并行结果收集后顺序应用GitHub状态；目录补读同理。无模型/工具写操作并行，无在用户作答之前执行评估。

studyTiming.basis=foreground-nonwaiting-v1独立累加effectiveSeconds、waitingSeconds、hiddenSeconds、unclassifiedSeconds，waiting优先于hidden避免重复计数。syncTimer保留原seconds与topic.seconds逻辑，setStudyMode在请求开始/结束及visibilitychange边界结算分类计时；旧时长首次迁入只归未分类。新增计数器不进入businessFingerprint，沿用15秒检查点，不因秒级刷新增加写入。数据库extra保存分账无需迁移，恢复清除等待/后台模式；不确定状态和人工修正不改写已记录分账。旧估时仍使用原timing_basis，未将新计数混入历史速度公式。

## 多轮课程闭环与业务检查点（2026-11-15）

本节更新前文单请求图的实现边界：当前路径为prepare_context → main_agent → call_agent → learning_transition；transition按课程状态选择再次call_agent或validate_result。用户作答才运行独立评估，课程检查要求当前全部criteria独立通过，随后自动衔接下一知识点或补学。前置缺失按已声明prerequisites和答案逐字引用校验，规划有限补学子课程并保存返回点。

冻结schema_v5和0005_learning_flow只新增learning_flows表，保存版本化业务状态与会话租约；没有改写旧迁移。ArchiveStore读取及MCP进度使用服务端检查点，写档案忽略客户端learningFlow字段，复制恢复和便携导入解除服务端流程绑定。每轮最多三个角色、总时限150秒，已完成交接点持久化；失败和取消不会自行重评分。Graph没有启用原生checkpointer，恢复的是业务阶段而非任意Python执行现场。

最近用户原话完整保留至12000字符，旧消息与角色预算不变；评分还直接使用请求原始答案。完整资料参与指纹计算，选段只影响模型可见内容。计时分类、原始总秒数与历史公式不变；不因课程完成自动制造通用速度样本。初始预测保留，全部计划标准通过后当前剩余归零。

## Redis窗口、LLM Summary与预测闭环（2026-11-15）

新增forecaster与summary模型配置。forecaster复用统一执行生命周期，DurationService按服务端学习者查询合格历史，使用time-quality-v1加权分位数等既有规则；无样本时明确模型初估，不阻断后续教学。通用整任务候选记录会累计失败重试及前置补学实际投入，缺测/争议/修正/中途接入不升级为合格历史。

冻结schema_v6和0006_learning_memory新增三表：duration_forecasts审计预测及样本来源、learning_records结构化学习表现和计时、context_summaries保存连续覆盖范围及原文摘要哈希。旧表和原始数据不替换。Redis按数据库/学习者/会话命名空间保存近期窗口，失效后回查MySQL。ContextMemory摘要失败保留原文，原题、答案、评分标准与流程状态不压缩成唯一事实来源；仍使用业务检查点，不新增LangGraph原生checkpointer。

预算按对话字符管理而非token；当前答案完整保留，摘要单批受限，未覆盖部分明确标记。各角色只获取职责所需字段。身份继续来自服务器AgentStore，未引入Web登录。详见MEMORY_ARCHITECTURE.md。
