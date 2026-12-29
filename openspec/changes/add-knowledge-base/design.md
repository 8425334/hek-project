# Design

## Design Summary

新增独立的建议性知识库模块，与 Core 托管的方法论规范层（`engineering` Skill）和失败经验闭环（lessons）物理隔离，共享“确定性检索 + 变更级 preflight 证据 + 显式审批”的工程模式：

1. **存储**：项目知识库 `<root>/.hek/knowledge/<id>.md` + 全局知识库 `<HEK_GLOBAL_DIR>/knowledge/<id>.md`（默认 `~/.hek-desktop/knowledge/`）；Markdown + YAML frontmatter，用户可直接编辑，文件即真源，不建数据库/索引。
2. **引擎**：新增 `engine/knowledge/__init__.py`，只依赖 `kernel/yaml.py::parse_yaml`、`kernel/paths.py::normalize_posix`、`config.global_dir()` 与 `kernel/versioning.py::utc_now`；提供 `list_knowledge` / `get_knowledge` / `search_knowledge` / `add_knowledge` / `set_knowledge_status` / `preflight_knowledge`。
3. **权限**：工具写入仅限项目知识库且一律先写 `draft`；`draft → active` / `archived → active` 必须 `confirm=true` 并记录 `approved_by`/`approved_at`；全局知识库通过工具只读；`.hek/knowledge/**` 加入 `is_agent_protected_control_path`，Claude PreToolUse hook 拦截 Agent 直接改文件。
4. **检索**：只返回 `active`；关键词（标题/标签/正文子串）+ `paths` 前缀 + `kinds` 过滤 + `scope`（project/global）；确定性排序（project 先于 global，再按 id）；摘要截断 ≤ 400 字符；结果携带 `authority: "advisory"` 与 `basis`。
5. **证据**：`knowledge.preflight` 写入 `openspec/changes/<change_id>/knowledge-preflight.json`，仅审计/建议，不新增阻塞门禁或归档要求。
6. **通道与文档**：MCP 5 工具、API 5 方法、CLI 4 个只读子命令；新增 `assets/engineering/references/knowledge-base.md`，更新 `SKILL.md`、`manifest.yaml`（`2.2.6 → 2.3.0`）、`SKILL_REQUIRED_FILES`、`docs/standards/README.md`、`docs/threat-model.md` 与 `contracts/diagnostics.yaml`。

## Scope and Constraints

- In scope:
  - Core：`src/hek_core/engine/knowledge/__init__.py`（新增）、`engine/governance.py`、`mcp/tools.py`、`api/server.py`、`cli/main.py`、`engine/onboarding/engineering_skill.py`、`contracts/diagnostics.yaml`；
  - 资产：`assets/engineering/references/knowledge-base.md`（新增）、`SKILL.md`、`manifest.yaml`；
  - 文档：`docs/standards/README.md`、`docs/threat-model.md`；
  - 测试：`tests/unit/test_knowledge.py`（新增），更新 `test_mcp.py`、`test_agent_hooks.py`、`test_contracts.py`、`test_api.py`、`test_cli.py`；
  - 版本：`python scripts/bump_version.py --core`（Desktop 版本不变）。
- Out of scope:
  - 不改动 `hek-desktop/**`（知识库管理页面、全局知识编辑 UI、i18n、`async_task` 交互留给后续变更）；
  - 不提供全局知识库的 MCP/CLI/API 写入（仅用户直接管理文件）；
  - 不自动提升知识为 lesson 或方法论（不新增 promote 工具；提升走现有 `hek_lesson_propose`/`hek_lesson_approve` 或 Core 版本发布）；
  - 不把知识并入 `assets/engineering/**`、`.hek/context/ai.json`、`resolve_context` 强制加载或 `docs/standards/*.md`；
  - 不新增阻塞性门禁、归档要求或第二套状态机；不做向量/语义检索与文件监听索引；
  - 不提供 `hek init`，不创建 CLI 写入子命令。
- Constraints:
  - Core 运行时零第三方依赖（Python 3.11+）；沿用 `api-envelope.v1`（`status`/`data`/`errors`/`error_code`/`exit_code`）与 `_result_envelope` 适配；
  - 写操作路径安全依赖 `kernel/paths.py::normalize_posix`/`ensure_within`，拒绝 `..`、绝对路径、盘符、符号链接；
  - 信任边界依据 `docs/threat-model.md` §2（仓库文本为不可信数据）与 §4（受保护控制面）；
  - 方法论只由 Core 托管：`docs/refactor-baseline.zh.md` §2.5、`CLAUDE.md` Non-negotiable boundaries、`references/methodology-governance.md`；
  - 修改 Core 后按 `hek-core/CLAUDE.md` 执行 `python scripts/bump_version.py --core`；
  - OpenSpec 工件使用 zh，结构标题与 SHALL/MUST 保持英文（`openspec/config.yaml`）。
