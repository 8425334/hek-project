# HEK Skill 包（skill-pack.v1）

Skill 包是 HEK 的声明式扩展单元：`SKILL.md` 说明 + 可选参考文档 + 声明的 Python 脚本 + 可选辅助操作。内置 `engineering`（兼容保留）与 `workspace-actions`（原三个辅助操作）以及外部导入的 Skill 共用同一套目录与 MCP 托管机制；**不会**把导入包复制到 `.claude/skills` 等 Agent Skill root，也不在 Desktop 进程内加载包代码。

## 包结构

```text
internal-troubleshoot/
├── manifest.yaml
├── SKILL.md
├── references/runbook.md
└── scripts/query_db.py
```

- `manifest.yaml` 与 `SKILL.md` 必需；`SKILL.md` 必须以 YAML frontmatter 开头，声明 `name`（与 manifest 一致）与 `description`。
- 允许文件类型：`.md`、`.yaml`、`.yml`、`.json`、`.txt`、`.py`；禁止符号链接、`.env*` / `secrets/` 凭据文件、二进制文件。
- 限制：总大小 ≤ 2 MiB，文件数 ≤ 200，单文件 ≤ 512 KiB，单个路径 ≤ 200 字符。
- Skill 名：`^[a-z0-9][a-z0-9-]{0,63}$`；保留名：内置名（`engineering`、`skills-creator`、`workspace-actions` 等）与 `openspec-*`。
- 可选 `safety.yaml`（`skill-safety.v1`）声明 test/production 等环境的安全策略、动作/脚本环境绑定和按环境隔离的 `env_required` 变量名；没有 `safety.yaml` 的旧包继续按原行为运行。

## manifest.yaml

```yaml
schema_version: 1
name: internal-troubleshoot
version: 1.0.0
description: 公司内部问题排查（数据库 + 线上日志）
entry: SKILL.md
scripts:
  - id: query_db
    path: scripts/query_db.py
    runtime: python
    description: Query internal database (read-only)
    args_schema:
      type: object
      properties:
        env: { type: string, enum: [test, prod] }
        sql: { type: string }
      required: [env, sql]
      additionalProperties: false
    timeout_seconds: 30
    risk: read
    env_required: [TROUBLE_DB_DSN]
  - id: query_logs
    path: scripts/query_logs.py
    runtime: python
    args_schema:
      type: object
      properties:
        service: { type: string }
        keyword: { type: string }
      required: [service, keyword]
    timeout_seconds: 30
    risk: read
    env_required: [TROUBLE_LOG_API_URL, TROUBLE_LOG_API_TOKEN]
actions:
  - id: investigate
    kind: prompt
    labels:
      title:
        en: Troubleshoot
        zh-CN: 问题排查
      description:
        en: Investigate with DB and log queries
        zh-CN: 用数据库与线上日志定位问题
    icon: bug_report
    order: 30
    prompt:
      en: "Investigate {project_name} with the internal-troubleshoot Skill: read the Skill first, then run query_db / query_logs as needed. {input}"
      zh-CN: "请使用 internal-troubleshoot 技能排查 {project_name}：先阅读技能说明，再按需调用 query_db / query_logs。{input}"
    reference: references/runbook.md
```

字段说明：

- `scripts[]`：`id`（`^[a-z][a-z0-9_]{0,31}$`）、`path`（`scripts/<name>.py`）、`runtime`（v1 仅 `python`）、`description`、`args_schema`（HEK 依赖无关 JSON Schema 子集：`type/required/properties/additionalProperties/enum/const/items/minItems/maxItems/pattern/minimum/maximum/minLength/maxLength`，根 `type: object`）、`timeout_seconds`（1–300，默认 60）、`risk`（`read` 或 `write`，默认 `read`）、`env_required`（只写环境变量名，禁止写值）。
- `actions[]`：`id`（`^[a-z][a-z0-9_-]{0,47}$`）、`kind`（v1 仅 `prompt`，其他值在校验期以 `skill.action-kind-unsupported` 拒绝）、`labels.title` / `labels.description`（多语言映射，回退顺序：当前 locale → 主语言前缀 → `en` → 首项）、`icon`（Material 图标名；未知图标回退默认图标）、`order`（0–1000，升序排列）、`prompt`（多语言映射，支持变量 `{input}`、`{project}`、`{project_name}`、`{root}`、`{workspace}`、`{language}`；未知变量在导入校验期拒绝）、`reference`（可选 `references/<name>.md`）、`when`（可选条件，首期支持 `project_markers`、`agent`、`language`；同一 `when` 内多个键为 AND，列表内为 OR）。
- 内置 Skill（仅 Core assets）额外支持 `title_i18n_key` / `description_i18n_key` / `prompt: {i18n_key: ...}`，外部包使用内联多语言映射。
- 动作完整 id 为 `<skill_name>.<action_id>`，例如 `internal-troubleshoot.investigate`、`workspace-actions.code_analysis`。

