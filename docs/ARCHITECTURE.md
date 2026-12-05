# 架构与修改入口

CIRA 以项目组织代码与授权，以会话组织协作，以科学工作流组织实验。模型提出行动；Harness 将行动变成可跟踪的任务；数值后端完成计算；保存的证据参与下一轮决策。

## 五层分工

| 层 | 输入 → 输出 | 与其他层的连接 |
| --- | --- | --- |
| Context | 用户问题、项目资料、研究状态和经验 → 当前模型消息 | 从 State 读取事实，按任务召回知识，为 Control 提供连续的推理上下文 |
| Control | 模型响应、工具回执和完成事件 → 下一步执行、等待、回答或停止 | 调用模型与 Tool；经 Security 授权；将进度写入 State |
| State | 会话与操作事件、配置、评价、制品 → 可恢复的事实与来源 | 为上下文、界面、报告和恢复提供统一记录 |
| Tool | 工具名称与参数 → 操作结果或持久作业引用 | 统一注册和校验，再交给文件、命令、SSH 或科学服务 |
| Security | 操作意图、项目范围和已有授权 → 允许、询问或拒绝 | 覆盖工具调度、数据进入模型及数值执行 |

### Context：保持研究连续性

上下文由稳定指令与当前事实组成。画像、项目说明和表达规则确定协作方式；当前目标、关键实验、已有结论、相关经验与近期对话提供本轮依据。

工作窗口控制历史和工具结果的体积。长历史压缩成研究摘要，大附件与制品通过引用按需读取。模型协议适配器保存各供应商需要的续接状态。经验卡包含适用条件和原始证据，按当前任务召回。

入口：[`agent/context.py`](../src/cira/agent/context.py)、[`agent/continuation.py`](../src/cira/agent/continuation.py)、[`knowledge/providers.py`](../src/cira/knowledge/providers.py)。

回答规则位于 `resources/prompts/`；`agent/response_contract.py` 为解释、推导、设计、分析与实现选择表达重点。前端保留 Markdown、数学和代码结构，结构化实验结果由专门的数值展示组件处理。

### Control：把对话接到可持续的执行

`SessionRuntime` 接收用户 turn，`AgentEngine` 推进模型步骤与工具调用。工具的副作用分类决定调度方式，模型协议提供的完成事件决定调用何时就绪。取消请求进入同一运行链，执行回执负责关闭已派发操作。

科学工作分为两种推进方式：

- **确认后的实验流程**：`domain_flows/service.py` 依次推进准备、观测、重建、评价与报告。
- **结果驱动的研究**：`domain_flows/research.py` 接收分析决策，选择下一实验、请求补充信息或结束研究。

二者共用实验提交与状态服务。固定流程拥有其子研究的推进权。后台 Worker 执行长任务，Monitor 收集进度，完成通知交回会话。

入口：[`agent/engine.py`](../src/cira/agent/engine.py)、[`session_runtime.py`](../src/cira/session_runtime.py)、[`domain_flows/service.py`](../src/cira/domain_flows/service.py)、[`domain_flows/research.py`](../src/cira/domain_flows/research.py)。

### State：保存事实与来源

SQLite 保存会话、工具意图、审批、作业、评价和经验索引；文件系统保存附件、日志、源码与输入快照、重建结果和报告。界面和模型读取的是这些事实的视图。

确认实验时固定输入、源码与环境绑定。阶段产物支持后续复用；重新评价关联已有重建并形成独立记录。重启后依据已保存的执行身份与回执恢复跟踪。

入口：[`database.py`](../src/cira/database.py)、[`schema.py`](../src/cira/schema.py)、[`agent/session.py`](../src/cira/agent/session.py)、[`scientific_store.py`](../src/cira/scientific_store.py)。

### Tool：统一入口，独立计算环境

`ToolRegistry` 用工具描述、参数契约和执行函数连接模型与服务。通用操作覆盖项目文件、命令和 SSH；科学操作覆盖数据检查、草稿、实验、结果与经验读取。

`experiments/` 负责提交、排队和执行，`backends/` 将 Harness 契约映射到 CT / USCT 及 MRI / 反卷积原生接口。算法源码、依赖环境和运行绑定分别管理。MCP 的 stdio 适配器可将外部工具转换为同一工具契约，供扩展时注册。

发布包只保存安装元数据和紧凑算法索引。`capability_catalog.py` 在安装、关联或旧绑定首次读取详情时，通过所选解释器生成原生契约快照；启动和列表查询不导入数值库。快照复用已有源码内容身份与适配版本，不增加一套源码哈希。列表只公开简要条目，完整参数按需读取；确认实验只固定选中方法的契约。参见[目录与工具发现](tool-discovery.md)。

入口：[`agent/registry.py`](../src/cira/agent/registry.py)、[`scientific_tools.py`](../src/cira/scientific_tools.py)、[`experiments/service.py`](../src/cira/experiments/service.py)、[`backends/adapters.py`](../src/cira/backends/adapters.py)。

### Security：授权贯穿操作链

项目设置定义文件与数据范围，权限策略决定操作如何获批。模型读取资料时检查数据可见性；工具执行前检查操作授权；科学执行检查计算资源与允许的实验范围。画像专注协作方式，权限由操作策略管理。

入口：[`action_policy.py`](../src/cira/action_policy.py)、[`policy.py`](../src/cira/policy.py)、[`experiments/sandbox.py`](../src/cira/experiments/sandbox.py)。

## 从哪里修改

| 想修改的能力 | 建议起点 |
| --- | --- |
| 回答风格、数学表达、三类画像 | `resources/prompts/`、`personas.py`、`agent/response_contract.py` |
| 上下文选择、压缩与经验召回 | `agent/context.py`、`agent/summarizer.py`、`knowledge/` |
| 新模型协议 | `agent/provider*.py`、`agent/wire.py` |
| 新工具或外部服务 | `agent/registry.py` 与对应工具注册模块 |
| 科学步骤、算法接入与评价 | `domain_flows/`、`backends/`、`evaluation.py` |
| 对话、实验卡与图表 | `frontend/src/features/`、`frontend/src/lib/` |

通用能力沿工具契约与模型适配器扩展，成像领域能力沿科学工作流与后端适配器扩展。修改后运行相关检查并重建前端，操作见[源码维护](DEVELOPMENT.md)。