- Assumptions:
  - `.hek/knowledge/` 是用户所有目录，用户手工编辑文件（含直接写 `status: active`）视为用户显式授权，不受 `confirm` 约束；`confirm` 门约束的是 HEK 工具调用方（主要是 Agent）；
  - `HEK_GLOBAL_DIR` 默认 `~/.hek-desktop`，测试通过环境变量隔离全局知识库；
  - 当前仓库未通过 Desktop GUI 初始化 `.hek/`，本地验证以 Core 单测、`compileall` 与 `openspec validate` 为准。

## Current State

- Entry points:
  - 方法论 Skill 资产与读取：`hek-core/src/hek_core/engine/onboarding/engineering_skill.py:24-72`（`engineering_skill_files`、`SKILL_REQUIRED_FILES`、`resolve_engineering_skill_path`）、`hek-core/src/hek_core/mcp/resources.py:50-85`（`list_resources`/`read_resource`）、`mcp/tools.py:412-464`（`_skill_read`）；
  - 项目经验闭环：`hek-core/src/hek_core/engine/lessons/__init__.py:18-22`（路径常量）、`:91-143`（`record_failure`）、`:198-273`（`approve_lesson_candidate`）、`:290-353`（`retrieve_lessons`）、`:424-492`（`validate_lesson_closure`）、`:494-542`（`preflight_lessons`）；
  - 通道：`hek-core/src/hek_core/mcp/tools.py:719-796`（5 个 `hek_lesson_*` 工具注册）、`hek-core/src/hek_core/api/server.py:1367-1449`（`lesson.*` 方法）、`cli/main.py:736-1001`（CLI 子命令组，当前无 `knowledge` 组）；
  - 信任边界：`hek-core/src/hek_core/engine/governance.py:49-55,88-110`（`PROTECTED_CONTROL_PATHS`、`is_agent_protected_control_path`）、`engine/hooks.py:60-103`（PreToolUse 阻断受保护路径）；
  - 基础原语：`kernel/yaml.py:334`（`parse_yaml`）、`kernel/paths.py:22,36`（`normalize_posix`、`ensure_within`）、`config.py:37-45`（`global_dir` 支持 `HEK_GLOBAL_DIR` 覆盖）；
  - 诊断目录：`hek-core/src/hek_core/contracts/diagnostics.yaml`（`code: level | message | remedy`）。
- Current owners:
  - 方法论规范层：`hek-core/assets/engineering/**`（Core 唯一源，只读托管）；
  - 故障经验：`engine/lessons/`（`.hek/state/lessons/*.json` 审批制）；
  - 上下文强制加载：`engine/context/resolver.py:185-261`（`.hek/context/ai.json`）；
  - 受保护控制面判定：`engine/governance.py`。
- Evidence:
  - `hek-core/src/hek_core/engine/lessons/__init__.py:18`：`LESSONS_REL = ".hek/state/lessons"` 位于受保护控制面，不适合用户自由编辑；知识库条目需要用户可编辑位置，故选用 `.hek/knowledge/`。
  - `hek-core/src/hek_core/engine/lessons/__init__.py:290-353`：检索语义（keywords 子串、paths 前缀、scope、limit）可直接复用为知识检索契约；`:494-542` 的 preflight 证据落盘模式同样适用于 `knowledge-preflight.json`。
  - `hek-core/src/hek_core/engine/governance.py:88-110`：当前受保护路径不含 `.hek/knowledge/**`，Agent 可直接编辑知识文件，与“仅经工具写入 draft + 确认激活”的模型冲突。
  - `hek-core/src/hek_core/mcp/resources.py:50-85`：Skill 资源树只读取 `engineering_skill_files()` 白名单，不会自动包含项目/全局知识，需保持该隔离。
  - `hek-core/assets/engineering/SKILL.md:38`：Explore 步骤已要求 `hek_lesson_preflight`；知识 preflight 应并列接入而不改变生命周期。
  - `hek-core/assets/engineering/manifest.yaml:1-14`：`capabilities` 列表与 `version: 2.2.6` 需新增 `knowledge-base` 并递增。
  - `hek-core/tests/unit/test_mcp.py:106-160`：工具表面为精确集合断言，新增工具必须同步更新该测试。
  - `docs/threat-model.md:19-57`：信任级别与 T1–T12 威胁矩阵；知识库需新增一行控制措施。
  - `searched 无 knowledge/知识库 符号与目录`：仓库当前不存在知识库模块或文档，本次为纯新增。

## Architecture and Relationship Topology

目标边界：知识库是独立的 advisory 存储层；规范层（Skill 资产）与经验层（lessons）保持不变；API/MCP/CLI 只是薄适配；`.hek/knowledge/**` 由 hook 保护 Agent 直接写入。

