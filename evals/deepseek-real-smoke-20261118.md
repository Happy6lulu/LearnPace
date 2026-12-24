# 真实DeepSeek八题冒烟（2026-11-18）

用户明确授权后按6761d44执行一次，run_id `bf0023b8ff6a452d9ffec196241794c3`。8题/8请求完成，无UNKNOWN、失败或重试；隔离MySQL中8条响应、双轨评估及8条HTTP Trace均核对。输入6468 tokens（缓存命中4480、未命中1988）、输出1780，按官方非高峰缓存费率估算$0.00493504；Runner峰时全未命中保守估算$0.01558656。实际账单可能不同。

逐题输入、模型原始逐项判断、业务结论、Trace和详细局限在本机忽略目录 `data/test-runs/deepseek-eval-runs/bf0023b8ff6a452d9ffec196241794c3/report.md`，原始HTTP envelope位于隔离测试库eval_calls.response。三个提示案例业务结论为prompted；未发生后端逐项引用修正。模型对V2-NEW-01的修复要点判断待人工核查。全部标注pending，未计算准确率。空资料及固定提示回调未验证真实RAG或教师模型；先前39项全库失败未修复。

定价依据：[DeepSeek官方模型价格](https://api-docs.deepseek.com/quick_start/pricing/)。
