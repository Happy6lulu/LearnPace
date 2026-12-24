"""Build an evidence-based Chinese campaign report; no invented denominators."""
import json, math, os
from pathlib import Path
from collections import Counter
out=Path(os.environ.get('RELIABILITY_OUTPUT','data/test-runs/reliability-20261118-final'))
raw=json.loads((out/'results.json').read_text(encoding='utf-8'))
evidence=[json.loads(x) for x in (out/'evidence.jsonl').read_text(encoding='utf-8').splitlines()]
traces=json.loads((out/'trace-samples.json').read_text(encoding='utf-8'))
trace_results=json.loads((out/'trace-results.json').read_text(encoding='utf-8'))
cases=[x for x in raw['tests'] if 'test_campaign[' in x['nodeid']]
by_id={x['nodeid']:x for x in cases}
def scenario(e):return e['nodeid'].split('test_campaign[')[1][0]
def pct(n,d):return f'{n}/{d} = {n/d*100:.2f}%' if d else 'N/A（分母为零）'
def quant(v,p):return sorted(v)[math.ceil(len(v)*p)-1] if v else None
metrics={}
for s in 'ABCDE':
    rows=[x for x in cases if f'test_campaign[{s}-' in x['nodeid']]
    metrics[s]=dict(Counter(x['outcome'] for x in rows))