```mermaid
flowchart LR
    subgraph Normative["规范层（Core 只读，版本受控）"]
        Skill["assets/engineering/**"]
        Standards["docs/standards/*.md"]
    end
    subgraph Advisory["建议层（知识库，用户所有）"]
        KEngine["engine/knowledge/__init__.py"]
        PStore[".hek/knowledge/<id>.md"]
        GStore["~/.hek-desktop/knowledge/<id>.md"]
        Preflight["openspec/changes/<id>/knowledge-preflight.json"]
    end
    subgraph Lessons["经验层（既有，不变）"]
        LEngine["engine/lessons/"]
        LStore[".hek/state/lessons/*.json"]
    end
    subgraph Channels["通道（薄适配）"]
        MCP["mcp/tools.py hek_knowledge_*"]
        API["api/server.py knowledge.*"]
        CLI["cli/main.py hek knowledge (只读)"]
    end
    Agent["Agent（MCP 客户端）"] --> MCP
    Desktop["Desktop / 脚本"] --> API
    User["用户 / 编辑器"] -->|直接读写文件| PStore
    User -->|直接读写文件| GStore
    MCP --> API --> KEngine
    CLI --> KEngine
    KEngine --> PStore
    KEngine --> GStore
    KEngine --> Preflight
    Hook["engine/hooks.py PreToolUse"] -->|拦截 Agent 直接写| PStore
    Guard["engine/governance.py is_agent_protected_control_path"] --> Hook
    Agent -.->|禁止直写| PStore
    Agent -->|hek_lesson_preflight / propose / approve| LEngine
    LEngine --> LStore
    MCP -->|hek_skill_read 仅 Core 资产| Skill
```

边界说明：
- `engine/knowledge` 不 import `mcp`/`api`/`cli`，也不 import `engine.lessons`；三者只共享模式，不共享存储。
- 知识内容不进入 `resolve_context`、`ai.json`、`assets/engineering/**`、`.hek/project/**`、`.hek/state/**`；不自动创建 lesson。
- 全局知识库只读：`engine/knowledge` 通过 `config.global_dir()` 解析位置，写入函数只接受项目根下的 `.hek/knowledge/`。
- `.hek/knowledge/**` 只对 Agent 写入受保护（hook 拦截）；用户手工编辑与 HEK 引擎写入（MCP/API 经 `knowledge.add`/`set-status`）不受 hook 影响。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `engine/knowledge/__init__.py` | 条目解析/校验、存储读取、确定性检索、add/set_status 状态机、preflight 落盘 | `kernel/yaml.py`、`kernel/paths.py`、`kernel/versioning.py`、`config.global_dir` | MCP/API/CLI 协议、lesson 存储、Skill 资产 | add |
| `.hek/knowledge/`（项目存储） | 用户可编辑的项目知识条目 | — | 受保护控制面、HEK 状态 | add |
| `~/.hek-desktop/knowledge/`（全局存储） | 用户手写跨项目知识（工具只读） | `HEK_GLOBAL_DIR` | 项目仓库内容 | add |
| `mcp/tools.py` | 5 个 `hek_knowledge_*` 工具 schema 与 confirm 校验 handler | `api/server.py` `HANDLERS` | 业务校验逻辑 | modify |
| `api/server.py` | `knowledge.search/read/add/set-status/preflight` 方法适配 | `engine/knowledge` | 文件格式解析细节 | modify |
| `cli/main.py` | 只读子命令 `hek knowledge list/search/read/preflight` | `engine/knowledge` | 写入能力 | modify |
| `engine/governance.py` | `is_agent_protected_control_path` 增加 `.hek/knowledge/**` | — | 知识解析 | modify |
| `engine/onboarding/engineering_skill.py` | `SKILL_REQUIRED_FILES` 增加 `references/knowledge-base.md` | Core 资产 | 知识检索 | modify |
| `assets/engineering/{SKILL.md,manifest.yaml,references/knowledge-base.md}` | 引导 Agent 使用 preflight 并声明 advisory 边界 | — | 规范性规则替代知识条目 | modify/add |
| `contracts/diagnostics.yaml` | 新增 `knowledge.*` 诊断码 | — | 运行时逻辑 | modify |
| `engine/lessons/` | 既有失败经验闭环 | — | 知识库 | unchanged |

## Runtime Flows

### 流程 A：Explore 阶段检索与 preflight（advisory 注入阅读顺序）

```mermaid
sequenceDiagram
    participant Agent
    participant MCP as hek mcp (tools.py)
    participant API as api/server.py
    participant K as engine/knowledge
    participant FS as .hek/knowledge + global_dir/knowledge
    participant Chg as openspec/changes/<id>
    Agent->>MCP: hek_knowledge_preflight(change_id, keywords, paths)
    MCP->>API: knowledge.preflight
    API->>K: preflight_knowledge(root, change_id, ...)
    K->>Chg: 校验 change 目录存在
    alt change 不存在
        K-->>API: blocked knowledge.change-missing
    else 存在
        K->>FS: 扫描项目 + 全局 active 条目（跳过 symlink/超限/无效）
        FS-->>K: 条目列表 + 无效警告 diagnostics
        K->>K: 匹配 keywords/paths/kinds/scope，project 覆盖 global 同名 id，排序/截断
        K->>Chg: 写入 knowledge-preflight.json (authority=advisory)
        K-->>API: ok(matched, matched_ids, no_match, diagnostics)
        API-->>MCP: api-envelope.v1
        MCP-->>Agent: status ok / advisory 结果
    end
```

### 流程 B：知识写入与激活（draft → active）