## 脚本协议

1. HEK Core Runner 用 Core 的 Python 解释器（`sys.executable`，可用 `HEK_PYTHON` 覆盖）启动脚本，**不经过 shell**：
   `python <abs script path> <temp args json path>`
2. 脚本从 `sys.argv[1]` 读取 JSON 参数对象（已按 `args_schema` 校验）；stdout 输出结果，stderr 输出错误信息；退出码 0 表示成功，非 0 由 Core 映射为 `skill.script-failed`。
3. 工作目录固定为项目根；超时由 `timeout_seconds` 控制，超时终止进程并返回 `skill.timeout`。
4. 环境变量仅包含基础变量（`PATH`、`HOME`/`USERPROFILE`、`TMP`/`TEMP`、`LANG` 等）与 `env_required` 声明的变量；**不会**传入 `HEK_DESKTOP_SESSION_ID/TOKEN`、`HEK_GLOBAL_DIR` 或其他未声明变量。
5. `env_required` 的值优先读取宿主环境变量，缺失时读取 `<HEK_GLOBAL_DIR>/secrets/<skill>.env`（简单 `KEY=VALUE` 行，不支持 shell 展开）；仍缺失则在启动前返回 `skill.env-missing`（只列出变量名）。Desktop **设置 → 技能与扩展** 会在 Skill 卡片中按环境列出所需变量（`env_groups`），提供掩码输入框和“保存变量”按钮，低代码地写入该全局 `secrets/<skill>.env` 文件（不回显已保存值，保留其他键与注释，支持按 Skill/环境更新；非法变量名、多行值、过长值或符号链接路径返回 `skill.env-invalid`）。
6. stdout/stderr 每流最多 65536 字符（超出追加 `[output truncated]` 且 `truncated: true`）；输出会使用注入的凭据值与常见密钥模式脱敏（`redacted: true`）。
7. 绝不把凭据写进包、manifest 或日志；不要在 Skill 中放 `.env` 文件。

## 写风险脚本审批（risk: write）

1. Agent 首次调用 `hek_skill_run(skill, script, arguments, path)`：Core 校验参数与环境后创建绑定当前 Desktop 会话的 `user.prompt` confirm 请求，返回 `status: pending` 数据（`request_id`、`requires_approval: true`、`poll: hek_desktop_request_status`）；此时脚本未执行。
2. Desktop 在聊天中输入问题卡片供用户确认或取消；Agent 轮询 `hek_desktop_request_status` 查看结果。
3. 用户确认后，Agent 使用相同参数并带 `approval_request_id` 再次调用 `hek_skill_run`：Core 校验请求为 `answered` + `confirmed: true`、会话/项目/Skill/脚本/参数指纹一致且审批未被消费，然后**仅执行一次**并标记消费。
4. 用户拒绝/取消/超时 → `skill.denied` 并记录 `run-denied`；审批缺失、不匹配、跨会话、已消费 → `skill.approval-invalid`。
5. 手动 CLI 等没有有效 Desktop 会话的环境调用 write 脚本直接返回 `desktop.channel-unavailable`（fail-closed）；`risk: read` 脚本不要求 Desktop 会话。

## 目录、状态与作用域

