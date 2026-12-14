# AgenArc

[English](README.md) | **简体中文**

<div align="center">

**有向图 Agent 编排引擎**

[![PyPI - Version](https://img.shields.io/pypi/v/agenarc?color=blue)](https://pypi.org/project/agenarc/)
[![Python](https://img.shields.io/pypi/pyversions/agenarc)](https://pypi.org/project/agenarc/)
[![License](https://img.shields.io/github/license/Rycbartbad/AgenArc)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-900%20passed-brightgreen)](https://github.com/Rycbartbad/AgenArc)

</div>

---

## 设计哲学

> **“机制与策略分离”**

| 层级 | 职责 |
|------|------|
| **内核（Kernel）** | 稳定调度器 —— 安全执行、资源校验、VFS 沙箱与并发隔离 |
| **自进化（Self-repair）** | 在图流内构建自进化能力 —— 无需改动引擎即可演化 Agent |
| **资产边界（Asset boundary）** | `agrc://` 虚拟协议 —— 提示词、脚本、子图与插件封装于独立资产包 |

---

## 架构概览

```
╔══════════════════════════════════════════════════════════════════════════════════╗
║                        AgenArc v0.8  ·  分层智能体图架构                         ║
╠══════════════════════════════════════════════════════════════════════════════════╣
║                                                                                  ║
║  ┌──────────────────┐  ┌──────────────────────────┐  ┌────────────────────────┐  ║
║  │    CLI 命令行    │  │        Python SDK        │  │       Web Studio       │  ║
║  │ agrc run / info  │  │   AgentRuntime 运行时    │  │  可视化 · 追踪 · VFS   │  ║
║  └────────┬─────────┘  └────────────┬─────────────┘  └───────────┬────────────┘  ║
║           │                         │                            │               ║
║           ▼                         ▼                            ▼               ║
║  ┌────────────────────────────────────────────────────────────────────────────┐  ║
║  │                          ExecutionEngine 执行内核                          │  ║
║  ├──────────────────────────┬────────────────────────┬────────────────────────┤  ║
║  │    调度器 (同步/异步)    │     路由与循环控制     │       汇聚 Join        │  ║
║  ├──────────────────────────┼────────────────────────┼────────────────────────┤  ║
║  │       状态与检查点       │   ExecutionHook 钩子   │      Trace 事件流      │  ║
║  └──────────────────────────┴────────────────────────┴────────────────────────┘  ║
║          │                   │                   │                   │           ║
║          ▼                   ▼                   ▼                   ▼           ║
║  ┌────────────────┐  ┌────────────────┐  ┌────────────────┐  ┌────────────────┐  ║
║  │  协议层 (DSL)  │  │   算子与子图   │  │    VFS 沙箱    │  │   插件运行时   │  ║
║  │  JSON Schema   │  │  LLM · Script  │  │  agrc:// 协议  │  │  ToolRegistry  │  ║
║  │    模板解析    │  │  Tool · HTTP   │  │  rwx 权限控制  │  │   OpRegistry   │  ║
║  │    条件路由    │  │ SubGraph 嵌套  │  │    路径隔离    │  │    动态扩展    │  ║
║  └────────────────┘  └────────────────┘  └────────────────┘  └────────────────┘  ║
║                                                                                  ║
╚══════════════════════════════════════════════════════════════════════════════════╝
```

---

## 核心特性

| 类别 | 亮点 |
|------|------|
| **执行调度** | `sync` / `async` / `parallel` 三模式，Router 条件裁剪与反馈循环，Join 多分支汇聚，CheckpointManager |
| **LLM 集成** | 流式输出、多 Provider 自动降级、结构化错误分类、`ErrorHandling` 重试/回退 |
| **内联脚本** | `Script_Node` 支持 3 级信任沙箱（`locked` / `trusted` 默认 / `developer`），含 Gas 与内存限制 |
| **资产打包** | `.agrc` 自包含资产包 —— 协议、提示词、脚本、子图与插件一键打包为 ZIP |
| **虚拟文件系统** | `agrc://` 协议 + `rwx` 权限模型 + 路径穿越防护 |
| **插件体系** | 支持 Python / C++ / External（stdio / HTTP），原子热重载与事件插件（按用户/群会话隔离） |
| **可视化 IDE** | Web Studio —— 图画布编辑、文件树编辑器、语法高亮、Context 面板与 Trace 瀑布流 |
| **子图嵌套** | `SubGraph` 节点嵌入子 `.agrc` 包 —— 独立上下文、自动端口解析、打包自动嵌入 |
| **统一 SDK & CLI** | `AgentRuntime` Python 门面与目标优先 CLI（`--tui` / `--gui` / `-i` / `--serve`）+ `new` / `validate` / `info` / `pack` / `init` / `models` |

## 节点类型

| 节点 | 说明 | 输入 → 输出 |
|------|------|-------------|
| `SubGraph` | 嵌入并执行独立上下文的子 `.agrc` 资产包 | 自动解析：子图 Trigger 输出 → 输入；子图终端节点输出 → 输出 |
| `Trigger` | 图执行入口，标准化输入与事件元数据 | — → `payload`, `meta`（支持 `meta.source`、`meta.user_id` 等解构） |
| `LLM_Task` | 大模型推理（Tool Call、Thinking 控制与多 Provider 降级） | `messages`, `tools` → `message`, `response`, `error`（支持 `message.content`、`.reasoning`、`.tool_calls`、`.has_tool_calls` 解构） |
| `Router` | 条件分支与循环控制（未选中专属分支自动 `SKIPPED`） | `input` → 动态输出端口 |
| `Join` | 并行分支汇聚（`merge` / `concat` / `first` / `last`） | 动态入边 → `output` |
| `Storage` | 持久化磁盘 KV 存储（多作用域、TTL 与事务） | `key`, `value`, `default` → `value`, `success` |
| `Script_Node` | 内联 Python 表达式/语句执行（3 级信任沙箱） | `input` → `result`, `success`, `error` |
| `Prompt_Builder` | 按会话隔离的多轮历史管理（支持单节点 ReAct 重入） | `user`, `assistant`, `tool_results` → `messages` |
| `Message_Filter` | 零代码消息历史过滤（按轮次剥离思维链、裁剪轮数、截断工具输出） | `messages` → `messages` |
| `String_Op` | 零代码字符串处理（`trim`、`replace`、正则提取、`split`/`join`、模板、切片、JSON 编解码） | `text`, `extra` → `result`, `matched`, `length` |
| `Context` | 统一平坦内存 `ctx` 操作节点（点路径与负索引寻址，SubGraph 自动挂载） | `key`, `value`, `default` → `value`, `success` |
| `Log` | 日志输出并透传数据 | `message`, `data` → `message`, `data` |
| `Display` | 统一 v1.0 UI 渲染终端（仅 `steps` 的干净 `DisplayEnvelope`、支持自定义 Chat UI、自动汇总运行错误） | `data`, `view`, `content`, `reasoning`, `tool_calls`, `tool_results`, `session_name`, `history`, `usage`, `attachments`, `sources`, `suggestions`, `error`, `meta` → `display`, `content` |
| `Asset_Reader` | 通过 VFS 读取资产包文件 | `path`, `encoding` → `content`, `metadata`, `success` |
| `Asset_Writer` | 通过 VFS 原子创建/更新/删除资产包文件 | `path`, `content`, `operation` → `success`, `path`, `error` |
| `Runtime_Reload` | 运行时热重载插件与脚本扫描 | `target` → `success`, `reloaded_scripts`, `error` |

---

## 快速开始

```bash
pip install agenarc
```

```bash
# 运行对话 Agent
agenarc examples/pi.agrc -i "Hello!"

# 交互式 REPL
agenarc examples/pi.agrc --tui

# 启动后台事件服务（如 QQ 机器人 / 热键助手）
agenarc examples/euchea.agrc --serve

# 打开 Web 可视化编辑器
agenarc examples/pi.agrc --gui

# 查看已配置的模型服务商与可用模型列表
agenarc models
```

### Python SDK

```python
import asyncio
from agenarc import AgentRuntime

async def main():
    async with AgentRuntime.open("examples/pi.agrc") as rt:
        result = await rt.run({"payload": "Hello!"})
        print(result.status, result.final_outputs)

asyncio.run(main())
```

### 内置示例

| 示例 | 说明 |
|------|------|
| `examples/pi.agrc` | Agent 最小核心实现（ReAct 框架：Thought → Action → Observation 循环与多轮记忆） |
| `examples/qq_bot_agent.agrc` | 现代化 QQ 机器人服务（事件插件 + 会话持久化 `Storage` + `Message_Filter` + `Display` v1.0，`serve` 模式） |
| `examples/euchea.agrc` | Alt+A 热键触发 PDF → C++ 代码生成（独立 VFS 脚本 + `Display` v1.0，`serve` 模式） |

---

## `.agrc` 资产包结构

```text
my_agent.agrc/
├── manifest.json          # v1.0 清单（元数据、permissions、security、limits、runtime）
├── flow.json              # 有向图协议定义（nodes + edges）
├── prompts/
│   └── system.pt          # 支持 {{template}} 的提示词文件
├── scripts/
│   └── tool.py            # 自定义脚本（可选）
├── sub/                   # 嵌套 SubGraph 子包（pack 时自动嵌入）
│   └── translator.agrc/
│       ├── flow.json
│       └── prompts/
├── plugins/               # 内嵌 Python 插件（自动发现）
│   └── my_plugin/
│       ├── agenarc.json
│       └── plugin.py
└── assets/                # 静态资源（可选）
```

---

## SubGraph 子图

一个 `.agrc` 资产包可以作为节点嵌入到另一个图中执行：

```json
{
  "id": "translator",
  "type": "SubGraph",
  "label": "翻译 Agent",
  "config": { "bundle": "translator.agrc" }
}
```

SubGraph 端口自动从子图 bundle 解析：
- **输入端口** = 子图 Trigger 节点的输出端口
- **输出端口** = 子图终端节点（无出边数据流）的输出端口

### Bundle 嵌入与上下文隔离

- 存放在 `sub/` 目录下的子图会在 `agenarc pack` 时自动打入 `.agrc` 压缩包；
- 每个子图拥有独立的 `StateManager`，不会污染父图上下文，父图通过边连接获取子图终端输出。

---

## 配置说明

```yaml
# ~/.agenarc/config.yaml

providers:
  deepseek:
    api_key: sk-your-key
    base_url: https://api.deepseek.com
    default_model: deepseek-chat
    temperature: 0.7

  openrouter:
    api_key: sk-your-key
    base_url: https://openrouter.ai/api/v1
    default_model: openrouter/free

agent:
  checkpoint_dir: ~/.agenarc
```

环境变量可覆盖配置文件：`AGENARC_OPENAI_API_KEY`、`AGENARC_OPENAI_BASE_URL`、`AGENARC_OPENAI_MODEL`、`AGENARC_ANTHROPIC_API_KEY`、`AGENARC_ANTHROPIC_MODEL`、`AGENARC_CHECKPOINT_DIR` 等。

---

## 本地开发

```bash
pip install -e ".[dev]"

pytest tests/                          # 全量测试
ruff check agenarc/                    # 代码检查
ruff format --check agenarc/           # 格式检查
mypy agenarc/ --ignore-missing-imports # 类型检查
```

---

## 文档导航

| 文档 | 说明 |
|------|------|
| [中文文档索引 (ZH)](docs/zh/README.md) | 中文文档导航 |
| [Agent 开发完全指南 (ZH)](docs/zh/agents.md) | 创建 `.agrc` Agent 的完整指南 |
| [插件系统开发指南 (ZH)](docs/zh/plugins.md) | Python / C++ / External 插件开发 |
| [English Documentation (EN)](docs/en/README.md) | English guides ([Agent Guide](docs/en/agents.md) \| [Plugin Guide](docs/en/plugins.md)) |
| [CHANGELOG.md](CHANGELOG.md) | 版本更新日志 |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 贡献指南 |

---

## License

MIT © [Rycbartbad](https://github.com/Rycbartbad)