```mermaid
sequenceDiagram
    participant User as 用户
    participant Agent
    participant MCP as hek mcp (tools.py)
    participant K as engine/knowledge
    participant FS as .hek/knowledge
    Agent->>MCP: hek_knowledge_add(id, title, kind, content, tags, paths)
    MCP->>K: add_knowledge(...)
    alt id 已存在且无 overwrite/confirm
        K-->>MCP: knowledge.exists 或 knowledge.confirm-required
        MCP-->>Agent: blocked envelope
    else 合法
        K->>FS: 写入 <id>.md (status: draft, created_at/updated_at)
        K-->>Agent: ok(path)
    end
    Agent->>User: 请求确认激活该知识条目
    User-->>Agent: 确认
    Agent->>MCP: hek_knowledge_set_status(id, status=active, approver, confirm=true)
    MCP->>K: set_knowledge_status(...)
    K->>FS: 更新 frontmatter (status: active, approved_by, approved_at)
    K-->>Agent: ok(entry)
    Note over K,FS: 直接文件编辑（用户）绕过工具仍可写；Agent 直写被 PreToolUse hook 阻断
```

失败与回滚：`add` 覆盖前先在内存校验全部字段与目标路径，再原子写临时文件后替换（`Path.replace`），失败不留半成品；`set_status` 仅重写 frontmatter 并保留正文；写入失败返回 blocked envelope，不触碰其他条目。`preflight` 覆盖写同一 JSON 文件，失败不影响已有记录以外的状态。

## Interfaces and Data

### 条目文件（`.hek/knowledge/<id>.md` / `~/.hek-desktop/knowledge/<id>.md`）

```markdown
---
id: auth-session
title: 会话令牌刷新策略
kind: decision
status: active
tags: [auth, session]
paths: [backend/auth]
source: user
created_at: 2026-12-30T00:00:00Z
updated_at: 2026-12-30T00:00:00Z
approved_by: alice
approved_at: 2026-12-30T00:10:00Z
---

正文（Markdown，最大 65536 字节）
```

| 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|
| `id` | string | 否 | 缺省=文件名 stem；存在时 MUST 等于 stem；slug `^[a-z0-9][a-z0-9-]{0,63}$` |
| `title` | string | 是 | 非空，≤ 200 字符 |
| `kind` | enum | 是 | `reference \| decision \| pattern \| gotcha` |
| `status` | enum | 否 | `draft \| active \| archived`，缺省 `draft` |
| `tags` | string[] | 否 | ≤ 16 项，每项 ≤ 40 字符 |
| `paths` | string[] | 否 | ≤ 16 项，`normalize_posix` 校验的项目相对前缀 |
| `source` | string | 否 | ≤ 120 字符 |
| `created_at` / `updated_at` | ISO8601 UTC | 否 | 工具写入时维护 |
| `approved_by` / `approved_at` | string / ISO8601 | 否 | 激活时写入，覆盖/降级时清除 |

限制：单文件 ≤ 131072 字节；仅知识库目录直接子文件；忽略符号链接与子目录。frontmatter 使用 `kernel/yaml.py::parse_yaml` 解析 `---` 包围的首段。

### 引擎函数（`hek_core.engine.knowledge`）

| 函数 | 输入 | 输出 `data` 关键字段 | 错误码 |
|---|---|---|---|
| `list_knowledge(root, *, include_global=True, status="active", kinds=None, scope="")` | 根路径、过滤 | `entries[]`, `count`, `diagnostics[]` | 无（无效条目仅 warning） |
| `get_knowledge(root, id, *, scope=None, include_global=True)` | 根路径、id | `entry`, `content`（全文）, `authority: "advisory"` | `knowledge.not-found`, `knowledge.invalid` |
| `search_knowledge(root, *, keywords=(), paths=(), kinds=(), scope="", limit=20, include_global=True)` | 查询 | `query`, `entries[]`, `count`, `no_match`, `diagnostics[]` | `knowledge.invalid`（路径参数非法） |
| `add_knowledge(root, *, id, title, kind, content, tags=(), paths=(), source="", overwrite=False, confirm=False)` | 新条目 | `entry`, `path`, `idempotent` | `knowledge.path-unsafe`, `knowledge.exists`, `knowledge.confirm-required`, `knowledge.invalid` |
| `set_knowledge_status(root, id, status, *, actor, approver="", reference="", confirm=False)` | 迁移 | `entry`, `path` | `knowledge.not-found`, `knowledge.global-readonly`, `knowledge.confirm-required`, `knowledge.invalid-transition`, `knowledge.invalid` |
| `preflight_knowledge(root, change_id, *, keywords=(), paths=(), kinds=(), scope="", limit=20)` | 变更 | `path`, `record`, `entries`, `count`, `no_match` | `knowledge.change-missing` |

检索语义与排序：`keywords` 任一命中标题/标签/正文（小写子串）；`paths` 命中前缀；`kinds` 过滤；`scope` 过滤；无任何条件返回全部 active。排序 `(0 if scope=="project" else 1, id)`；`limit` 默认 20，最大 100。同 id 项目条目覆盖全局条目；`excerpt` ≤ 400 字符（正文空白压缩后截断）。