- 全局：`<HEK_GLOBAL_DIR>/plugins/skills/<name>/`（默认 `~/.hek-desktop/plugins/skills/`），状态 `<HEK_GLOBAL_DIR>/v2/skills.json`。
- 项目：`<project>/.hek/plugins/skills/<name>/`，状态 `<project>/.hek/skills.yaml`；优先级 project > global > builtin。
- 启用状态/动作停用：`disabled_actions` 记录限定动作 id（如 `workspace-actions.code_analysis`）；内置 Skill 不可整包禁用或移除，但其动作可单独停用；导入 Skill 可整包启用/禁用（更新保留原状态）。
- 加载时重算文件 digest 并与状态记录比对；篡改（`skill.digest-mismatch`）或无状态记录（`skill.state-missing`）的包会被排除并给出诊断，不影响其他 Skill。
- 所有导入/更新/启用/停用/移除都走 `Plan → Confirm → Apply → Receipt`：计划绑定目标快照，apply 需 `confirm=true`，备份旧版本，失败回滚并写回执；首次导入默认启用。

## 导入与管理

- Desktop：设置 → **技能与扩展**：查看内置/全局/项目 Skill、脚本、`risk`、`env_required`、贡献的动作与缺失环境变量警告；卡片内按环境提供环境变量低代码配置（掩码输入 + 保存，写入全局 `secrets/<skill>.env`）；**创建技能** 入口（全局/项目作用域，默认当前项目）进入工作台对话的 `skills-creator.create_skill` tag 流程；导入 zip 或文件夹 → 预览计划（文件、脚本、动作、冲突、旧版本）→ 确认应用 → 自动刷新聊天输入框 `+` 技能选择器；支持启停、动作开关与移除确认；无需重启。
- CLI：`hek skills list|import|apply|enable|disable|remove`（见 `hek skills --help`；`import/remove/enable/disable` 默认只生成计划，`--confirm` 或后续 `hek skills apply --plan-id ... --confirm` 才应用）。
- API：`skill.catalog`、`skill.import.plan/apply`、`skill.set-enabled.plan/apply`、`skill.remove.plan/apply`、`skill.draft.validate`、`skill.create.plan/apply`。
- MCP：`hek_skill_list`、`hek_skill_read(skill, path, project_root?)`、`hek_skill_run(...)`、`hek_skill_propose(scope, project_root?, files, summary?, conversation_id?)`；资源 `hek://skill/<name>` 与 `hek://skill/<name>/<relative>`（`hek://skill/engineering` 保持兼容）。

## 安全策略（safety.yaml / skill-safety.v1）

包内可选 `safety.yaml` 与 `manifest.yaml` 一起校验、进入 digest 与备份；无该文件的既有 `skill-pack.v1` 包行为不变。结构：

```yaml
schema_version: 1
environments:
  test:
    level: test
    read_only: true
    requires_approval: false
    allowed_operations: [select, explain]
    forbidden_operations: [insert, update, delete, drop, alter, truncate, restart, kill, shell_write]
    limits: {timeout_seconds: 60, max_rows: 500, max_time_range_minutes: 120, max_output_chars: 32000, max_concurrency: 1}
  prod:
    level: production
    read_only: true
    requires_approval: true
    allowed_operations: [select, explain, show_status]
    forbidden_operations: [insert, update, delete, drop, alter, truncate, restart, kill, shell_write, shell]
    limits: {timeout_seconds: 15, max_rows: 100, max_time_range_minutes: 15, max_output_chars: 16000, max_concurrency: 1}
    target_requirements: [read_only_credentials]
actions:
  - id: triage_database
    environments: [test, prod]
    risk: read
scripts:
  - id: query_db_checks
    environments: [test, prod]
    env_required:
      test: [OPS_TEST_DB_DSN]
      prod: [OPS_PROD_DB_DSN]
```

- 未知字段、悬空 action/script id、非法环境 id、非法 limits 或重复条目以 `skill.safety-invalid` 拒绝；`production` 级别必须 `read_only: true`、`requires_approval: true`、forbidden 覆盖写/DDL/DML/restart/kill/shell 且声明全部限制。
- 运行时（`hek_skill_run` / runner）对带 `safety.yaml` 的 Skill 强制在参数中传 `env`（如 `arguments={"env": "prod", "check": "slow_queries"}`）：未知/缺失环境返回 `skill.environment-invalid`；未绑定或不允许的脚本/环境返回 `skill.safety-denied`；只读环境拒绝 `risk: write`；需审批环境复用两段式 `user.prompt` 审批并绑定 skill/script/digest/env/args/session 且单次消费；只解析并注入选中环境的 `env_required` 变量，不跨环境泄露；生效超时取脚本声明与策略上限较小值，输出上限同样取较小值并继续脱敏/截断；审计记录 `environment` 与策略结果（无明文/凭据）。
- 静态安全扫描仅检查文本/规则，不导入或执行草案脚本：生产绑定脚本含 DDL/DML 写语句、restart/kill、破坏性删除、shell/未声明子进程执行、或生产参数接受未受限 SQL/shell 字符串（应为 enum/const/pattern 固定检查项）时返回带文件/行/pattern 的 `skill.static-risk`。

