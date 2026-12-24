> 历史阶段记录；最新恢复机制与运行条件见 deepseek-eval-recovery.md。

# DeepSeek Eval 离线预检

当前仅完成离线预检，真实Runner、隔离数据库写入、Trace联通与真实冒烟均未完成，不能运行真实评测。没有调用DeepSeek。

计划8题：V2-JUC-01、02、03、04、V2-NEW-01、02、09、21，覆盖正确、错误、部分正确、提示依赖、硬负例、同义正确及历史回放，全部pending。正式标注0条；一致率等指标分母为0，不计算候选符合率。

计划使用deepseek-v4-pro、temperature 0、每次最多输出3000 tokens、每题最多2次。此配置尚未接入生产DeepSeek入口；当前complete没有显式temperature，也没有按预算限制输入或设置硬费用上限。服务端模型名是可变别名，不能保证不可变版本。题集、Prompt和schema的hash及逐题清单见data/test-runs/deepseek-eval-preflight/preflight.json。

按输入UTF-8字节加每次1024字节余量估算，每题最多2次，共63452个输入token规划代理值、输出上限48000 tokens。按DeepSeek官方价格页面2026-11-18所示deepseek-v4-pro高峰未命中输入每百万$1.32、输出每百万$3.96估算$0.273837。此估算并非可执行的费用上限：输入token仅为代理估算，缺少请求预算及计费硬限额，实际价格和用量需要调用前重新确认。

离线输入构造只保留问题、标准、空reference、服务端状态占位和回答，不传候选标签、类别、标准答案。未来必须从隔离测试库的实际检查记录读取hinted；当前预检把它固定为false，不能作为提示案例的真实评估输入。需要使用独立测试库、测试学习者和完整业务入口验证数据隔离及Trace，不应使用生产用户数据。

基线39项失败曾在d397192复现，集中在旧Mock资料补充、Chroma、MCP及记录集成；其中部分覆盖评估输入、持久化或Trace相关依赖，尚不能断定不影响真实链路。先修复或隔离相关基线并完成HTTP Mock端到端验证，再讨论真实冒烟。

正式指标只接收具有reviewer、reviewed_at及confirmed_status的人工确认案例；离线指标函数有分子分母，但尚未与真实Runner接通，不能发布结果。待完成：实现具备费用硬限、固定参数、使用现有DeepSeek入口的Runner；验证独立MySQL、双轨、Trace、出错与重试；人工确认标注；提供可审核成本上限；取得用户明确付费授权。

价格来源：https://api-docs.deepseek.com/quick_start/pricing/