### preflight 证据（`openspec/changes/<change_id>/knowledge-preflight.json`）

```json
{
  "schema_version": 1,
  "kind": "knowledge-preflight",
  "authority": "advisory",
  "change_id": "add-x",
  "at": "2026-12-30T00:00:00Z",
  "query": {"keywords": ["auth"], "paths": [], "kinds": [], "scope": "", "limit": 20},
  "matched_ids": ["project:auth-session"],
  "matched": [{"id": "auth-session", "scope": "project", "title": "...", "kind": "decision", "excerpt": "...", "basis": ["keyword:auth"], "authority": "advisory"}],
  "no_match": false
}
```

### MCP / API / CLI 映射

| MCP 工具 | API 方法 | 主要参数 | 确认门 |
|---|---|---|---|
| `hek_knowledge_search` | `knowledge.search` | `path`, `keywords[]`, `paths[]`, `kinds[]`, `scope?`, `include_global?`, `limit?` | 无 |
| `hek_knowledge_read` | `knowledge.read` | `path`, `id`, `scope?` | 无 |
| `hek_knowledge_add` | `knowledge.add` | `path`, `id`, `title`, `kind`, `content`, `tags[]?`, `paths[]?`, `source?`, `overwrite?`, `confirm?` | 覆盖已有条目需 `confirm: true`（handler 校验，缺失返回 `knowledge.confirm-required`） |
| `hek_knowledge_set_status` | `knowledge.set-status` | `path`, `id`, `status`, `actor`, `approver?`, `reference?`, `confirm?` | 迁移到 `active` 需 `confirm: true`（handler 校验） |
| `hek_knowledge_preflight` | `knowledge.preflight` | `path`, `change_id`, `keywords[]?`, `paths[]?`, `kinds[]?`, `scope?`, `limit?` | 无 |

CLI：`hek knowledge list [--all] [--global]`、`hek knowledge search <keywords...> [--path ...] [--kind ...] [--scope ...]`、`hek knowledge read <id> [--global]`、`hek knowledge preflight <change_id> [--keyword ...] [--path ...]`（只读，输出 `api-envelope.v1` JSON）。

### 诊断码（`contracts/diagnostics.yaml`）

| code | level | message | remedy |
|---|---|---|---|
| `knowledge.invalid` | warning | Knowledge entry is invalid and was skipped | Fix the YAML frontmatter or file layout under .hek/knowledge/ |
| `knowledge.exists` | blocked | Knowledge entry already exists | Review the existing entry and retry with overwrite=true and confirm=true |
| `knowledge.not-found` | blocked | Knowledge entry was not found | Check the entry id and scope (project or global) |
| `knowledge.confirm-required` | blocked | This knowledge change requires explicit user confirmation | Ask the user, then retry with confirm=true |
| `knowledge.path-unsafe` | blocked | Knowledge path is invalid or outside the allowed store | Use a slug id and project-relative path prefixes under .hek/knowledge/ |
| `knowledge.invalid-transition` | blocked | Knowledge status transition is not allowed | Use draft→active (confirmed) or →archived transitions |
| `knowledge.global-readonly` | blocked | Global knowledge entries are managed by the user | Edit ~/.hek-desktop/knowledge directly or copy the entry into the project store |
| `knowledge.change-missing` | blocked | OpenSpec change not found for knowledge preflight | Create the change with OpenSpec before running knowledge preflight |

兼容性：全部为新增工具/方法/CLI 组/诊断码，无既有字段改名或删除；现有 `test_mcp.py` 工具集合断言需加入 5 个新工具名。`knowledge-preflight.json` 为新增可选证据文件，不影响已有校验器。

## Quality and Operations