## Skills Creator（内置引导 Skill 与草案事务）

- 内置 `skills-creator`（`hek-core/assets/skills/skills-creator/`，贡献动作 `skills-creator.create_skill`）在 `+` 操作栏 Skills 分类与设置页 **创建技能** 入口出现；`SKILL.md`/references 强制先澄清场景、环境、资源、禁止操作、凭据变量名、输出与审批限制，再提交草案，绝不直接写 Skill 目录。
- Agent 调用 `hek_skill_propose(scope, project_root?, files, summary?, conversation_id?)`：Core 校验结构/安全策略/静态风险，保存受控草案到 `<HEK_GLOBAL_DIR>/v2/skill-drafts/<draft_id>.json`（0600、数量/大小上限、不写项目仓库或目标 Skill 目录），并创建会话绑定的 `skill.create` Desktop 待确认请求；无有效 Desktop 会话返回 `desktop.channel-unavailable` 且不写请求/文件。
- Desktop 轮询会话绑定 `skill.create` 请求并渲染 `skill_draft` 卡片：名称/版本/作用域/描述、环境安全矩阵、动作、脚本 `risk` 与按环境变量名、诊断、可展开文件列表与只读预览，以及 **安装技能 / 继续修改 / 取消**。点击安装通过 `skill.create.plan`（重校验、同名冲突阻断、快照绑定计划、零目标写入）与 `skill.create.apply(confirm=true)`（备份、原子写入、状态/digest、回执、失败回滚、草案标记已安装、请求 approved）执行；成功后刷新设置页列表与 `+` 动作目录。取消/继续修改会取消 pending 请求并标记草案 cancelled，过期/跨会话/重复 apply 被拒（`skill.draft-not-found`/`skill.approval-invalid`/`plan.changed`）。MVP 不覆盖同名已有 Skill（返回 `skill.name-conflict`）。
- `skill.draft.validate` 仅校验并返回摘要/安全矩阵；`skill.create.plan/apply` 使用与 `skill.import` 一致的 `api-envelope.v1` 与确认规则。静态检查与生产策略是纵深防线，不宣称 OS 级沙箱，生产仍必须使用只读凭据与最小权限账号。

## Skill 提案信任与一次性确认（skill-risk.v1）

- 校验/提案返回结构化 `skill-risk.v1`（`contracts/schemas/skill-risk.v1.json`）：`content_digest`、`source_type`、文件/脚本数量、`script_risks`、外部引用/依赖下载命令标记、`requires_environment_variables`、`declared_environment_keys`、`environment_groups`、`production_governed`、`static_risk_count`、`requires_explicit_approval`、`warnings`；不含凭据值或完整文件内容，不执行脚本。
- 草案保存 `approval_reference`（随机引用）、`content_digest`、`risk_summary`、`expires_at`；`hek_skill_propose` 同步写入会话绑定 `skill.create` 请求/响应。`skill.create.plan/apply` 必须校验同 session/scope/root/draft/content_digest/approval_reference，且 apply 单次消费；`approval_reference` 不匹配/缺失、内容变化、过期、重复 apply、跨会话均 fail-closed（`skill.approval-invalid`/`skill.draft-not-found`/`plan.changed`）。
- 同 session/scope/name 的新提案会取消旧 pending 请求并取消旧草案，旧引用不可安装；过期请求转为 `expired` 并取消草案，`decided_by`/result 来源不会伪造用户批准。
- 高风险/生产治理/脚本/更新草案必须由 Desktop `skill_draft` 卡片明确点击确认；通用 `user.prompt`、默认值、超时、取消/拒绝、系统事件不能授权受保护 Skill 安装。MCP/API/Desktop 的卡片/计划/回执/审计展示引用、摘要与风险分类，不泄露明文。
- 旧 `skill.create` 请求缺少新字段时按原有会话/草案/计划校验兼容；旧 `skill-pack.v1`/导入/启停/移除与 `hek_skill_list/read/run` 不变。

