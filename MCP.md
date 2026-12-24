# Time Agent MCP

本项目作为 MCP Server，通过本地 stdio 向支持 MCP 的 AI 客户端提供8个只读工具。客户端负责选择工具和调用模型；本服务复用项目数据库与 GitHub 查询实现，不调用 DeepSeek，不需要启动网页或 FastAPI。

## 接入

1. 使用 Python 3.12 或更高版本，在项目虚拟环境安装 `backend/requirements.txt`；按 README 配置 MySQL 并执行迁移。读取学习档案需要项目根目录的 `.env.local` 中的 `DATABASE_URL`，或同名进程环境变量。
2. 在项目目录执行下列命令，生成当前电脑的绝对路径配置：

   ```powershell
   .venv/Scripts/python.exe scripts/mcp_config.py
   ```

3. 将输出的 `time-agent` 服务配置加入 MCP 客户端。该输出使用常见的 `mcpServers` JSON 格式；具体客户端如采用其他格式，填写相同的 `command` 和 `args` 即可。客户端通过 stdin/stdout 启动、握手并调用服务。不要把这个命令当作 HTTP 地址，不要手工向协议进程输入聊天消息。项目路径有空格也无需给参数额外添加引号。
4. 验证协议连接：

   ```powershell
   .venv/Scripts/python.exe scripts/check_mcp.py
   ```

   验证会启动真实子进程，完成握手、发现工具、读取能力说明、验证非法参数被拒绝；不会发送私人档案、调用付费模型或写学习记录。

## 工具

| 工具 | 用途 | 限制 |
| --- | --- | --- |
| `list_learning_sessions` | 发现学习对话ID | 最近最多20条 |
| `get_learning_progress` | 知识点状态、计时、最新估时 | 最多100个知识点，不返回待测答案/评分标准 |
| `list_materials` | 发现资料版本ID和导入状态 | 最近最多20条 |
| `search_materials` | 按关键词查已解析资料，可限定版本 | 字面匹配，最多5段，每段2000字符 |
| `read_material_chunks` | 根据版本和片段序号继续阅读 | 最多5段，每段2000字符 |
| `github_search` | 搜索公开仓库 | 最多5个结果 |
| `github_list` | 读取仓库目录 | 最多100项 |
| `github_read` | 从指定行读取文本/代码 | 最多10000字符 |

资源 `time-agent://capabilities` 说明服务范围和限制。所有工具提供输入 schema 和只读注解；结果包含结构化 JSON，错误通过 MCP `isError` 返回。资料保留版本ID、片段ID、页码（PDF）、章节和字符位置；`start_char/end_char` 为原片段区间，`excerptStartChar/excerptEndChar` 为本次返回文本区间，均左闭右开。`truncated` 表示段内截断，`hasMore` 表示还有后续片段；读取时使用最后一项 `ordinal + 1` 继续。搜索按版本/片段顺序返回，不是语义相似度排序。

例如外部 AI 可以先调用 `list_learning_sessions` 和 `get_learning_progress`，了解之前的学习情况，再用 `list_materials` 和 `search_materials` 查找下次讲解的依据。模型仍需根据用户意图判断是否调用工具，MCP 本身不保证教学或估时正确。

## 范围

- 当前服务面向本机默认学习者，没有远程 HTTP 端口和多用户认证。持有本机启动配置的客户端可以读取默认学习者资料，只应连接信任的客户端；数据是否随后发给外部模型取决于客户端。
- 查询只使用 SELECT，不初始化或改写学习档案。调用方不能通过参数切换学习者，跨归属ID不会返回记录。不要把当前 stdio 服务直接包装成公网服务。
- 已提取但摘要尚未完成的片段也可检索；尚未提取的页面不能读取，仍需在项目中指定范围继续导入。
- GitHub 只查询公开资料，不传递项目模型密钥；拒绝路径穿越和非文本文件。资料里的文字只是引用数据，不能授权执行操作。
- 项目内部 Agent 继续复用原有 Function Calling 和服务层。本次增加的是对外 MCP 服务，尚未把内部工具调用改为 MCP Client，也不通过 MCP 调度主/子 Agent。
- 不提供改分、标记掌握、修改计时或执行任意代码的工具；当前计时与估时口径保持现有行为。

实现使用 [官方 MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)，依赖锁定见 `backend/requirements.txt`。