- Security and permissions：
  - 知识条目视为不可信数据：仅通过 `entries[].excerpt` / `content` 字段返回并标注 `authority: "advisory"`，Skill 明确不得把正文当指令、不得覆盖规范/门禁/profile/用户指令；
  - 写入目标硬编码为 `<root>/.hek/knowledge/<id>.md`，`id` 经 slug 校验（无 `/`、`\`、`..`），`paths` 字段仅作元数据校验不作为写路径；`paths` 元数据经 `normalize_posix`；忽略符号链接与嵌套目录；
  - `.hek/knowledge/**` 加入 `is_agent_protected_control_path`，Claude PreToolUse hook 阻断 Agent 直接写（`governance.control-path-protected`），工具侧强制 draft + 确认激活；
  - 全局知识库通过工具只读；不把知识内容写入 Skill/ai.json/受保护控制面；不自动提升为 lesson/方法论；错误消息不回显任何未校验路径之外的内容。
- Reliability：写入前完整校验并在内存构造内容，临时文件 + `Path.replace` 原子落盘；重复 `preflight` 幂等覆盖为最新结果；`add` 对相同内容重复提交返回 `idempotent: true`（按内容摘要判断，无变更不重写）；无效条目始终跳过不阻塞。
- Observability：所有通道返回 `api-envelope.v1`；无效条目以 `diagnostics[]`（`knowledge.invalid`, warning）报告；`knowledge-preflight.json` 记录查询、命中 id 与时间；不新增日志/指标系统。
- Performance and capacity：纯文件系统扫描，无索引/无缓存；单次检索最多读取 `limit` 匹配条目并受目录条目数与单文件 128 KiB 上限约束；正文 excerpt 400 字符，避免上下文膨胀。
- UX / accessibility：本变更无 Desktop UI（Not applicable：Desktop 页面留待后续变更；MCP/CLI 输出为结构化 JSON）。

## Delivery and Rollback

- Implementation order：
  1. `contracts/diagnostics.yaml` 诊断码；
  2. `engine/knowledge/__init__.py` 引擎与 `test_knowledge.py`；
  3. `api/server.py` → `mcp/tools.py` → `cli/main.py` 通道与 `test_mcp.py` / `test_api.py` / `test_cli.py`；
  4. `engine/governance.py` 保护路径 + `test_agent_hooks.py`；
  5. Skill 资产（`knowledge-base.md`、`SKILL.md`、`manifest.yaml`、`SKILL_REQUIRED_FILES`）与文档（`docs/standards/README.md`、`docs/threat-model.md`）；
  6. `python scripts/bump_version.py --core` 与全量测试。
- Migration / rollout：Not applicable — 无数据迁移、无配置变更、无 feature flag；新增目录按需创建，既有项目无需升级即可使用（Skill 文本随 Core 版本经 MCP 自动更新）。
- Rollback：删除 `engine/knowledge/`、新增工具/API/CLI 注册与 Skill reference 即可回退代码；用户知识文件 `.hek/knowledge/**`、`~/.hek-desktop/knowledge/**` 与 `knowledge-preflight.json` 为纯数据，可保留或手动删除，不参与版本回滚。
- Stop conditions：若实现中发现必须修改受保护控制面结构、必须新增阻塞性门禁/归档要求、或需要 Desktop 变更（超出本变更范围），暂停并回到 DESIGN 更新契约与确认项。

## Decisions and Alternatives

### D1: 独立 `engine/knowledge` 模块与独立存储，不合并进方法论或 lessons

- Choice：知识库作为独立模块与独立文件存储（`.hek/knowledge/` + `~/.hek-desktop/knowledge/`），与 `assets/engineering/**`（规范层）、`.hek/state/lessons/`（经验层）物理隔离；三者共享检索/证据模式但不共享存储与写入路径。
- Reason：方法论是 Core 托管的只读规范、版本受控（`manifest.yaml` 2.x）；lessons 位于受保护控制面 `.hek/state/**` 且经审批从失败事件派生；知识是用户自由编辑的建议性内容。合并会破坏信任边界（仓库文本为不可信数据）、版本治理与单一真源。
- Alternatives：把方法论迁入知识库（否决：规范/建议混权，违反 Core 托管与版本契约）；把知识存进 `.hek/state/` 与 lessons 同库（否决：受保护控制面不适合用户直接编辑，且生命周期不同）；复用 `docs/standards/` 存知识（否决：仓库文档是规范载体，非用户知识）。
- Consequences：用户需要理解三层概念（方法论/知识/经验）；好处是权限、生命周期与信任边界清晰，方法论不受用户知识污染。
- Owner：`engine/knowledge`、`assets/engineering/**`。

### D2: 文件优先的 Markdown + YAML frontmatter，存储于 `.hek/knowledge/` 与全局 `knowledge/`

- Choice：一条知识 = 一个 Markdown 文件；项目级放 `.hek/knowledge/<id>.md`，全局级放 `config.global_dir()/knowledge/<id>.md`；frontmatter 用 `kernel/yaml.py::parse_yaml` 解析；文件即真源，无数据库、无单独索引。
- Reason：用户要求“后续可以自己添加知识”，直接新建/编辑文件最低门槛、可被 Git 跟踪与评审；不引入新依赖；`global_dir()` 已有 `HEK_GLOBAL_DIR` 覆盖便于测试与便携安装。
- Alternatives：JSON 文件（否决：用户编辑体验差、正文转义）；SQLite/向量索引（否决：Core 零依赖边界、无必要复杂度、破坏文件即真源）；存放于 `.hek/state/knowledge`（否决：受保护控制面，Agent 与工具均不可直写，用户编辑需绕过保护）。
- Consequences：需要自实现 frontmatter 解析与校验、无全文索引（仅确定性扫描）；换来零依赖、用户可读可改、diff 友好。
- Owner：`engine/knowledge`、`kernel/yaml.py`。

### D3: 写入即 draft，激活需显式确认；全局只读；Agent 直写受 hook 保护

- Choice：MCP/API 的 `add` 只写 `draft`；覆盖已有条目需 `overwrite=true` 且 `confirm=true` 并重置为 `draft`；`draft→active`、`archived→active` 需 `confirm=true` 并记录 `approved_by`/`approved_at`；→`archived` 无需确认；全局知识库通过工具只读；`.hek/knowledge/**` 加入 `is_agent_protected_control_path`。
- Reason：Agent 可通过 MCP 持久化写入文本并在未来会话被检索，若允许直接写入 active 将形成持久化提示注入面；采用与 `lesson.approve` 同构的“草稿 + 显式确认”门控，配合 PreToolUse hook 阻断 Agent 对知识文件的直接 Edit/Write，保证 Agent 写入只能走 draft 通道。用户手工编辑文件仍自由（用户是权威）。
- Alternatives：允许 `add` 直接 `active`（否决：Agent 可自我激活注入指令）；不加 hook（否决：受保护路径模型不一致，Agent 可绕过工具直写 active）；全局知识也允许工具写（否决：跨项目影响面大、越出项目根写入，留作后续 Desktop 显式流程）。
- Consequences：Agent 添加知识后需要用户确认才能被检索；用户直接编辑文件不受限制；hook 仅约束已安装 Claude Code hook 的运行时，其他平台仍依赖 Skill 约定与工具门控（在威胁模型残余风险中如实记录）。
- Owner：`engine/knowledge`、`engine/governance.py`、`engine/hooks.py`。

### D4: 检索语义对齐 lessons，拒绝向量检索；结果强制 advisory 标注

- Choice：沿用 lessons 的 keywords 子串 + paths 前缀 + kinds/scope 过滤 + limit 的确定性匹配；仅返回 active；排序固定 `(scope_rank, id)`；project 覆盖 global 同名 id；每条结果带 `authority: "advisory"` 与 `basis`；不接入 `resolve_context`/`ai.json`。
- Reason：与现有 `retrieve_lessons`（`engine/lessons/__init__.py:290-353`）语义一致、可预测、可测试；无第三方依赖；“建议性”与“强制上下文”物理分离，避免知识被当作规范注入。
- Alternatives：复用 `resolve_context` 作为知识入口（否决：`ai.json` 是强制加载索引，混入用户知识会改变上下文契约与字节预算）；向量/语义检索（否决：Core 零依赖、非确定性、不可测试）；直接注入到 `SKILL.md`/Skill 资源（否决：违反 Core 唯一源与信任边界）。
- Consequences：检索依赖用户写标签与 `paths` 前缀，召回有限；`excerpt` 有界避免上下文膨胀。
- Owner：`engine/knowledge`。

### D5: preflight 证据非阻塞，不新增门禁/归档要求

- Choice：`knowledge.preflight` 写 `openspec/changes/<change_id>/knowledge-preflight.json`（`authority: advisory`），与 lessons 的 `lesson-preflight.json` 结构同构；知识库缺失、条目无效或无 preflight 记录一律不阻塞 `hek_project_check`、`hek_gates_run` 与 ARCHIVE。
- Reason：知识是建议层，不应变成合规负担或第二个 lessons 闭环；docs/standards 与 lifecycle 不新增 knowledge 校验点，符合“方法论检查清单不新增状态机/门禁”的约束。
- Alternatives：像 lessons closure 一样在 ARCHIVE 强制要求 lesson-candidate/decision（否决：知识是可选沉淀，不应强制）；把知识检索并入 `hek_gates_run`（否决：污染确定性门禁）。
- Consequences：preflight 可能被跳过，但 Skill 引导与证据可见性足够；后续若需要强化，可另行在 workflow profile 中 opt-in。
- Owner：`engine/knowledge`、`engine/lifecycle/checks.py`（不变）。

### D6: 通道取舍：MCP 5 工具 + API 5 方法 + CLI 只读；Desktop 后续变更

- Choice：MCP/API 提供完整读写与 preflight；CLI 只读（`list/search/read/preflight`）；Desktop 页面不在本次范围。
- Reason：Agent 是主要写入方（需要 confirm 门控），用户可直接编辑文件或经 CLI 只读检查；Desktop 页面涉及 PySide6 页面/组件/i18n/交互，属于独立 RADIR 变更，保持本次变更聚焦且可独立验证。
- Alternatives：本次同时做 Desktop 知识库页面（否决：范围膨胀、需 Fullstack 契约与离屏测试）；不提供 CLI（否决：用户/脚本做只读检查不便）；提供 CLI 写入（否决：与 MCP 重复的写路径，增加确认语义面）。
- Consequences：用户初期通过编辑器或 Agent（确认后）管理知识；Desktop 体验由后续 `add-knowledge-desktop` 类变更补齐。
- Owner：`mcp/tools.py`、`api/server.py`、`cli/main.py`。

### D7: Skill 集成通过新增 reference 与 manifest capability，不改变生命周期

- Choice：新增 `references/knowledge-base.md`，在 `SKILL.md` Explore 步骤（第 4 条附近）并列 `hek_knowledge_preflight` 与 advisory 边界说明；`manifest.yaml` 增加 `knowledge-base` capability、版本 `2.2.6 → 2.3.0`；`SKILL_REQUIRED_FILES` 加入该 reference。
- Reason：Skill 文本由 Core 经 MCP 自动提供，升级 Core 即生效、无需写项目文件；沿用现有 reference/manifest 机制保证 Skill 审计与资产完整性检查可用。
- Alternatives：把知识库说明写进 `references/lesson-memory.md`（否决：概念边界混淆）；新建独立平台 Skill（否决：违反 `engineering-skill-hosting` 单一 Skill 职责）；不改 Skill 仅靠工具描述（否决：Agent 不会在 Explore 主动检索，且缺少 advisory 边界约束）。
- Consequences：`SKILL.md` 与 reference 需保持中英文术语一致（现有资产为英文，reference 用英文撰写与现有文件风格一致）；资产完整性测试需同步。
- Owner：`assets/engineering/**`、`engine/onboarding/engineering_skill.py`。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| 条目解析/校验/路径安全/检索/状态机/preflight | unit | `python -m unittest hek-core/tests/unit/test_knowledge.py -v` | 全部通过；覆盖非法条目跳过、symlink、路径穿越、覆盖确认、激活确认、迁移拒绝、global 只读、排序与 limit、no_match |
| MCP 工具表面与 confirm 门控 | unit | `python -m unittest hek-core/tests/unit/test_mcp.py -v` | `tools/list` 含 5 个 `hek_knowledge_*`；未确认返回 `knowledge.confirm-required` |
| API/CLI 通道一致 | unit | `python -m unittest hek-core/tests/unit/test_api.py hek-core/tests/unit/test_cli.py -v` | 方法已注册、参数错误 fail-closed、CLI 只读子命令可用 |
| Agent 直写知识文件被阻断 | unit | `python -m unittest hek-core/tests/unit/test_agent_hooks.py -v` | PreToolUse 对 `.hek/knowledge/*.md` 返回阻塞与 `governance.control-path-protected` |
| 诊断码登记 | unit | `python -m unittest hek-core/tests/unit/test_contracts.py -v` | `knowledge.*` 均在目录中且有 level/message/remedy |
| Skill 资产完整与 MCP 读取 | unit | `python -m unittest hek-core/tests/unit/test_mcp.py hek-core/tests/unit/test_agent_state.py -v` | `hek_skill_read(path="references/knowledge-base.md")` 返回 ok；manifest `knowledge-base`、版本 `2.3.0` |
| 不破坏既有行为 | unit | `python -m unittest discover -s hek-core/tests -t hek-core -v` | 全量通过 |
| 语法正确 | build | `python -m compileall -q hek-core/src/hek_core` | 退出码 0 |
| 工件结构 | contract | `openspec validate add-knowledge-base --strict --no-interactive` | valid |
| 版本一致性 | unit | `python scripts/bump_version.py --show && python -m unittest hek-core/tests/unit/test_versioning.py -v` | Core 递增一个 patch，Desktop 不变；测试通过 |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | 知识正文含提示注入文本，被 Agent 当作指令 | 持久化指令注入、越权操作 | 结果强制 `authority: advisory` + excerpt 截断；Skill/reference 明确不得执行正文指令、冲突时以规范层为准；激活需 `confirm`；hook 阻断 Agent 直写 active 文件 | no |
| R2 | hook 仅约束安装了 Claude Code hook 的运行时，其他平台 Agent 可绕过工具直写 `status: active` | 保护不完全 | 在 `docs/threat-model.md` 残余风险中如实记录（与 T10 一致）；其余平台依赖 Skill 约定；工具写入仍走 draft 门控 | no |
| R3 | 用户手工编辑 frontmatter 写错（缺 title/非法 kind/paths 越界）导致条目不可用 | 条目被跳过、用户困惑 | 跳过 + `knowledge.invalid` warning 诊断给出 remedy；`hek knowledge list --all` 可查看全部与诊断 | no |
| R4 | 检索仅子串/前缀匹配，召回有限；全局知识同名冲突 | 命中不足或覆盖 | 文档说明标签与 paths 写法；项目覆盖全局规则明确且有 `scope` 显式读取；后续可扩展 | no |
| R5 | 全局知识库位于 `~/.hek-desktop/knowledge/`，与 guides/backups 同目录，可能被误清理 | 用户知识丢失 | 在指南与文档说明该目录为持久用户数据；确认 uninstall/ensure_guide 不清理 `knowledge/`；测试覆盖保留行为 | no |
| R6 | 后续 Desktop 知识库页面需要全局写、编辑、i18n 与服务层改动 | 需要第二个 Fullstack 变更 | 本变更保持通道稳定（API 方法已就绪），Desktop 变更可直接复用 `knowledge.*` API | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [x] C1 Confirm the recommended architecture and component boundaries in D1（独立 `engine/knowledge` 模块与三层隔离：方法论规范层 / 知识建议层 / lessons 经验层）.
- [x] C2 Confirm interface, data, compatibility, and migration choices in D2/D3（Markdown+frontmatter 存储位置、条目字段、draft+confirm 状态机、全局只读、`.hek/knowledge/**` 受保护路径、检索语义与 `knowledge-preflight.json` 结构）.
- [x] C3 Confirm delivery, rollback, verification, and accepted residual risks in D4/D5/D6/D7（不新增门禁、MCP/API/CLI 范围、Desktop 后续变更、R1–R3 残余风险接受）.
- [x] C4 Resolve every item marked as blocking in Risks and Open Questions（当前无阻塞项）.