## Skill 凭据绑定与状态（skill-credential-bindings.v1）

- 绑定元数据保存在 `<HEK_GLOBAL_DIR>/v2/skill-credentials.json`（`0600`、原子写；schema `contracts/schemas/skill-credential-bindings.v1.json`），记录每个 Skill 的 `environment`/`env_key`/`credential_key`/`status(active|disabled)`/时间戳/`last_used_at`，不保存值。值仍在 `<HEK_GLOBAL_DIR>/secrets/<skill>.env`（`KEY=VALUE`，原子写、`0600`、拒绝符号链接）；旧 `.env` 无元数据时自动推导 active 通配绑定（`credential_key = env_key`）保持兼容。
- `catalog.list_skills` 暴露 `env_groups`、`env_status`（每环境每 key 的 `configured|missing|disabled|conflict|invalid`）、`env_bindings`（脱敏）和 `missing_env`（所有非 configured 的 key）。所有 Core API/MCP/Desktop/审计/诊断响应不包含任何 Secret 值或文件内容。
- `save_skill_env` 支持旧式扁平 `{ENV_KEY: value}`（兼容，空值移除）和结构化 patch：`set`（list/dict，条目可带 `environment`/`env_key`/`credential_key`/`value`）、`remove`、`disable`、`enable`；保留未提交的 key/值/注释，写入失败回滚到旧值/旧绑定；非法名称/多行/超长值/符号链接返回 `skill.env-invalid`。
- 运行时按选中环境解析绑定：宿主进程环境变量（按 `env_key`）优先，其后按 `credential_key` 读取全局值文件；`missing/disabled/conflict/invalid` 在 spawn 与创建审批前返回 `skill.env-missing`/`skill.credential-disabled`/`skill.credential-conflict`/`skill.credential-invalid`；只注入选中环境变量，不跨环境泄露；成功执行更新对应绑定 `last_used_at` 并审计（无明文）。

## 已有 Skill 更新事务（revision + diff + edit/replace）

- `catalog` 暴露每 Skill 的 `revision`（`sha256:...`，基于名称/描述/版本/入口与文件 path+content sha256，排除 enabled/disabled_actions）；更新必须显式调用 `skill.update.plan/apply` 或 API 同名方法并提供当前 `base_revision` 与 `mode: edit|replace`。缺/错 revision 返回 `skill.revision-invalid`/`skill.update-conflict`；内置 Skill（`engineering`/`workspace-actions`/`skills-creator` 等）返回 `skill.builtin-readonly`；无文件变化返回 `skill.update-unchanged`。
- 更新计划重跑 `skill-pack.v1`/`safety.yaml`/静态安全检查，返回 `base_revision`/`new_revision`/`changes {added, modified, deleted, unchanged_count}`、文件结构/安全与 `skill-risk.v1`（`source_type: update`）及 `plan_id`，零目标写入；`edit` 只更新 `SKILL.md` 正文/frontmatter description 及 manifest description/version（保留 references/scripts/safety 与其他文件），`replace` 校验完整包并应用新增/修改/删除文件 diff。
- `skill.update.apply` 需 `confirm=true`，校验 plan 快照/当前 revision/操作锁并复用备份、原子写入、失败回滚、receipt 与 state 更新，保留 enabled/disabled_actions；更新成功后 `skills_changed` 刷新列表与 `+` 动作。默认 `skill.create` 对同名 Skill 仍返回 `skill.name-conflict`，不隐式更新；MCP 不提供绕过 Desktop 的直接更新写入。

## 最小示例

```python
# scripts/query_db.py
import json
import os
import sys

args = json.loads(open(sys.argv[1], encoding="utf-8").read())
dsn = os.environ.get("TROUBLE_DB_DSN", "")
if not dsn:
    print("TROUBLE_DB_DSN is not configured", file=sys.stderr)
    raise SystemExit(2)
print(json.dumps({"ok": True, "env": args.get("env"), "sql": args.get("sql")}))
```

导入后，Agent 可在需要排查时调用：

```text
hek_skill_list(path="<project>")
hek_skill_read(skill="internal-troubleshoot", path="SKILL.md", project_root="<project>")
hek_skill_run(path="<project>", skill="internal-troubleshoot", script="query_db", arguments={"env": "prod", "sql": "select 1"})
```
