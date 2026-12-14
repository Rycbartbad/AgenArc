# AgenArc Agent 开发完全指南

## 目录

1. [什么是 .agrc Agent](#1-什么是-agrc-agent)
2. [创建你的第一个 Agent](#2-创建你的第一个-agent)
3. [目录结构详解](#3-目录结构详解)
4. [manifest.json 完全指南](#4-manifestjson-完全指南)
5. [flow.json 完全指南](#5-flowjson-完全指南)
6. [节点类型详解](#6-节点类型详解)
7. [模板语法](#7-模板语法)
8. [VFS 虚拟文件系统](#8-vfs-虚拟文件系统)
9. [运行和调试](#9-运行和调试)
10. [事件插件](#10-事件插件)
11. [实战教程：以 `examples/pi.agrc` 为参考构建生产级 ReAct Agent](#11-实战教程以-examplespiagrc-为参考构建生产级-react-agent)

---

## 1. 什么是 .agrc Agent

`.agrc` 是 AgenArc 的 Agent 资产包格式。每个 Agent 是一个文件夹，包含执行所需的所有组件：

- **prompts/** - 提示词模板
- **scripts/** - 自定义脚本
- **flow.json** - 工作流定义
- **manifest.json** - 配置信息

---

## 2. 创建你的第一个 Agent

本节创建一个支持多轮对话的 Agent，使用 Prompt_Builder 管理对话历史。

> 提示：也可以直接用 `agenarc new my_agent.agrc --template react`（或 `minimal`）一键生成标准项目骨架。

### 步骤 1：创建目录结构

```
my_agent.agrc/
├── manifest.json
├── flow.json
└── prompts/
    └── system.pt
```

### 步骤 2：编写 manifest.json

```json
{
  "manifest_version": "1.0",
  "name": "my_agent",
  "version": "1.0.0",
  "entry": "flow.json",
  "permissions": {
    "prompts": "r--"
  }
}
```

### 步骤 3：编写 flow.json

```json
{
  "version": "1.0.0",
  "nodes": [
    {"id": "trigger_1", "type": "Trigger", "label": "启动"},
    {
      "id": "pb_user",
      "type": "Prompt_Builder",
      "label": "用户输入",
      "config": {"history": "chat_history"}
    },
    {
      "id": "llm_1",
      "type": "LLM_Task",
      "label": "LLM 调用",
      "config": {
        "model": "deepseek-chat",
        "temperature": 0.7,
        "system_prompt": "agrc://prompts/system.pt"
      }
    },
    {
      "id": "pb_assistant",
      "type": "Prompt_Builder",
      "label": "助手响应",
      "config": {"history": "chat_history"}
    },
    {"id": "log_1", "type": "Log", "label": "日志"}
  ],
  "edges": [
    {"source": "trigger_1", "sourcePort": "payload", "target": "pb_user", "targetPort": "user"},
    {"source": "pb_user", "sourcePort": "messages", "target": "llm_1", "targetPort": "messages"},
    {"source": "llm_1", "sourcePort": "message", "target": "pb_assistant", "targetPort": "assistant"},
    {"source": "llm_1", "sourcePort": "message.content", "target": "log_1", "targetPort": "message"},
    {"source": "pb_assistant", "target": "trigger_1"}
  ]
}
```

**关键设计**：
- `pb_user` 和 `pb_assistant` 配置相同的 `history` 值，共享对话历史
- `pb_assistant → trigger` 的边标识多轮会话
- `llm_1 → log_1` 边将响应输出到日志

### 步骤 4：编写 prompts/system.pt

```jinja2
你是我的人工智能助手，协助我完成各种任务。
```

### 步骤 5：运行 Agent

```bash
# 单次执行
agenarc my_agent.agrc -i "Hello"

# 交互式对话（多轮）
agenarc my_agent.agrc --tui
```

---

## 3. 目录结构详解

### 最小结构（必须）

```
agent_name.agrc/
├── manifest.json    # 必须：Agent 配置
├── flow.json        # 必须：工作流定义
└── prompts/        # 必须：至少一个 .pt 文件
    └── system.pt   # 必须：系统提示词
```

### 完整结构

```
agent_name.agrc/
├── manifest.json      # Agent 元数据
├── flow.json         # 工作流定义
├── prompts/          # Prompt 模板目录
│   ├── system.pt     # 系统提示词（必须）
│   └── user.pt       # 用户提示词（可选）
├── scripts/          # 自定义脚本目录（可选）
│   ├── tool.py       # 工具脚本
│   └── processor.py  # 处理脚本
├── plugins/          # 嵌入式 Python 插件（可选，自动发现）
│   └── my_plugin/
│       ├── agenarc.json
│       └── plugin.py
└── assets/          # 静态资源 + C++/External 插件（可选）
    ├── config.yaml
    └── plugins/      # C++/External 插件（自动安装到全局）
        └── my_plugin/
            ├── agenarc.json
            └── libmy_plugin.so
```

---

## 4. manifest.json 完全指南

`manifest.json` 是 `.agrc` 资产包的统一清单文件（规范版本 `1.0`），按职责拆分为**元数据**、`permissions`（VFS 路径权限）、`security`（安全策略）、`limits`（资源限额）与 `runtime`（运行时选项）五个顶层分区，由 `agenarc.protocol.manifest.load_manifest()` 统一解析与校验。

### 标准完整示例（v1.0）

```json
{
  "manifest_version": "1.0",
  "name": "my_agent",
  "version": "1.0.0",
  "entry": "flow.json",
  "description": "我的第一个 Agent",
  "author": "Your Name",

  "permissions": {
    "prompts": "r--",
    "scripts": "rw-",
    "assets": "r--",
    "prompts/custom": "rwx"
  },

  "security": {
    "autonomy_level": "level_1",
    "immutable_paths": [
      "agrc://prompts/system.pt"
    ]
  },

  "limits": {
    "gas_budget": 1000,
    "max_memory_mb": 128
  },

  "runtime": {
    "hot_reload": false,
    "large_object_keys": []
  }
}
```

### 顶层元数据字段

| 字段 | 必填 | 类型 | 默认值 | 说明 |
|------|------|------|--------|------|
| `manifest_version` | 推荐 | string | `"1.0"` | 清单规范版本号，当前固定为 `"1.0"` |
| `name` | 是 | string | `""` | Agent 名称（建议字母、数字、下划线） |
| `version` | 是 | string | `"1.0.0"` | Agent 语义化版本号（`X.Y.Z`） |
| `entry` | 是 | string | `"flow.json"` | 入口工作流文件路径 |
| `description` | 否 | string | `""` | Agent 功能简介（`agenarc info` 会展示） |
| `author` | 否 | string | `""` | 作者或维护者信息（`agenarc info` 会展示） |
| `permissions` | 否 | object | `{}` | VFS 路径权限映射（纯 `路径 -> rwx` 字典） |
| `security` | 否 | object | `{}` | 安全与自主等级策略 |
| `limits` | 否 | object | `{}` | 沙箱求值与内存限额 |
| `runtime` | 否 | object | `{}` | 运行时开关与状态优化选项 |

### `permissions`：VFS `rwx` 路径权限模型

`permissions` **只存放目录/路径到 3 位 `rwx` 权限串的映射**（合法格式正则：`^[r-][w-][x-]$`），不再混放安全等级或限额字段：

```json
{
  "permissions": {
    "prompts": "r--",
    "scripts": "rw-",
    "assets": "r--",
    "prompts/custom": "rwx"
  }
}
```

| 权限字符 | 含义 |
|---------|------|
| `r` | 读取（read） |
| `w` | 写入 / 修改 / 删除（write） |
| `x` | 执行（execute） |
| `-` | 禁止对应操作 |

**核心规则**：
- **权限继承**：子目录未单独配置时自动继承父目录权限。
- **最小权限默认拒绝**：未配置的目录默认权限为 `---`（`list_dir()` 返回空列表，读写操作报错）。
- **引擎强约束**：所有节点（包括 `Asset_Reader`、`Asset_Writer`、`LLM_Task` 加载 `agrc://`）均受引擎从 `manifest.json` 注入的 `_vfs_permissions` 约束，节点自身配置无法提权。

### `security`：安全与自主等级策略

| 字段 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `autonomy_level` | string | `"level_1"` | 自主等级：`level_0` \| `level_1` \| `level_2` \| `level_3` |
| `immutable_paths` | string[] | `[]` | 不可变 `agrc://` 路径列表，内核禁止 `Asset_Writer` 修改或删除 |

`autonomy_level` 等级说明：

| 等级 | 说明 |
|------|------|
| `level_0` | Zero Knowledge — Agent 无法感知与访问 `agrc://` VFS 协议 |
| `level_1` | Supervised — 仅基础表达式求值（默认） |
| `level_2` | Autonomous — 开放高阶表达式（如列表推导）与工作流自演化能力 |
| `level_3` | Self-Evolving — 最高自主权限（仍受 `immutable_paths` 保护） |

> **说明**：`Script_Node` 的执行沙箱由节点配置 `script_trust_level` 独立控制，默认为 `"trusted"`（安全语句子集 + `@tool` 装饰器，禁止 `import` 与双下划线属性），详见 [6.6 Script_Node](#66-script_node脚本节点)。

### `limits`：沙箱资源限额

| 字段 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `gas_budget` | integer | `1000` | `ASTEvaluator` 表达式求值的最大操作步数（Gas 上限），必须为正整数 |
| `max_memory_mb` | integer | `128` | `SafeContext` 表达式求值内存上限（MB），必须为正整数 |

### `runtime`：运行时选项

| 字段 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `hot_reload` | boolean | `false` | 是否启用热重载 |
| `large_object_keys` | string[] | `[]` | 声明需要走 Copy-on-Write 缓存的大对象状态键，避免在多节点间重复深拷贝 |

## 5. flow.json 完全指南

### 基本结构

```json
{
  "version": "1.0.0",
  "nodes": [...],
  "edges": [...]
}
```

### version 版本号

固定值：`"1.0.0"`

### 源节点自动检测

AgenArc 使用**源节点自动检测**机制：没有入边的节点（源节点）自动作为执行入口点。

**源节点类型**：

- **Trigger 节点**：接收用户输入，进行标准化处理
- **Plugin 节点**：在 serve 模式下自动加载并监听外部事件
- **Script_Node**：可作为自定义数据源

**执行流程**：

```text
源节点 (Trigger/Plugin/Script) → 写入 context.payload → 后续节点
```

**Shell 模式**：用户输入 → 存入 context.payload → Trigger 执行

**Serve 模式**：外部事件 → 写入 context.payload → Plugin 源节点检测到事件 → 后续节点

### nodes 节点列表

节点定义数组，每个节点是一个对象。详见[第6节](#6-节点类型详解)。

### edges 边列表

边定义了节点之间的连接关系：

```json
{
  "source": "node_a",
  "sourcePort": "output_name",
  "target": "node_b",
  "targetPort": "input_name"
}
```

| 字段 | 必填 | 说明 |
|------|------|------|
| `source` | 是 | 源节点 ID |
| `sourcePort` | 否 | 源节点输出端口名，不填则传递所有输出 |
| `target` | 是 | 目标节点 ID |
| `targetPort` | 否 | 目标节点输入端口名，不填则传递到第一个输入端口 |

#### 边的简单表示

如果不需要指定端口，可以简写：

```json
{"source": "trigger_1", "target": "llm_1"}
```

这等同于：

```json
{"source": "trigger_1", "sourcePort": "payload", "target": "llm_1", "targetPort": "message"}
```

#### 连接到 Trigger 的边

当边指向 trigger 时，只需 source 和 target，无需指定端口：

```json
{"source": "pb_assistant", "target": "trigger_1"}
```

这类边只起控制流作用，不传递数据。常见场景：
- **多轮对话**：`pb_assistant → trigger` 标识会话持续
- **Plugin 事件源**：`hotkey_listener → trigger` 标识插件触发入口

Plugin 作为事件源时，必须通过边连接到 Trigger，否则视为无效配置。

---

## 6. 节点类型详解

### 6.1 Trigger（触发器）

**作用**：Trigger 是源节点之一，接收用户输入并标准化为事件格式。

**示例**：

```json
{
  "id": "trigger_1",
  "type": "Trigger",
  "label": "开始",
  "description": "工作流入口"
}
```

**输出端口**：

| 端口名 | 类型 | 说明 |
|--------|------|------|
| `payload` | any | 原始输入或事件消息主载荷 |
| `meta` | object | 通用事件元数据信封：固定包含核心字段（`.source`、`.event_type`、`.timestamp`、`.session_id`、`.raw`），并自动透传 `initial_inputs["meta"]` 及事件中的任意自定义字段（如 `.hotkey`、`.headers`） |

---

### 6.2 LLM_Task（LLM 任务）

**作用**：调用语言模型生成响应。

**示例**：

```json
{
  "id": "llm_1",
  "type": "LLM_Task",
  "label": "对话",
  "config": {
    "model": "deepseek-chat",
    "temperature": 0.7,
    "system_prompt": "你是智能助手"
  }
}
```

**输入端口**：

| 端口名 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| `messages` | array | [] | 对话消息列表 |
| `tools` | array | null | 可选动态工具定义（覆盖节点 `config.tools`） |

**输出端口**：

| 端口名 | 类型 | 说明 |
|--------|------|------|
| `message` | object | 结构化助手消息对象（可直接连入 `Prompt_Builder.assistant`；支持拖出或 `.` 解构为 `.content`、`.reasoning`、`.tool_calls`） |
| `response` | object | 完整结构化响应对象（包含 `content`、`reasoning`、`tool_calls`、`message`、`finish_reason`、`usage`、`provider`、`model` 等，支持 `.field` 解构，推荐用 `response.finish_reason` 配合 `Router` 的 `matchRegex` 判断工具调用） |
| `error` | object | 错误信息（请求失败时） |

**config 配置项**：

| 配置项 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| `provider` | string | 必需 | 提供商名称（如 deepseek、openrouter），与 config.yaml 中的 providers 一致 |
| `model` | string | provider.default_model | 模型名称，会覆盖 provider 的 default_model |
| `temperature` | number | 0.7 | 温度参数，控制随机性（0-1） |
| `max_tokens` | int | 384000（Studio 默认） | 最大输出 token 数 |
| `stream` | bool | true | 是否流式输出文本与推理片段 |
| `thinking` | string \| bool | on（Studio 默认）/ auto（运行时） | 思考开关：`auto` \| `on` \| `off`（DeepSeek 思考模式下会自动为无推理字段的历史 assistant 消息回填 `reasoning_content`） |
| `thinking_effort` | string | medium（Studio 默认） | 思考强度：`none` \| `minimal` \| `low` \| `medium` \| `high` \| `xhigh` |
| `thinking_budget` | int | - | 思考 token 预算（Anthropic / Qwen / OpenRouter / Gemini） |
| `dialect` | string | auto | API 协议方言覆盖（`auto` \| `openai` \| `anthropic` \| `deepseek` \| `qwen` \| `openrouter` \| `gemini` \| `ollama`） |
| `tools` | string \| array \| object | scripts/tools.py（Studio 默认） | 工具声明：支持直接指向 `agrc://scripts/*.py`（静态 AST 自动提取 `@tool` 函数 Schema），也兼容 `agrc://tools.json`、OpenAI JSON、`plugin:*` 与 `builtin:*` |
| `tool_choice` | string \| object | auto | 工具选择策略（`auto` \| `none` \| `required`） |
| `system_prompt` | string | prompts/system.pt（Studio 默认） | 系统提示词（与 messages 列表区分，支持 `agrc://prompts/*.pt`） |

---

### 6.3 Prompt_Builder（消息构建器）

**作用**：按会话（`session_id`）隔离管理对话与工具消息历史，内置 `user`/`assistant` 交替保护，并支持在 ReAct 循环中以**单节点**自动重入。

**示例**：

```json
{
  "id": "pb_1",
  "type": "Prompt_Builder",
  "label": "消息历史",
  "config": {
    "history": "chat_history",
    "max_history": 0
  }
}
```

**配置选项**：

| 选项 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `history` | string | node ID | 会话历史键名（存储在当前 `session_id` 作用域内，不同用户/群聊自动隔离） |
| `max_history` | int | 0 | 最大保留消息数（`0` 表示不限制；`> 0` 时按上限裁剪，且不会在开头留下孤立的 `role="tool"` 消息） |

**输入端口**：

| 端口名 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| `user` | string | null | 用户消息 |
| `assistant` | any | null | 助手消息（纯文本或 `LLM_Task.message` 结构化对象） |
| `tool_results` | any | null | 工具执行结果（可直接接收 `Script_Node` `@tool` 自动分发输出的 `role="tool"` 列表） |

**输出端口**：

| 端口名 | 类型 | 说明 |
|--------|------|------|
| `messages` | array | 完整对话消息列表 |

**单节点 ReAct 循环与端口新鲜度**：
- 引擎会追踪每个节点的上次执行水位（`_last_exec_seq`）与各入边的写入代次（`_input_seqs`）。当同一个 `Prompt_Builder` 在循环中被重入时，会自动忽略早于上次执行水位的陈旧端口（如首轮的 `trigger.payload`），仅追加本轮新到达的 `assistant` 与 `tool_results`。
- 因此标准 ReAct 循环只需 **1 个 `Prompt_Builder`**（同时完全向后兼容多 `Prompt_Builder` 共享同一 `history` 键的写法）：

```text
Trigger.payload ──► Prompt_Builder.user
                    Prompt_Builder.messages ──► LLM_Task.messages
                                                LLM_Task.response.finish_reason ──► Router.input
                                                Router.tool ──► Script_Node (agrc://scripts/tools.py)
                                                LLM_Task.response.tool_calls ──► Script_Node.input
                                                LLM_Task.message ──────────────► Prompt_Builder.assistant
                                                Script_Node.result ────────────► Prompt_Builder.tool_results
```

---

### 6.3.1 Message_Filter（消息过滤与上下文管理）

**作用**：显式、零代码的消息历史变换节点，用于对 `messages` 数组或 `ctx`（`session` 作用域）中的对话上下文进行清洗、裁剪与截断（引擎不做隐式思维链剥离，完全由图编排显式控制）。

**典型用法**：
- **视图过滤**：直接插在 `Prompt_Builder.messages → Message_Filter → LLM_Task.messages` 之间，默认只清洗上一轮思维链、保留当前 turn 思维链与全部 `tool_calls`/`tool` 消息。
- **原地操作 `ctx`**：配置 `history: "chat_history"` + `write_back: true`（或搭配 `Context`（`scope: "session"`）），将清洗后的上下文直接写回会话历史。

**输入端口**：`messages`（array，可选；未连线且配置了 `history` 时直接读取 `ctx` 的 `session` 作用域）。

**输出端口**：`messages`（array，变换后的消息列表）。

**配置选项**：

| 选项 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `scope` | string | `"before_last_user"` | 作用范围：`before_last_user`（仅历史轮次，保留当前 turn）、`all`（全部消息）、`last_turn`（仅当前轮） |
| `strip_fields` | string \| list | `"reasoning_content"` | 要剥离的字段名（逗号分隔或数组），保留 `content`、`tool_calls` 与 `role="tool"` |
| `keep_last_turns` | int | `0` | 按完整 `user` 轮次保留最近 N 轮（`0` 不裁剪，保留开头 `system` 消息） |
| `drop_roles` | string \| list | `""` | 可选要移除的角色列表 |
| `truncate_tool_chars` | int | `0` | 截断作用域内 `role="tool"` 的 `content` 最大字符数（`0` 不截断） |
| `history` | string | `""` | 可选 `session` 上下文键名（如 `"chat_history"`） |
| `write_back` | boolean | `false` | 开启后将清洗结果直接写回 `ctx` 的 `session[history]` |

---

### 6.3.2 String_Op（零代码字符串处理）

**作用**：零代码字符串与文本变换节点，覆盖清洗、替换、正则提取、切分/拼接、模板插值、切片截断以及 JSON 解析/序列化。

**输入端口**：`text`（any，主输入文本或集合）、`extra`（any，可选辅助输入，用于 `concat`/`join`/`template`）。

**输出端口**：`result`（any，变换结果）、`matched`（boolean，是否命中匹配或结果非空）、`length`（number，结果长度）。

**核心配置项**：

| 配置项 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| `operation` | string | `"trim"` | `trim`、`replace`、`regex_extract`、`regex_findall`、`split`、`join`、`concat`、`template`、`slice`、`lower`、`upper`、`contains`、`startswith`、`endswith`、`truncate`、`json_parse`、`json_stringify` |
| `pattern` / `replacement` | string | `""` | 查找子串/正则与替换文本 |
| `separator` | string | `""` | `split` / `join` / `concat` 分隔符 |
| `template` | string | `""` | 模板字符串（如 `User: {text} \| Extra: {extra}`） |
| `prefix` / `suffix` | string | `""` | 前缀与后缀（或 `truncate` 省略符） |
| `regex` / `ignore_case` | boolean | `false` | 是否启用正则与忽略大小写 |
| `start` / `end` / `max_length` / `group` | number | — | 切片起止下标、最大截断长度、正则捕获组序号 |

---

### 6.4 Router（路由）

**作用**：根据条件将执行路由到不同的分支（汇编风格跳转）。

**特性**：
- Router **不声明固定输出端口**，输出端口由边（edge）的 `sourcePort` 决定
- `condition.output` 是标签，与 `edge.sourcePort` 匹配
- 可以是任意字符串：`"A"`、`"exit"`、节点 ID 等
- **多输出**：所有满足条件的分支都会输出，并行执行
- **默认无上限循环**：`config.max_iterations` 默认为 `0`（不设迭代上限）；若显式设置正整数上限，可通过 `config.on_max_iterations` 选择 `"fallback"`（默认，写入 `run` 态 `_loop_exhausted=True` 并优雅切到 `default` 分支）或 `"error"`（抛出 `RuntimeError`）。节点内可通过 `context.iteration` / `_ctx.iteration` 读取当前轮次

**示例**：

```json
{
  "id": "router_1",
  "type": "Router",
  "config": {
    "conditions": [
      {
        "ref": "input",
        "operator": "contains",
        "value": "quit",
        "output": "exit"
      }
    ],
    "default": "continue"
  }
}
```

对应的边：

```json
{"source": "router_1", "sourcePort": "exit", "target": "log_1"}
{"source": "router_1", "sourcePort": "continue", "target": "process_1"}
```

**输入端口**：

| 端口名 | 类型 | 说明 |
|--------|------|------|
| `input` | any | 要判断的输入值 |

**config 配置项**：

| 配置项 | 类型 | 说明 |
|--------|------|------|
| `conditions` | array | 条件数组，按顺序匹配 |
| `default` | string | 默认输出标签 |

**conditions 条件数组**：

```json
{
  "ref": "input",
  "operator": "contains",
  "value": "quit",
  "output": "exit"
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `ref` | string | 引用的变量名 |
| `operator` | string | 操作符 |
| `value` | any | 比较的值 |
| `output` | string | 匹配时输出的标签（与 edge.sourcePort 匹配） |
| `and` | array | 与条件数组 |
| `or` | array | 或条件数组 |
| `not` | object | 否定条件 |

**操作符 (operator)**：

| 操作符 | 说明 | 示例 |
|--------|------|------|
| `eq` | 等于 | `{"operator": "eq", "value": "yes"}` |
| `ne` | 不等于 | `{"operator": "ne", "value": "no"}` |
| `gt` | 大于 | `{"operator": "gt", "value": 5}` |
| `gte` | 大于等于 | `{"operator": "gte", "value": 5}` |
| `lt` | 小于 | `{"operator": "lt", "value": 10}` |
| `lte` | 小于等于 | `{"operator": "lte", "value": 10}` |
| `contains` | 包含 | `{"operator": "contains", "value": "help"}` |
| `notContains` | 不包含 | `{"operator": "notContains", "value": "bad"}` |
| `startsWith` | 开头是 | `{"operator": "startsWith", "value": "!"}` |
| `endsWith` | 结尾是 | `{"operator": "endsWith", "value": "?"}` |
| `in` | 在数组中 | `{"operator": "in", "value": ["a", "b"]}` |
| `notIn` | 不在数组中 | `{"operator": "notIn", "value": ["x", "y"]}` |
| `exists` | 存在 | `{"operator": "exists"}` |
| `notExists` | 不存在 | `{"operator": "notExists"}` |
| `matchRegex` | 正则匹配 | `{"operator": "matchRegex", "value": "^\\d{11}$"}` |
| `notMatchRegex` | 正则不匹配 | `{"operator": "notMatchRegex", "value": "^admin"}` |

**ref 引用路径**：

| 路径格式 | 说明 | 示例 |
|----------|------|------|
| `input` | 输入值 | 直接引用 input 端口 |
| `context.xxx` | 全局上下文 | `context.user_input` |
| `nodes.xxx.outputs.yyy` | 节点输出 | `nodes.llm_1.outputs.response` |

**复合条件示例**：

```json
{
  "and": [
    {"ref": "input", "operator": "contains", "value": "help"},
    {"ref": "context.level", "operator": "gte", "value": 5}
  ]
}
```

```json
{
  "or": [
    {"ref": "input", "operator": "contains", "value": "quit"},
    {"ref": "input", "operator": "contains", "value": "exit"}
  ]
}
```

**Router 循环模式（汇编风格跳转）**

Router 的 `condition.output` 可以是节点 ID，形成环状结构：

```json
{
  "id": "router_1",
  "type": "Router",
  "config": {
    "conditions": [
      {
        "ref": "context._count",
        "operator": "lt",
        "value": 3,
        "output": "counter_inc"
      }
    ],
    "default": "exit"
  }
}
```

对应的边配置：

```json
{
  "edges": [
    {"source": "router_1", "sourcePort": "counter_inc", "target": "counter_inc"},
    {"source": "counter_inc", "target": "router_1"},
    {"source": "router_1", "sourcePort": "exit", "target": "log_1"}
  ]
}
```

**工作原理**：
1. `condition.output` 是标签，与 `edge.sourcePort` 匹配
2. Router 执行后找到 `sourcePort` 匹配的边，执行其 `target` 节点
3. 如果 target 是已执行过的节点，则形成循环（重新执行）
4. 通过 Script_Node 自行实现循环退出条件控制

### Router 多输出模式

当多个条件同时满足时，Router 会**同时输出到所有匹配的分支**：

```json
{
  "id": "router_1",
  "type": "Router",
  "config": {
    "conditions": [
      {"ref": "input", "operator": "gte", "value": 10, "output": "high"},
      {"ref": "input", "operator": "gte", "value": 5, "output": "medium"},
      {"ref": "input", "operator": "gte", "value": 0, "output": "low"}
    ],
    "default": "invalid"
  }
}
```

对应的边配置：

```json
{
  "edges": [
    {"source": "router_1", "sourcePort": "high", "target": "process_high"},
    {"source": "router_1", "sourcePort": "medium", "target": "process_medium"},
    {"source": "router_1", "sourcePort": "low", "target": "process_low"},
    {"source": "router_1", "sourcePort": "invalid", "target": "handle_invalid"}
  ]
}
```

**执行行为**：

- 输入值 `15` → 同时触发 `high`、`medium`、`low` 三个分支（并行执行）
- Router 将输入值存储到 `nodes.router_1.{output_label}`，供各分支读取
- 使用 Join 节点合并多分支结果

**示例流程**：
```
trigger → counter_init → router_1
                          ↓ (counter_inc)
                      counter_inc
                          ↓
                       router_1 (再次执行)
                          ↓ (exit)
                         log_1
```

---

### 6.5 Storage（持久化记忆）

**作用**：跨运行、跨进程重启的长期持久化 KV 存储（默认落盘至 `~/.agenarc/memory/<agent_id>/`，可通过环境变量 `AGENARC_MEMORY_DIR` 或 `config.yaml` 的 `memory.dir` 覆盖，写入采用临时文件原子替换）。

**示例**：

```json
{
  "id": "memory_1",
  "type": "Storage",
  "label": "保存用户偏好",
  "config": {
    "mode": "write",
    "namespace": "user_profile",
    "key": "preferences",
    "ttl": 0,
    "transactional": false
  }
}
```

**输入端口**：

| 端口名 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| `key` | string | `""` | 存储键名（未连线时回退到 `config.key`；`list` 模式下作为前缀过滤） |
| `value` | any | null | 写入 / 追加 / 合并的值 |
| `default` | any | null | `read` 未命中或已过期时返回的默认值 |

**输出端口**：

| 端口名 | 类型 | 说明 |
|--------|------|------|
| `value` | any | 读取的值、写入后的最新值，或 `list` 模式返回的键列表 |
| `success` | boolean | 操作是否成功（`read`/`delete` 未命中时为 `false`） |

**config 配置项**：

| 配置项 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| `mode` | string | `"read"` | `read`（读取）、`write`（覆盖写）、`append`（追加到列表或字符串）、`merge`（浅合并字典）、`delete`（删除）、`list`（按前缀列键） |
| `scope` | string | `"agent"` | 隔离作用域：`agent`（同 Agent 跨会话共享）、`session`（按 `agent_id + session_id` 隔离）、`ephemeral`（仅内存不落盘） |
| `namespace` | string | `"default"` | 命名空间分桶（对应独立 JSON 文件，如 `facts`、`user_profile`） |
| `key` | string | `""` | 静态回退键名（未连接 `key` 输入端口时生效） |
| `ttl` | number | `0` | 可选过期秒数（`0` 表示永不过期；读取/列键时自动惰性清理） |
| `transactional` | boolean | false | 开启后暂存变更，仅在整张图执行成功时原子提交落盘，失败自动回滚 |

**会话发现与 History 展示约束**：

- **后端只读索引**：后端接口（`GET /api/sessions`）仅以只读方式扫描 `<memory_root>/<agent_id>/sessions/<session_id>/` 目录，返回 `id`（`sessionId`）、`name`（来自该目录下的 `_session.json`）与 `updatedAt`，**禁止**后端直接读取或猜测业务 KV 中的 `history` 字段。
- **`session_name` 自动落盘与默认标题回退**：当图内 `Display` 节点输出非空 `session_name` 时，运行时会自动持久化至 `<memory_root>/<agent_id>/sessions/<session_id>/_session.json`（`_` 前缀与用户 `Storage` 命名空间隔离）；若首次非 `dry_run` 运行未显式输出 `session_name`，会自动截取用户首条输入的前 20 个字符作为默认会话标题落盘。
- **通过 `dry_run` 空执行获取 `history` 与会话管理接口**：对话 `history` 完全归属于 Flow 本身。前端切换历史会话时调用 `POST /api/sessions/history` 以 `dry_run=True` 触发空执行（`Storage` 只读不写、`LLM_Task` 直接短路返回 `finish_reason="stop"` 与 `message=None`、`Prompt_Builder` 忽略空 `user`），由 Flow 自行读出 `history` 交给 `Display` 渲染；同时提供 `POST /api/sessions/rename` 与 `POST /api/sessions/delete` 管理会话。

---

### 6.6 Script_Node（脚本节点）

**作用**：执行内联或 `agrc://scripts/*.py` Python 脚本，支持统一变量契约与 `@tool` 工具自动分发。

**示例（单文件同时作为 LLM 工具定义与执行器）**：

```json
{
  "id": "exec_tools",
  "type": "Script_Node",
  "label": "执行工具",
  "config": {
    "script": "agrc://scripts/tools.py",
    "timeout": 30,
    "script_trust_level": "trusted"
  }
}
```

**输入 / 输出端口**：
- 输入：`input`（`any`，上游传入数据，例如 `LLM_Task.response.tool_calls`）
- 输出：`result`（`any`）、`success`（`boolean`）、`error`（`string`）

**config 配置项**：

| 配置项 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| `script` | string | `""` | 内联 Python 代码或 `agrc://scripts/*.py` 路径 |
| `timeout` | integer | `30` | 单次执行超时时间（秒） |
| `script_trust_level` | string | `"trusted"` | 信任等级：`locked`（仅 AST 表达式）\| `trusted`（默认，安全语句与 `@tool`，禁 `import`）\| `developer`（完整本地 Python 运行时） |

**统一变量契约（表达式与语句模式一致）**：

| 变量 | 说明 |
|------|------|
| `input` | 主输入端口值（等价于 `inputs.get("input")`） |
| `inputs` / `_inputs` | 完整输入端口字典（兼容旧版 `_inputs`） |
| `result` / `_result` | 显式返回值（优先级：非 `None` 的 `_result` > 显式赋值的 `result` > `@tool` 自动分发） |
| `context` / `_ctx` | 执行上下文，支持分层状态 `get_session`/`set_session`、`get_run`/`set_run` 与当前循环轮次 `iteration`、`session_id` |
| `tool` | 内置 `@tool` 装饰器（支持 `@tool`、`@tool("alias")`、`@tool(name=..., description=...)`） |

**单文件 `@tool` 脚本示例（零 `tools_schema.json`，零手动分发循环）**：

```python
@tool
def multiply(x: int, y: int) -> dict:
    """
    计算两个整数的乘积。

    Args:
        x: 左操作数。
        y: 右操作数。
    """
    return {"product": x * y}
```

将该文件保存为 `scripts/tools.py` 后，同时配到 `LLM_Task.config.tools = "agrc://scripts/tools.py"` 和 `Script_Node.config.script = "agrc://scripts/tools.py"`：
1. `LLM_Task` 会通过静态 AST 自动提取 OpenAI function schema（含类型注解、`Literal` 枚举、默认值与 docstring 参数说明），不执行脚本。
2. `Script_Node` 在未显式赋值 `result`/`_result` 时，自动解析 `input` 中的 `tool_calls`（支持同步与 `async def`、自动隔离单个工具异常为 `{"error": ...}`），直接输出 `[{"role": "tool", "tool_call_id": ..., "name": ..., "content": ...}]` 接入 `Prompt_Builder.tool_results`。

---

### 6.7 Join（并行同步）

**作用**：同步多个并行分支的输入并合并。

**特性**：
- Join **不声明固定输入端口**，通过入边自动收集上游数据
- **自动穿透**：入边可不指定 `sourcePort`，Join 自动收集上游节点的**所有输出端口**
- 显式指定 `sourcePort` 时，仅收集指定端口的数据
- 输出端口以 `{上游节点ID}_{端口名}` 格式命名，防止多个上游端口名重复
- 使用配置指定合并策略

**使用场景**：当多个节点并行执行后需要汇合时使用。

**示例**：

```json
{
  "id": "join_1",
  "type": "Join",
  "config": {
    "strategy": "merge"
  }
}
```

对应的边配置（显式指定端口）：

```json
{
  "edges": [
    {"source": "branch_A", "sourcePort": "output", "target": "join_1"},
    {"source": "branch_B", "sourcePort": "output", "target": "join_1"}
  ]
}
```

或者使用自动穿透（不指定 `sourcePort`，Join 自动收集上游所有端口）：

```json
{
  "edges": [
    {"source": "trigger", "target": "join"},
    {"source": "llm_task", "target": "join"}
  ]
}
```

**输出端口**（动态生成）：

| 端口名 | 类型 | 说明 |
|--------|------|------|
| `trigger_payload` | any | 从 trigger.payload 透传的数据 |
| `trigger_meta` | object | 从 trigger.meta 透传的元数据对象 |
| `llm_task_message` | object | 从 llm_task.message 透传的助手消息对象 |

当入边不指定 `sourcePort` 时，Join 自动收集上游**所有输出端口**并逐一生成 `{nodeId}_{portName}` 格式的输出端口。

**可视化**：在前端 Studio 中，Join 节点**不显示输入端口**，仅显示动态生成的输出端口（`{nodeId}_{portName}` 格式），避免端口名冲突。

| 策略 | 行为 |
|------|------|
| `first` | 返回第一个输入的值 |
| `last` | 返回最后一个输入的值 |
| `merge` | 合并为 `{"branch_A.output": ..., "branch_B.output": ...}` |
| `concat` | 拼接所有输入为列表 |

---

### 6.8 Log（日志节点）

**作用**：输出调试信息。

**示例**：

```json
{
  "id": "log_1",
  "type": "Log",
  "label": "日志",
  "inputs": [
    {"name": "message", "type": "string", "default": ""},
    {"name": "data", "type": "any", "default": null}
  ],
  "outputs": [
    {"name": "message", "type": "string"},
    {"name": "data", "type": "any"}
  ]
}
```

**输入端口**：

| 端口名 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| `message` | string | "" | 日志消息 |
| `data` | any | null | 要输出的数据 |

---

### 6.9 Context（内存上下文操作）

**作用**：与 `Storage` 完全对称的平坦内存 `ctx` 统一操作节点，支持点路径与负索引寻址（如 `chat_history`、`user.profile.lang`、`chat_history[-1].content`、`sub_a.chat_history`）以及零代码数据结构操作。`ctx` 本身不做内部作用域隔离，`SubGraph` 执行时自动挂载到 `<node_id>` 子路径（可通过 `ctx_mount: "/"` 显式共享根 `ctx`）。

**示例**：

```json
{
  "id": "ctx_1",
  "type": "Context",
  "label": "读取会话历史",
  "config": {
    "mode": "read",
    "key": "chat_history"
  }
}
```

**输入端口**：

| 端口名 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| `key` | string | `""` | 键名或路径（未连线时回退 `config.key`；`list` 模式作前缀过滤） |
| `value` | any | null | `write` / `append` / `extend` / `merge` / `inc` 的操作值 |
| `default` | any | null | `read` 未命中时的回退默认值 |

**输出端口**：

| 端口名 | 类型 | 说明 |
|--------|------|------|
| `value` | any | 读取到的值、修改后的最新值，或 `list` 模式返回的键列表 |
| `success` | boolean | 操作是否成功（`read` / `delete` 未命中时为 `false`） |

**配置选项**：

| 选项 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `mode` | string | `"read"` | `read`、`write`、`append`、`extend`、`merge`、`inc`（默认 `+1`）、`slice`（配合 `start`/`end`）、`delete`、`list`、`clear` |
| `key` | string | `""` | 静态回退键名或路径 |
| `start` / `end` | int | null | `slice` 模式的起止下标（支持负索引，如 `start: -10`） |

---

### 6.10 Display（统一展示与自定义 Chat 协议）

**作用**：将流程输出与具体聊天界面解耦的终端渲染节点。既支持通过统一 `data` 端口传入结构化对象，也支持连接细粒度可选端口，最终归一化为干净的 v1.0 `DisplayEnvelope`（无顶层冗余旧字段，无平铺 `reasoning`/`tool_calls`/`tool_results`，所有中间推理与工具调用统一按轮次存放在 `message.steps` 中）。

**输入端口（全部可选）**：

| 端口名 | 类型 | 说明 |
|--------|------|------|
| `data` | any | 统一结构化 Display 数据或自定义 UI 载荷 |
| `view` | string | 目标前端渲染器 ID（默认 `"chat"`） |
| `content` | any | 主回复正文（Markdown/文本） |
| `reasoning` | string | 思考过程（自动归入 `message.steps`） |
| `tool_calls` | array | 模型发起的工具调用列表（自动归入 `message.steps`） |
| `tool_results` | array | 工具执行返回结果（自动归入 `message.steps`） |
| `session_name` | string | 会话标题（自动持久化至 `_session.json`） |
| `history` | array | 当前会话历史消息列表（供 `dry_run` 空运行切换会话时渲染） |
| `usage` | object | Token / 模型耗时统计 |
| `attachments` | array | 文件/图片/附件列表 |
| `sources` | array | 引用来源列表 `[{title, url}]` |
| `suggestions` | array | 后续建议快捷回复 |
| `error` | any | 显式展示的错误信息 |
| `meta` | object | 扩展元数据 |

**配置选项**：

| 选项 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `view` | string | `"chat"` | 默认渲染器 ID |
| `mode` | string | `"replace"` | `replace`（单次运行内按轮次累积 `message.steps`）或 `overwrite`（仅保留当轮） |
| `sender` | string | `""` | 多 Agent 场景下的发送者署名（单 Agent 留空即可） |
| `collect_errors` | boolean | `true` | 自动收集本轮运行错误总线 `_run_errors` |

**干净 v1.0 `DisplayEnvelope` 协议结构**：

```json
{
  "schema_version": "1.0",
  "type": "display",
  "node_id": "display_15",
  "status": "ok",
  "view": "chat",
  "session": { "id": "s1", "name": "会话标题" },
  "message": {
    "role": "assistant",
    "sender": null,
    "content": "回复正文",
    "steps": [
      {
        "reasoning": "第 1 轮思考",
        "tool_calls": [{ "id": "tc1", "name": "grep", "arguments": {} }],
        "tool_results": [{ "tool_call_id": "tc1", "name": "grep", "content": "..." }]
      }
    ],
    "attachments": [],
    "sources": [],
    "suggestions": [],
    "errors": [],
    "usage": null
  },
  "history": null,
  "data": null,
  "meta": {}
}
```

**自定义 Chat 界面接入**：

Web Studio 通过 `window.AgenArcChat` 桥接层与 `GET /api/chat-ui/config`、`GET /api/bundle-ui/{subpath}`（严格限定于 `<bundle_root>/ui/` 目录）自动发现并挂载自定义 Chat UI：

1. **独立 HTML 页面（推荐）**：在 `.agrc` 包中放置 `ui/chat.html`（或在 `manifest.json` 中配置 `"ui": { "chat": "ui/chat.html" }`），以沙箱 iframe 挂载，通过 `postMessage` 接收 `agenarc:snapshot` / `agenarc:stream` / `agenarc:display` 并发送 `agenarc:action`（`sendMessage`、`newSession`、`selectSession`、`renameSession`、`deleteSession`）。
2. **JS 渲染插件**：放置 `ui/chat.js` 并调用 `window.AgenArcChat.registerRenderer(id, { mount, render, onStream, onDisplay, unmount })`。

---

### 6.11 Plugin（自定义插件算子）

**作用**：调用自定义插件实现的算子。

**示例**：

```json
{
  "id": "my_plugin_op",
  "type": "Plugin",
  "label": "自定义算子",
  "config": {
    "plugin": "my_plugin",
    "function": "process"
  }
}
```

> **注意**：Plugin 节点的 `inputs` 和 `outputs` 端口由插件的 `agenarc.json` 清单文件声明，无需在 flow.json 中重复定义。可视化前端自动从 `agenarc.json` 读取端口信息进行渲染。

**config 配置项**：

| 配置项 | 类型 | 说明 |
|--------|------|------|
| `plugin` | string | 插件名称（agenarc.json 中的 name） |
| `function` | string | 算子名称 |

**详细说明**：

要使用 Plugin 节点，需要：
1. 将插件放入配置的插件目录（默认为 `~/.agenarc/plugins`）
2. 或将 Python 插件内嵌到 Agent 的 `plugins/` 目录中（随 Agent 分发）
3. 或将 C++/External 插件放到 `assets/plugins/` 目录（首次运行自动安装到全局）
4. 在 flow.json 中使用 `type: "Plugin"` 并配置 `config.plugin` 和 `config.function`

详见：[插件开发指南](plugins.md)

---

### 6.12 Asset_Reader（资产读取）

**作用**：读取 Bundle 内的资产文件。

**示例**：

```json
{
  "id": "reader_1",
  "type": "Asset_Reader",
  "config": {
    "path": "agrc://prompts/system.pt",
    "encoding": "utf-8"
  }
}
```

**输入端口**：

| 端口名 | 类型 | 说明 |
|--------|------|------|
| `path` | string | agrc:// 相对路径 |

**输出端口**：

| 端口名 | 类型 | 说明 |
|--------|------|------|
| `content` | string | 文件原文 |
| `metadata` | object | 文件元信息 |

**config 配置项**：

| 配置项 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| `path` | string | - | VFS 路径（必需） |
| `encoding` | string | utf-8 | 文件编码 |
| `required` | boolean | true | 文件不存在时是否报错 |

---

### 6.13 Asset_Writer（资产写入）

**作用**：向 Bundle 内写入/创建资产文件。

**示例**：

```json
{
  "id": "writer_1",
  "type": "Asset_Writer",
  "config": {
    "path": "agrc://scripts/tool.py",
    "atomic": true
  }
}
```

**输入端口**：

| 端口名 | 类型 | 说明 |
|--------|------|------|
| `path` | string | 目标路径 |
| `content` | string | 文件内容 |
| `operation` | string | 操作类型：create/update/delete |

**输出端口**：

| 端口名 | 类型 | 说明 |
|--------|------|------|
| `success` | boolean | 操作是否成功 |
| `path` | string | 实际写入的路径 |

**config 配置项**：

| 配置项 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| `atomic` | boolean | true | 启用原子写入（失败立即回滚） |
| `allow_create` | boolean | true | 允许创建新文件 |

**原子性保证**：
- 写入前先创建 `.tmp` 文件
- 写入成功后 rename
- 失败则删除 `.tmp`，原文件保持不变

---

### 6.14 Runtime_Reload（运行时重载）

**作用**：触发引擎热重载，刷新插件注册表。

**示例**：

```json
{
  "id": "reload_1",
  "type": "Runtime_Reload",
  "config": {
    "target": "both"
  }
}
```

**输出端口**：

| 端口名 | 类型 | 说明 |
|--------|------|------|
| `reloaded_scripts` | array | 重载的脚本列表 |
| `success` | boolean | 重载是否成功 |

**config 配置项**：

| 配置项 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| `target` | string | both | 重载目标：plugins/scripts/both |

**执行流程**：
1. **静默期**：暂停接收新任务，等待当前原子节点执行完毕
2. **Snapshot 保存**：保存当前 Global Context 完整状态
3. 扫描 `scripts/` 目录
4. 对新增/修改的 `.py` 文件执行 AST 扫描
5. 刷新 PluginManager 注册表
6. 恢复 Context（保持不丢失）
7. 返回重载结果

---

### 6.15 Event Plugins（事件插件）

**作用**：事件插件监听外部事件源（QQ、Webhook、Timer 等），并将事件标准化后触发图执行。

**架构**：

```
Event Source (NapCat/Webhook/Timer)
         ↓
    Event Plugin  ← 统一消息格式
         ↓
    Trigger Node ← Source Node (auto-detected)
         ↓
    后续节点执行
```

**使用方式**：

事件插件通过 `agenarc <agent.agrc> --serve` 命令启动，而不是作为节点：

```bash
# 启动事件服务（插件自动检测）
agenarc qq_agent.agrc --serve

# 停止服务：Ctrl+C
```

**Trigger 标准化输出**：

| 输出端口 | 类型 | 说明 |
|---------|------|------|
| `payload` | any | 事件主消息或手动输入载荷 |
| `meta` | object | 事件元数据（包含 `source`、`user_id`、`group_id`、`message`、`message_type`、`raw`、`timestamp`、`token`，支持 `meta.user_id` 等解构连线） |

**标准化事件格式**：

```json
{
  "source": "qq",
  "user_id": 123456,
  "group_id": 789012,
  "message": "你好",
  "raw": { "post_type": "message", ... },
  "timestamp": 1712654321
}
```

**多用户会话管理**：

结合 Prompt_Builder 的 `history` 配置实现多用户独立对话：

```json
{
  "id": "prompt_builder",
  "type": "Prompt_Builder",
  "config": {
    "history": "{{nodes.trigger.meta.user_id}}"
  }
}
```

每个用户的对话历史存储在独立的 context 路径中，服务运行期间自动持久化。

---

## 7. 模板语法

在 prompts/*.pt 文件和节点配置中，可以使用 `{{key}}` 模板变量。模板在**节点执行时解析**（保证实时性）。

### 7.1 模板特性

- **递归解析**：`{{a}}` → `{{b}}` → value（最大深度10）
- **点号访问**：`{{user.name}}` 支持 dict 和 object 属性访问
- **VFS 集成**：`agrc://prompts/system.pt` 先读取文件内容再解析模板

### 7.2 上下文变量

| 语法 | 说明 |
|------|------|
| `{{context}}` | 整个上下文对象 |
| `{{context.xxx}}` | 上下文中的特定字段 |
| `{{user.name}}` | 点号访问嵌套字段 |

### 7.3 节点输出变量

| 语法 | 说明 |
|------|------|
| `{{nodes.xxx.yyy}}` | 获取节点 xxx 的 yyy 输出 |

**示例**：

```jinja2
The LLM said: {{nodes.llm_1.response}}
Token usage: {{nodes.llm_1.usage.total_tokens}}
```

### 7.4 循环变量

| 语法 | 说明 |
|------|------|
| `{{loop.current_item}}` | 当前迭代项 |
| `{{loop.iteration}}` | 当前迭代数 |
| `{{loop.accumulator}}` | 累积值 |

### 7.6 条件模板

```jinja2
{% if context.is_admin %}
Welcome, admin!
{% else %}
Welcome, user!
{% endif %}
```

### 7.7 循环模板

```jinja2
{% for item in items %}
- {{ item }}
{% endfor %}
```

### 7.8 模板使用示例

**prompts/system.pt**：

```jinja2
You are {{agent_name}}, a helpful AI assistant.

User context: {{context.user_context}}

{% if context.is_premium %}
You have premium access.
{% endif %}

Current conversation:
{{context.history}}
```

**prompts/user.pt**：

```jinja2
{{user_input}}

{% if context.attachments %}
Attachments: {{context.attachments}}
{% endif %}
```

### 7.9 VFS + 模板组合

VFS 路径中的文件内容会先被读取，然后进行模板解析：

```json
{
  "config": {
    "system_prompt": "agrc://prompts/system.pt",
    "model": "{{default_model}}"
  }
}
```

这允许：
1. `agrc://prompts/system.pt` → 读取文件内容
2. `{{default_model}}` → 从 context 获取当前模型名称

---

## 8. VFS 虚拟文件系统

VFS 允许通过 `agrc://` 协议安全地访问 bundle 内部的资源，而不需要暴露实际文件系统路径。

### 8.1 VFS 路径映射

| VFS 路径 | 实际路径 |
|----------|----------|
| `agrc://prompts/` | `<bundle>/prompts/` |
| `agrc://scripts/` | `<bundle>/scripts/` |
| `agrc://assets/` | `<bundle>/assets/` |
| `agrc://flow.json` | `<bundle>/flow.json` |

### 8.2 在配置中使用 VFS

**LLM_Task 配置示例**：

```json
{
  "id": "llm_1",
  "type": "LLM_Task",
  "config": {
    "system_prompt": "agrc://prompts/system.pt"
  }
}
```

**Asset_Reader 配置示例**：

```json
{
  "id": "reader_1",
  "type": "Asset_Reader",
  "config": {
    "path": "agrc://scripts/tool.py"
  }
}
```

### 8.3 完整 VFS 路径示例

| 用途 | VFS 路径 |
|------|----------|
| 系统提示词 | `agrc://prompts/system.pt` |
| 用户提示词 | `agrc://prompts/user.pt` |
| 工具脚本 | `agrc://scripts/tool.py` |
| 配置文件 | `agrc://assets/config.yaml` |
| 流程定义 | `agrc://flow.json` |

---

## 9. 运行和调试

### 9.1 配置 API Key

配置文件位置（按优先级递减）：

1. `~/.agenarc/config.yaml`（用户全局配置）
2. `项目根目录/config.yaml`（项目级配置）

**多提供商配置**：

```yaml
providers:
  openrouter:
    api_key: your-openrouter-key
    base_url: https://openrouter.ai/api/v1
    default_model: openrouter/free

  deepseek:
    api_key: your-deepseek-key
    base_url: https://api.deepseek.com
    default_model: deepseek-chat
    temperature: 0.7
```

然后在 flow.json 中指定使用哪个 provider 和 model：

```json
{
  "id": "llm_1",
  "type": "LLM_Task",
  "config": {
    "provider": "openrouter",
    "model": "openrouter/free"
  }
}
```

- `provider`：必需，指定使用哪个提供商
- `model`：可选，不指定则使用 config.yaml 中的 default_model

**常用 API 端点**：

| 服务商 | base_url | 模型示例 |
|--------|----------|----------|
| DeepSeek | `https://api.deepseek.com` | deepseek-chat |
| OpenAI | `https://api.openai.com/v1` | gpt-4, gpt-3.5-turbo |
| OpenRouter | `https://openrouter.ai/api/v1` | openrouter/free, openrouter/deepseek(deepseek-chat) |
| Anthropic | `https://api.anthropic.com` | claude-3-5-sonnet-20240620 |
| Ollama (本地) | `http://localhost:11434/v1` | llama2, mistral |

也可通过 CLI 直接查看已配置的 Provider 与拉取远端可用模型列表（Web Studio 的 `LLM_Task` 检查器也会通过 `/api/llm/providers` 与 `/api/llm/models` 动态同步下拉列表）：

```bash
agenarc models              # 列出所有已配置 Provider 及可用模型
agenarc models deepseek     # 查询指定 Provider 的模型列表
agenarc models --json       # 以 JSON 格式输出
```

### 9.2 运行命令

```bash
agenarc <agent-path> --input '<json>'
```

### 9.3 输入格式

`--input` 参数必须是有效的 JSON：

**简单字符串**：

```bash
--input '{"payload": "Hello"}'
```

**带上下文的输入**：

```bash
--input '{"payload": {"user_input": "Hello", "context": {"name": "Alice"}}}'
```

**多字段输入**：

```bash
--input '{"user_input": "Help me", "mode": "detailed", "language": "zh"}'
```

### 9.4 运行选项

| 选项 | 说明 |
|------|------|
| `--input <json>` | 输入数据（JSON 格式） |
| `--mode <mode>` | 执行模式：sync, async, parallel（默认 async） |
| `-v, --verbose` | 显示详细输出 |

### 9.5 交互式 Shell

交互式 Shell 允许你以 REPL 模式运行 Agent，无需每次输入完整的 JSON：

```bash
agenarc examples/pi.agrc --tui
```

**输入格式**：

| 输入类型 | 示例 | 处理方式 |
|----------|------|----------|
| 纯文本 | `Hello` | 直接作为字符串 payload |
| JSON 对象 | `{"payload":"Hi"}` | 直接作为完整 payload |

**会话持久化**：

Shell 根据 flow.json 的结构决定会话行为：

| Trigger 连接状态 | 行为 |
|-----------------|------|
| 无边连接到 trigger | 每次执行都是全新状态 |
| 有边连接到 trigger | 维护会话状态（多轮对话） |

**说明**：边可以连接到 trigger，但 trigger 忽略边的数据，只使用外部输入。

| 命令 | 说明 |
|------|------|
| `/reset` / `/new` | 重置会话，开启新对话（清空 context） |
| `/quit` / `/exit` | 退出 Shell |

**`_session_first_run` 模板变量**：

`_session_first_run` 在 Shell/Visualize 模式中设置，可作为模板变量在 `.pt` 文件中引用：

| 值 | 含义 | 模板用法 |
|--------|------|------|
| `true` | 会话首次执行 | `{% if context._session_first_run %}欢迎！{% endif %}` |
| `false` | 会话后续执行 | 直接对话、读取 Storage |

**示例会话**：

```
==================================================
AgenArc Interactive Shell
==================================================
Agent: examples/pi.agrc
Context persists during session, resets on new session
Type input and press Enter to execute
  - Plain text: treated as payload
  - JSON object: used as full payload
Commands: /quit, /exit to exit, /reset to start new session
          /info to show agent info, /logs to toggle logs
==================================================

> Hello
[AGENARC] {'messages': [{'role': 'user', 'content': 'Hello'}]}

> World
[AGENARC] {'messages': [{'role': 'user', 'content': 'Hello'}, {'role': 'assistant', 'content': '...'}, {'role': 'user', 'content': 'World'}]}

> /reset
Session reset (new conversation started).

> Hello again
[AGENARC] Hello again from AgenArc!

> /quit
Goodbye!
```

### 9.6 调试技巧

1. **使用 Log 节点**：在关键节点后添加 Log 节点查看输出
2. **简化流程**：先用一个 LLM_Task 测试，再逐步添加其他节点
3. **检查输出**：使用 `-v` 查看完整的节点输出

### 9.7 Python 模块接入与会话持久化

除了 CLI 和 Shell，还可以通过 Python 模块直接调用 Engine：

```python
from agenarc.engine.executor import ExecutionEngine
from agenarc.engine.state import StateManager

# 创建 Engine
engine = ExecutionEngine()
engine.load_protocol("my_agent.agrc")

# 创建会话 StateManager（只创建一次）
session_state = StateManager(auto_checkpoint=False)
# 获取第一个源节点作为 graph_id
source_nodes = engine._find_source_nodes()
graph_id = source_nodes[0].id if source_nodes else "agent"
session_state.initialize("session_id", graph_id)

# 多轮对话：每次执行前绑定 session StateManager
while True:
    user_input = input("> ")
    if user_input == "quit":
        break

    # 绑定 session StateManager
    engine._state = session_state

    # 执行（StateManager 不会被重新创建）
    result = engine.execute({"input": user_input})
    print(result.final_outputs)

    # session_state 中已保存所有 context，可继续累积
```

**核心原理**：每次 `execute()` 会创建新的 `StateManager`，通过手动绑定 `engine._state`，实现跨执行的 context 持久化。

**`_session_first_run` 模板变量**：

```python
session_state.set_global("_session_first_run", True)  # 由 Shell/Visualize 模式自动设置
session_state.set_global("_session_first_run", False) # 可通过模板读取
```

---

## 10. 事件插件

事件插件提供了一种扩展 AgenArc 的方式，通过监听外部事件源（QQ 消息、Webhook、Timer 等）来触发图的执行。

### 10.1 内置事件插件

| 插件 | 说明 |
|------|------|
| `qq` | QQ 事件监听，通过 NapCat WebSocket 接收消息（OneBot v11） |
| `qq_reply` | QQ 消息发送，通过 NapCat WebSocket 发送消息（OneBot v11） |

### 10.2 服务模式

使用 `agenarc <agent.agrc> --serve` 命令启动后台服务，事件插件会在收到事件时触发图执行：

```bash
# 启动事件服务（插件自动检测）
agenarc <agent.agrc> --serve

# 停止服务：Ctrl+C
```

### 10.3 工作原理

```
Event Plugin (e.g., QQ)
         ↓
    标准化事件格式
         ↓
    Trigger 节点（源节点）
         ↓
    后续节点执行
```

1. Event Plugin 通过 `start(trigger_callback)` 启动监听
2. 收到事件后，Plugin 将事件转换为标准化格式
3. 调用 `trigger_callback(standardized_event)` 触发图执行
4. Trigger 节点接收事件，输出标准化字段供下游节点使用

### 10.4 Bundle 内嵌事件插件

事件插件可以嵌入在 `.agrc` bundle 的 `plugins/` 目录中，随 agent 分发，无需修改引擎代码：

```
euchea.agrc/
└── plugins/
    └── hotkey_plugin/
        ├── agenarc.json   # name: "hotkey", type: "event"
        └── plugin.py      # HotkeyPlugin class
```

serve 命令启动时会自动扫描 `plugins/` 子目录，读取每个 `agenarc.json` 的 `name` 字段，与 flow.json 中 Plugin 源节点的 `config.plugin` 匹配，加载并启动事件插件。

```bash
# 使用 bundle 内嵌事件插件
agenarc examples/euchea.agrc --serve
```

### 10.5 标准化事件格式

所有事件插件使用统一的事件格式：

```json
{
  "source": "qq",
  "user_id": 123456,
  "group_id": 789012,
  "message": "你好",
  "raw": { "post_type": "message", ... },
  "timestamp": 1712654321
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `source` | string | 事件来源，如 "qq"、"webhook"、"timer" |
| `user_id` | any | 用户标识（格式取决于来源） |
| `group_id` | any | 群组标识（私聊为 0） |
| `message` | any | 消息内容 |
| `raw` | any | 原始事件数据 |
| `timestamp` | integer | 事件时间戳（Unix 秒） |

### 10.5 开发新的事件插件

创建一个新的事件插件需要：

**1. 创建插件目录结构**

```
agenarc/plugins/my_plugin/
├── agenarc.json
└── plugin.py
```

**2. 编写 agenarc.json**

```json
{
  "name": "my_plugin",
  "version": "1.0.0",
  "entry": "plugin.py",
  "type": "event",
  "operators": ["MyPlugin"]
}
```

或者，如需声明输入/输出端口（供可视化前端展示），使用对象格式：

```json
{
  "name": "my_plugin",
  "version": "1.0.0",
  "entry": "plugin.py",
  "type": "event",
  "operators": [{
    "name": "MyPlugin",
    "inputs": [
      {"name": "input", "type": "any"}
    ],
    "outputs": [
      {"name": "output", "type": "any"}
    ]
  }]
}
```

**3. 编写 plugin.py**

```python
from agenarc.plugins.event_plugin import EventPlugin

class MyPlugin(EventPlugin):
    @property
    def name(self) -> str:
        return "my_plugin"

    async def start(self, trigger_callback):
        # 启动事件监听
        # 收到事件时调用：
        # await trigger_callback({
        #     "source": "my_plugin",
        #     "user_id": ...,
        #     "group_id": 0,
        #     "message": ...,
        #     "raw": ...,
        #     "timestamp": ...
        # })
        pass

    async def stop(self):
        # 清理资源
        pass
```

### 10.6 QQ 插件配置

QQ 插件支持以下配置（在 `agenarc.json` 中）：

```json
{
  "name": "qq",
  "version": "1.0.0",
  "entry": "plugin.py",
  "type": "event",
  "config": {
    "ws_url": "ws://127.0.0.1:3001",
    "auto_reconnect": true,
    "reconnect_interval": 5,
    "filter_groups": [],
    "filter_users": [],
    "accept_private": true,
    "accept_group": true
  }
}
```

| 配置项 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| `ws_url` | string | ws://127.0.0.1:3001 | NapCat WebSocket 地址 |
| `auto_reconnect` | boolean | true | 断线自动重连 |
| `reconnect_interval` | integer | 5 | 重连间隔（秒） |
| `filter_groups` | array | [] | 只接收指定群号（空=全部） |
| `filter_users` | array | [] | 只接收指定用户（空=全部） |
| `accept_private` | boolean | true | 接收私聊 |
| `accept_group` | boolean | true | 接收群聊 |

---

## 11. 实战教程：以 `examples/pi.agrc` 为参考构建生产级 ReAct Agent

本节不再重复粘贴 `examples/` 中的完整 JSON 文件，而是以 `examples/pi.agrc` 为蓝本，拆解一个生产级 Coding Agent 的五个核心设计模式，帮助你从零搭出可维护的 `.agrc` 流程图。

### 11.1 拆分资产包职责（Prompt / Tools / SubGraph 分离）

把提示词、工具逻辑、水位检测和子任务拆到各自目录，让 `flow.json` 只负责编排数据流与控制流：

- **`prompts/system.pt`**：系统指令与工作规范，由 `LLM_Task` 通过 `agrc://prompts/system.pt` 加载。
- **`scripts/tools.py`**：集中定义 `@tool` 工具函数（`pi.agrc` 中实现了 `read`/`write`/`edit`/`bash`/`grep`/`find`/`ls` 7 个工具）。
- **`scripts/compact_guard.py`**：轻量水位检测脚本，估算当前上下文占比并输出是否需要压缩。
- **`sub/compact.agrc/`**：把“长上下文摘要压缩”封装成独立子图（`SubGraph`），与主图状态隔离。

### 11.2 会话历史恢复与 `dry_run` 空运行兼容

不要让前端或后端绕过流程图去猜 KV 存储结构，而是把“读历史 → 清洗 → 组装 → 写回”显式画在图里：

1. **读取与清洗**：入口触发后，用 `Storage`（`mode: "read", scope: "session"`）读出历史列表，再经 `Message_Filter` 剥离 `reasoning_content` 等冗余字段，写入 `Context`（`scope: "session"`）。
2. **组装上下文**：`Prompt_Builder` 绑定同一个 `history` 键，接收 `trigger.payload` 并输出完整 `messages`。
3. **自动兼容前端切换会话**：当用户在 Web Studio 侧边栏点击旧会话时，后端以 `dry_run=True` 跑一遍这张图——`Storage` 只读不写、`LLM_Task` 直接短路、`Prompt_Builder` 忽略空输入，最终由 `Display.history` 把该会话的历史原样交还前端。

### 11.3 用 `SubGraph` 做上下文水位保护（80% 自动压缩）

多轮 ReAct 工具输出很容易撑爆上下文窗口。在 `Prompt_Builder` 与 `LLM_Task` 之间插入一段“守卫 + 子图压缩”链路：

1. **`ctx_guard`（`Script_Node`）**：统计 `messages` 长度/估算 Token，超过阈值（如 80%）时输出触发标记。
2. **`compact_router`（`Router`）**：未超限直接放行到 `LLM_Task`；超限时路由到 `SubGraph`（`sub/compact.agrc`）。当模型返回 `finish_reason == "length"` 且上下文占用过高但输出仍有限（可恢复的长度截断）时，也会触发一次压缩后重试。
3. **子图摘要回写**：`sub/compact.agrc` 在独立上下文里优先按安全 `user` 边界（单轮长工具链时退回到有界 `assistant` 边界）切分历史并跑完摘要，返回压缩后的 `messages` 并同步写回 `Context` 与 `Storage`，再继续进入主 `LLM_Task`。

### 11.4 单文件 `@tool` 与单 `Prompt_Builder` ReAct 循环

1. **一处定义，两处复用**：同时把 `LLM_Task.config.tools` 和 `Script_Node.config.script` 指向 `agrc://scripts/tools.py`。`LLM_Task` 会静态提取所有 `@tool` 的 OpenAI Schema；`Script_Node` 收到 `tool_calls` 后自动分发执行并输出标准 `role="tool"` 结果列表。
2. **基于 `finish_reason` 驱动循环**：`Router` 读取 `llm.response.finish_reason`——命中 `tool_calls` 时进入 `exec_tools` 执行工具，再把 `llm.message` 与 `exec_tools.result` 送回 `Prompt_Builder` 开启下一轮；命中 `stop` 时跳出循环。
3. **端口水位防重入冲突**：由于引擎跟踪每个节点的 `_last_exec_seq` 与入边 `_input_seqs`，循环重入 `Prompt_Builder` 时会自动忽略首轮陈旧的 `trigger.payload`，只追加新到达的 `assistant` 与 `tool_results`。

### 11.5 持久化落盘与 `Display` v1.0 解耦展示

循环结束后做两件事：

1. **持久化**：将最终 `messages` 通过 `Storage`（`mode: "write", scope: "session"`）写回磁盘。
2. **统一输出**：连入 `Display` 节点（`content`、`reasoning`、`tool_calls`、`tool_results`、`history`、`usage`、`session_name`），由算子统一归一化为干净的 v1.0 `DisplayEnvelope`（所有多轮思考与工具调用按轮次归档到 `message.steps`，无顶层冗余字段）。后续如需定制聊天界面，只需在包内添加 `ui/chat.html` 或 `ui/chat.js`，流程图本身一行不用改。

### 11.6 本地运行与延伸参考

```bash
# 运行 / 交互调试 / 打开 Web Studio
agenarc examples/pi.agrc -i "帮我检查当前目录结构"
agenarc examples/pi.agrc --tui
agenarc examples/pi.agrc --gui
```

- 如需参考**常驻事件服务 + 外部消息回复**（`agenarc <agent.agrc> --serve`），可直接查看 `examples/qq_bot_agent.agrc/`。
- 如需参考**包内嵌事件插件 + 本地文件批处理脚本**，可直接查看 `examples/euchea.agrc/`。

---

## 附录：常见问题

### Q: 如何创建新的节点类型？

继承 `IOperator` 并注册到 `OperatorRegistry`（或以插件形式放入 `plugins/`）。可在子类中按需覆写 `get_ui_metadata()`、`get_config_schema()`、`get_port_subfields()`，后端 `GET /api/operators` 会自动导出完整 Schema 给 Web Studio，无需修改任何前端代码。

### Q: 如何处理错误？
A: 在节点中添加 errorHandling 配置：

```json
{
  "errorHandling": {
    "strategy": "retry",
    "maxRetries": 3,
    "fallbackNode": "fallback_id"
  }
}
```

### Q: 如何实现多轮对话？
A: 使用 Prompt_Builder 节点的 `history` 配置实现多轮对话：

```json
{
  "nodes": [
    {"id": "trigger_1", "type": "Trigger"},
    {"id": "pb_user", "type": "Prompt_Builder", "config": {"history": "chat_history"}},
    {"id": "llm_1", "type": "LLM_Task", "config": {...}},
    {"id": "pb_assistant", "type": "Prompt_Builder", "config": {"history": "chat_history"}}
  ],
  "edges": [
    {"source": "trigger_1", "sourcePort": "payload", "target": "pb_user", "targetPort": "user"},
    {"source": "pb_user", "sourcePort": "messages", "target": "llm_1", "targetPort": "messages"},
    {"source": "llm_1", "sourcePort": "message", "target": "pb_assistant", "targetPort": "assistant"},
    {"source": "pb_assistant", "target": "trigger_1"}
  ]
}
```

关键点：
- `pb_user` 和 `pb_assistant` 配置相同的 `history` 值以共享对话历史
- `pb_assistant → trigger` 的边用于标识多轮对话会话
- Shell 中输入纯文本会自动作为 `payload` 传递

### Q: 支持哪些编程语言？
A: Script_Node 目前只支持 Python。
