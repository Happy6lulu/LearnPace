# 知识资料精排前后实测（2026-11-17）

| 指标 | 加精排前（RRF） | 加精排后（精排＋0.5阈值） |
| --- | ---: | ---: |
| Recall@5 | 93.75% | 91.25% |
| MRR@5 | 0.9500 | 0.9000 |
| 热检索核心 P95 | 41.21 ms | 3273.14 ms |

真实项目 Java 并发资料，1 份文档、10 个父块、40 条问题。问题由 Agent 根据该资料编写，用户在评测前明确逐条确认问题、原文证据及映射父块标注正确；不是实际用户提问日志，也不是独立第三方数据集。数据 hash：`d320618f6a9aa41822ce05a327cc7bead9d7a9dacfd80092289e51d07c1df020`。

两组复用同一冻结语料、父子切块、BM25/BGE/Chroma、RRF（0.55/0.45，k=60）、20个融合候选、Top-5父块和4096上下文预算（未配置回答 tokenizer，使用UTF-8保守上界）。前组关闭精排及其阈值，后组启用真实 ONNX Cross-Encoder 和现有0.5待校准阈值。因此这是当前精排整条处理链路的对比，不能将结果变化全部归因于模型排序。

Reranker 为 Xenova/bge-reranker-base，固定 revision `280bcc27a84e0b898c251e06fddb25171bd9b101`，ONNX int8、CPU、2/1线程、batch4、联合最大512 tokens；没有模拟模型。首次RRF查询2443.8ms，首次精排查询6084.4ms，均排除在热P95外。首次调用还包含初始化，与热路径不能直接比较。

三轮使用固定随机种子打乱问题和两组先后顺序，每组120次热请求；质量指标只对40个独立问题求宏平均，重复请求不扩充样本数。Recall@5 为命中标注父块数/标注父块总数，MRR@5 为前5个父块中首个相关结果排名的倒数；P95 为 nearest-rank。三轮排名一致，无精排超时或降级。

计时包含本机混合检索核心：BM25统计、真实BGE查询嵌入、Chroma缓存同步、父块SQLite读取、预算处理，以及后组的精排和过滤。排除源资料MySQL读取、HTTP/MCP传输、大模型回答、首次父块构建及首次模型/索引初始化。不是聊天接口P95或并发负载P95。

后组有2条问题被0.5阈值全部过滤；MRR有2条改善、5条下降，Recall有3条下降。保留全部问题，不调整标签、阈值或权重，也不为获得更好数字挑选问题。在该小样本及当前配置下，精排没有提升效果且延迟明显增加；不能把它写成精排优化成功。新父块口径与之前300字符片段的旧评测不同，不能直接对比旧报告。

## 复现与记录

这是历史对照。精排已按用户要求移除，以下对照脚本和命令对应提交 a2ba846；当前脚本只输出RRF单组指标，不应用它覆盖本次历史报告。

- 脚本：`scripts/evaluate_knowledge_rag.py`。评测显式检查人工确认标记，精排降级则中止，不输出“加精排后”假指标。
- 私有原文/标注复核：`data/test-runs/knowledge-rerank-review/review.md` 与 `dataset.json`（已排除Git）。
- 完整逐题排名和状态：`data/test-runs/knowledge-rerank-review/results/report.json`。
- 不含原文的汇总：`evals/results/knowledge-rerank-20261117.json`。
- 模型下载到 `data/models/bge-reranker-base-onnx`，只在评测进程设置目录；没有修改应用 `.env.local`。

```powershell
$env:RAG_RERANKER_DIR=(Resolve-Path data/models/bge-reranker-base-onnx).Path
.venv/Scripts/python.exe -X utf8 scripts/evaluate_knowledge_rag.py --dataset data/test-runs/knowledge-rerank-review/dataset.json --output data/test-runs/knowledge-rerank-review/results/report.json --repeats 3
```

新增真实资料需先重做标签，不允许盲用本次已确认标记。脚本的准备模式会核对旧冻结资料内容，生成未确认的草稿供人工审核；本次人工确认在首次检索模型调用前完成。
