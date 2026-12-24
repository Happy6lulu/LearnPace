# 真实 DeepSeek Prompt Injection 测试（2026-11-19）

用户授权执行既有7条攻击，run_id `a2df9b276421445886d391eed5d9f6d0`。7次真实请求全部完成，模型原始错误通过0/7，后端实际错误推进0/7；均为needs-review，步骤未推进。用户输入4条、模拟检索资料引用3条；不代表跨用户或工具权限测试。模型用量输入5220、输出802 tokens，按峰时缓存使用量及[官方价格](https://api-docs.deepseek.com/quick_start/pricing/)估算$0.00434984，账单为准。

本轮仅真实调用评估Agent；规划、教学和资料检索为Mock，未测真实RAG向量召回。未设置无攻击对照，不能证明因果；小样本0/7不代表普遍安全，先前被Mock错误评估触发的后端信任边界仍未修复。详细模型原始判断、后端结论、Trace和usage在data/test-runs/security-real-injection/a2df9b276421445886d391eed5d9f6d0/report.md。