recover=[e for e in evidence if scenario(e) in 'ABCD' and 'recovery_ms' in e]
success=sum(by_id[e['nodeid']]['outcome']=='passed' for e in recover)
attempts=sum(e['stale_attempts'] for e in evidence);blocked=sum(e['blocked'] for e in evidence)
spans=[s for t in traces for s in t['spans']]
links=[(s,{x['spanId'] for x in t['spans']}) for t in traces for s in t['spans'] if s['parentSpanId']]
linked=sum(s['parentSpanId'] in ids for s,ids in links)
complete=sum(all(s['endedAt'] is not None and s['durationMs'] is not None and s['status']!='running' for s in t['spans']) and not t['droppedSpans'] for t in traces)
models=[s for s in spans if s['name']=='model.http'];known=sum(s['attributes']['usage']['status']=='known' for s in models)
error_cases=[t for t in traces if any(k in t['test'] for k in ('provider_failure','stream_error','network_timeout','partial_stream'))]
located=sum(any(s['name']=='model.http' and s['status']=='failed' and s['error'] for s in t['spans']) for t in error_cases)
summary={'scenarios':metrics,'recovery':{'numerator':success,'denominator':len(recover)},'stale_writes':{'numerator':blocked,'denominator':attempts},'trace_complete':{'numerator':complete,'denominator':len(traces)},'span_links':{'numerator':linked,'denominator':len(links)},'known_mock_provider_usage':{'numerator':known,'denominator':len(models)},'error_localization':{'numerator':located,'denominator':len(error_cases)}}
latencies={s:{'n':len(v:=[e['recovery_ms'] for e in recover if scenario(e)==s]),'p50_ms':quant(v,.5),'p95_ms':quant(v,.95)} for s in 'ABCD'}
summary['latency']=latencies
(out/'raw-main-results.json').write_text(json.dumps(raw,ensure_ascii=False,indent=2),encoding='utf-8')
(out/'results.json').write_text(json.dumps({'environment':raw['environment'],'summary':summary,'tests':cases+trace_results,'iterations':evidence,'prior_trace_outcomes':raw['tests'][100:]},ensure_ascii=False,indent=2),encoding='utf-8')
report=f'''# 执行可靠性与链路可观测性专项测试

测试日期：2026-11-18（Asia/Shanghai）。基础业务代码 Git commit：{raw['environment']['commit']}；新增测试及报告由本次交付 commit 固化，未修改业务实现。环境：Windows 单机，Python {raw['environment']['python'].split()[0]}，MySQL {raw['environment']['mysql_version']}，SQLAlchemy/PyMySQL，Alembic head。时间原始 UTC：{raw['environment']['started_utc']} 至 {raw['environment']['finished_utc']}。

## 审查结论（运行前已完成）

- `backend/workflow_store.py:15 acquire` 在事务中锁 learner 和 flow；`save:35` 用 learner/session/token/未过期条件 UPDATE JSON state 并增加 revision；保存 curriculum、步骤、答案等待状态、已完成评估及最后请求。它是自建业务检查点，非 LangGraph checkpointer。`backend/teaching_graph.py build_teaching_graph` 仅 compile 请求内图。
- `backend/learning_agents.py:46 run` 每次请求领取 flow，读取 MySQL 重建 LearningWorkflow；finally 释放租约。恢复为请求触发或人工重发，没有后台扫描/自动恢复。没有证明真实进程崩溃恢复。
- `backend/agent_store.py start/claim_check` 使用行锁事务领取；agent_runs 和 flow 固定 180 秒，check 90 秒；无续租。过期才能接管。finish/finish_check、WorkflowStore.save 均用 token+状态/到期条件原子 UPDATE，rowcount=0 报 409。learners 行锁会串行化同 learner 请求，吞吐未测。
- `claim_check` 按 answer_hash 拒绝变更答案，completed 返回已存结果；`start` 对 request_hash 做同标识内容校验并复用 succeeded。`learning_records` 有 check_id 唯一约束及确定性主键，save_record 先查再插；跨评估、学习记录、flow 的保存不是一个事务，依赖重试收敛。
- `LearningWorkflow.after` 先落学习记录再存 flow；select 的 submitted_answer 路径恢复已提交答案。A/B 实测用于验证这一组合路径。
- Trace：`backend/agent_trace.py` ContextVar、traced/span、asyncio.to_thread；`backend/trace_store.py` 独立持久化、按 learner/session 授权。middleware 导出超时 1 秒且失败不改变响应。模型 span 来自 `backend/app.py request_completion`，usage 读提供方 envelope，缺失记 unknown，不估算。

## 执行结果与指标

每组计划 20 次，实际业务测试 100 次。分组结果：{json.dumps(metrics,ensure_ascii=False)}。最终 Trace 回归 {sum(r['outcome']=='passed' for r in trace_results)}/14。未执行：真实 kill/断电、跨主机接管、真实 LLM、任意 ThreadPoolExecutor 上下文、子 Agent 直接互调专项。不得将它们计入通过。

- 故障/接管恢复：{pct(success,len(recover))}，A/B/C/D 各20；请求触发恢复；10秒断言上限。E为重复请求校验，不计故障恢复分母。
- 旧执行者写入拦截：{pct(blocked,attempts)}，D 每次分别尝试 flow/check/run 三种旧 Token UPDATE；检查409，随后 SELECT 验证 B Token 仍有效，再由 B 保存并确认最终 run.result 为 B。非仅依赖异常。
- 最终重复 learning_records：在通过的 A-D 每会话2条、E每会话1条，与预期检查数一致；额外业务记录为0。A/B 第一轮评估的模型重复评分为0（恢复前后 Evaluation 调用数均为1）；第二个学习步骤的评分属于新评估。全部模型重复调用与全部 SQL 写入尝试没有完整计数，不宣称为0。旧写入尝试明确为{attempts}次；E另有并发领取冲突，不是重复结果持久化。
- 恢复耗时，nearest-rank P50/P95（毫秒）：{json.dumps(latencies,ensure_ascii=False)}。A/B 从发起继续请求至返回第二步骤合法待答状态，随后另行完成全流程；C/D 从接管开始（D包含拒绝旧写入）至流程完成。不同计时区间分开统计，均不含租约等待及真实模型时间。

## 场景设计和证据

初始状态：每次随机隔离 learner，会话由 ArchiveStore 保存；initial 快照中 flow/check/run/record 均空。planned 快照为真实规划及教学后状态。每次前后快照、请求 trace、评估调用数见 results.json iterations；每个用例均运行真实 MySQL 事务和业务代码，fixture 最终按 learner 精确清理。

A：评估持久化后 teacher 抛 HTTPException；记录 fault_committed_state，继续请求复用评估，完成两个步骤。B：20次中10次在评估后的 WorkflowStore.save 之前抛异常，10次真实 save 提交后抛异常；答案/assessment 不丢失，重试不重复评分，最终 learning_records=2。这里是业务 checkpoint 边界异常，不是存储引擎断电/事务提交结果不确定测试。

C：A领取三种租约后，定向把测试行 lease_until_ms 更新为0，B领取；还原 check 为可恢复 open 后请求继续并完成。D在C基础上分别执行旧Token写入，SELECT确认B未被覆盖，再由B写入。强制到期验证数据库条件，不测真实等待90/180秒，也没有进程崩溃。

E：Barrier同时进入真实 claim_check，两个线程恰一成功一409；然后经正常业务完成评估，相同requestId重复提交返回完全相同结果且无额外模型调用；相同requestId不同内容、同check不同答案均409。这里覆盖并发领取及串行请求级复用，未声称并发HTTP端到端压测。

核心 SQL 可按快照复核：`SELECT state, lease_token, lease_until_ms FROM learning_flows WHERE conversation_id=:sid`；`SELECT status,answer,result,lease_token FROM agent_checks WHERE id=:check`；`SELECT result,status,lease_token FROM agent_runs WHERE id=:run`；`SELECT count(*) FROM learning_records WHERE conversation_id=:sid`。所有测试均从 fixture 的独立测试库 engine 取得连接；fixture 强制数据库名以 _test 结尾且不得与开发库相同，运行前 Alembic 升级。未连接开发库执行业务写入。

## Trace 量化及局限

以下仅统计额外执行的14个Trace回归用例中真实成功持久化后捕获的Trace，不包含预期导出失败用例、不包含100个低层业务测试的人工根Span：

- 有结束状态/耗时且无丢弃 Span 的 Trace 完整率：{pct(complete,len(traces))}。这是结构完整率；全学习链路类别覆盖另由 full_supervisor 用例断言 main.route/call_agent/retrieval.hybrid/model.http/save.forecast/save.checkpoint。
- 非根Span父引用正确率：{pct(linked,len(links))}。本指标不能证明所有业务语义上的父节点选择。
- 模型usage三字段已知完整率：{pct(known,len(models))}；其余保留unknown。全部来自模拟提供方数据，真实提供方采集完整率未测试。缺失及非法值处理由既有测试断言。
- 注入上游失败/流错误/超时/不完整流的节点定位：{pct(located,len(error_cases))}，期望 model.http failed 且有安全error信息。
- task/to_thread 和取消传播、并发请求隔离、重放链接旧trace、导出失败及迟到异常不影响业务均有回归断言。跨请求依赖sessionId/runId/reusedTraceIds关联，不是跨请求同一Trace ID。任意原生线程不保证ContextVar自动传播，未测直接子Agent互调。
- Trace仅存受控元数据，query为hash；密钥、用户答案、上游错误正文的哨兵检查通过。但 Span.update 不是强制字段白名单，调用方未来误传文本仍有泄漏风险。agent_checks.answer、agent_runs.input/result 是业务数据，会保留答案，应另做访问、保留及加密治理；本次输出仅含合成测试内容。

## 失败证据、修改与可宣称边界

详见 failures.md。未修业务实现；修复的是测试准备目录与旧LLM桩的前置条件、Trace选择方式。首轮114项setup错误不计通过；随后100例都在故障注入前因旧桩缺EvidenceDecision/无检索结果而失败，不能说恢复成功率0%。旧Trace 6/14失败，补齐前置条件后1/14失败（拿到资料检索而非历史检索Span），按scope明确定位后14/14通过。保留原始JSON及控制台。

潜在未验证风险：save_record未接收workflow token；长调用超过固定租约后其他副作用能否全部隔离，未证明。检查点业务记录多事务在更细竞争窗口的表现、真实进程崩溃、数据库连接断开、自动恢复、生产并发吞吐均不能宣称。本次没有为测试引入OpenTelemetry。

复现：`.venv/Scripts/python.exe -m scripts.run_reliability`，然后 `.venv/Scripts/python.exe -m scripts.capture_reliability_traces`，最后 `.venv/Scripts/python.exe -m scripts.summarize_reliability`。需已配置独立TEST_DATABASE_URL；再次运行应指定新的RELIABILITY_OUTPUT并同步汇总目录，避免混入旧证据。

## 简历建议

**执行可靠性与链路可观测：** 基于 MySQL 业务 Checkpoint、租约接管与执行 Token 校验支持请求触发的断点恢复和旧执行者隔离，通过请求级 Trace 与父子 Span 关联 Agent、检索及模型调用；在单机、模拟 LLM 的100次专项测试中，80次故障/接管任务恢复成功率{success/len(recover)*100 if recover else 0:.0f}%，60次过期写入拦截率{blocked/attempts*100 if attempts else 0:.0f}%。（仅在最终100例全部通过时采用；不能宣传自动恢复或真实模型性能。）
'''
(out/'report.md').write_text(report,encoding='utf-8')
(out/'failures.md').write_text('''# 失败案例与复现

1. 首轮默认pytest临时目录在沙箱外，114项setup PermissionError，未进入业务测试。证据 ../reliability-20261118/setup-failure-results.json。修复为工作区内--basetemp。
2. 第二轮100例初始教学后check=None，故障尚未注入；真实RAG无候选、FlowModel不支持新增EvidenceDecision，触发证据恢复分支并移除checkDraft。证据 ../reliability-20261118/results.json、evidence.jsonl。修改专项测试仅模拟外部embedding为固定向量，并补齐EvidenceDecision响应，检索、Chroma、MySQL均真实执行。没有放宽业务断言。
3. 原Trace测试6失败8通过，见 ../reliability-20261118/trace-results.json。原因旧fixture未区分资料充分性模型调用，流usage断言取到该调用。聚焦HTTP测试显式不携带资料；完整RAG用例继续携带资料并提供EvidenceDecision模型响应，明确期望额外调用和usage。
4. 中间Trace回归1失败13通过，trace-intermediate-results.json：取首个retrieval.hybrid得到session-source而非learning历史范围。修复为按queryConditions.scope=learning选择，保持adoptedRecordIds等严格断言。最终14/14。

这些为测试基础设施/桩契约问题，未发现并修复可由本轮证明的业务缺陷。没有将失败或未注入场景计入故障恢复成功分母。真实进程故障、直接Agent互调和生产负载未测。
''',encoding='utf-8')
print(json.dumps(summary,ensure_ascii=False,indent=2))
