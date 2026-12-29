"""Localized gate titles, descriptions and purpose texts (zh-CN / en).

Gate manifests keep stable English metadata for Core; the Desktop renders the
user-facing description/purpose in the active UI language (Settings language).
"""

from __future__ import annotations

from typing import Any

from ...i18n import current_language, tr

_COMMON: dict[str, dict[str, str]] = {
    "common.design-review": {
        "zh_title": "实现就绪设计评审包",
        "zh_desc": "校验活跃变更 design.md 的必需章节、Mermaid 图、编号决策与开发者确认项。",
        "zh_purpose": "保证设计评审包可落地、可评审，避免空壳设计直接进入实现。",
        "en_desc": "Validates required design.md sections, Mermaid diagrams, numbered decisions and developer confirmation items for active changes.",
        "en_purpose": "Keeps design packets implementation-ready and reviewable so empty designs do not enter implementation.",
    },
    "common.sdd-quality": {
        "zh_title": "OpenSpec 工作区/变更结构质量",
        "zh_desc": "校验 OpenSpec 工作区配置、变更目录与 artifacts 结构是否完整。",
        "zh_purpose": "保证 SDD 流程产物结构一致，避免缺失或损坏的变更定义进入执行阶段。",
        "en_desc": "Validates the OpenSpec workspace config, change directories and artifact structure.",
        "en_purpose": "Keeps SDD artifacts structurally consistent so incomplete change definitions do not enter execution.",
    },
    "common.context-docs": {
        "zh_title": "上下文文档 ai.json/AI.md 有效性",
        "zh_desc": "检查 .hek/context/ai.json 与 AI.md 是否存在且格式有效。",
        "zh_purpose": "确保 Agent 加载的上下文入口完整、可解析。",
        "en_desc": "Checks that .hek/context/ai.json and AI.md exist and are valid.",
        "en_purpose": "Ensures the context entry loaded by agents is complete and parseable.",
    },
    "common.agent-policy": {
        "zh_title": "Agent 策略有效性与路径范围",
        "zh_desc": "校验 agent-policy.yaml 的格式、路径范围与仓库边界。",
        "zh_purpose": "防止 Agent 越界访问仓库外路径或使用无效策略。",
        "en_desc": "Validates agent-policy.yaml structure, path scope and repository boundaries.",
        "en_purpose": "Prevents agents from escaping repository scope or relying on invalid policy.",
    },
    "common.context-budget": {
        "zh_title": "上下文输入字节预算",
        "zh_desc": "检查上下文文件总字节数是否超过配置预算。",
        "zh_purpose": "控制 Agent 上下文体积，避免超长上下文降低稳定性。",
        "en_desc": "Checks whether total context input size exceeds the configured byte budget.",
        "en_purpose": "Keeps agent context bounded so oversized inputs do not degrade stability.",
    },
    "common.contract-pin": {
        "zh_title": "联邦契约版本/快照一致性",
        "zh_desc": "校验跨仓库共享契约的版本与快照引用是否一致。",
        "zh_purpose": "防止工作区多仓协作中的契约漂移与不兼容。",
        "en_desc": "Verifies federation contract versions and snapshot references stay consistent.",
        "en_purpose": "Prevents contract drift and incompatibility across repositories.",
    },
    "common.requirement-governance": {
        "zh_title": "需求治理与证据完整性",
        "zh_desc": "检查活跃变更的需求反思与执行证据是否完整一致。",
        "zh_purpose": "确保需求生命周期每个阶段都有可审计证据。",
        "en_desc": "Checks requirement reflection and execution evidence for active changes.",
        "en_purpose": "Ensures every lifecycle stage has auditable evidence.",
    },
    "common.secrets-scan": {
        "zh_title": "密钥与凭据扫描",
        "zh_desc": "扫描仓库中疑似密钥、令牌与凭据泄露。",
        "zh_purpose": "在提交前阻止敏感信息进入代码库。",
        "en_desc": "Scans the repository for potential secrets, tokens and credentials.",
        "en_purpose": "Stops sensitive data from entering the codebase.",
    },
}

_JAVA: dict[str, tuple[str, str, str, str, str]] = {
    "compile-build": ("Java 编译/构建", "编译并构建 Java 项目，确认可正常产出。", "尽早发现编译错误与依赖缺失，保证主流程可构建。", "Compiles and builds the Java project.", "Catches compilation and dependency errors early."),
    "unit-test": ("Java 单元测试", "运行 Java 单元测试套件。", "验证核心逻辑行为，防止回归。", "Runs the Java unit test suite.", "Verifies core behavior and prevents regressions."),
    "architecture-boundary": ("Java 架构分层边界检查", "校验分层依赖方向，禁止越层引用。", "维护分层架构，降低模块耦合。", "Checks layered dependency direction and forbids boundary crossings.", "Keeps layered architecture clean and decoupled."),
    "ddd-compliance": ("Java DDD 合规检查", "检查 DDD 分层、聚合与领域对象约定。", "保持领域模型与 DDD 结构一致。", "Checks DDD layers, aggregates and domain object conventions.", "Keeps the domain model aligned with DDD structure."),
    "java-documentation": ("Java 文档契约", "检查公共 API 与 Javadoc 文档要求。", "保证对外接口具备必要文档。", "Checks public API and Javadoc documentation requirements.", "Ensures public interfaces are documented."),
    "impl-size": ("Java 类/方法大小限制", "检查类与方法行数是否超过阈值。", "控制实现规模，提升可维护性。", "Checks class and method line-count thresholds.", "Controls implementation size and improves maintainability."),
    "parameter-limit": ("Java 方法参数数量限制", "检查方法参数数量是否超限。", "避免过长参数列表导致调用复杂。", "Checks method parameter-count limits.", "Avoids overly complex long parameter lists."),
    "magic-values": ("Java 魔法值检查", "检测硬编码数字/字符串魔法值。", "推动使用常量或枚举提升可读性。", "Detects hard-coded numeric/string magic values.", "Encourages constants and enums for readability."),
    "manual-object-mapping": ("Java 手写对象映射检查", "检测应使用映射器却手写对象转换的代码。", "减少重复且易错的字段映射逻辑。", "Detects manual object conversion where mappers should be used.", "Reduces repetitive and error-prone field mapping."),
    "mapper-inline-sql": ("Java Mapper 内联 SQL 检查", "检查 Mapper 接口/注解中是否内联 SQL。", "保持 SQL 可维护、可审计并与 XML 统一。", "Checks for inline SQL in mapper interfaces/annotations.", "Keeps SQL maintainable and auditable with XML."),
    "mapper-xml-parity": ("Java Mapper 接口/XML 一致性", "校验 Mapper 方法与 XML 语句一一对应。", "防止接口与 SQL 映射不一致导致运行期错误。", "Verifies mapper methods match XML statements.", "Prevents runtime errors from mapper/XML drift."),
    "permission-management": ("Java Controller 权限注解", "检查 Controller 接口是否声明权限注解。", "避免接口缺少权限控制导致越权。", "Checks controllers declare permission annotations.", "Prevents endpoints from missing access control."),
    "security-baseline": ("Java 安全基线", "检查危险 API、输入校验等常见安全基线规则。", "降低常见安全漏洞风险。", "Checks common Java security baseline rules.", "Reduces common security vulnerability risks."),
    "sql-updates": ("Java SQL 更新脚本规范", "检查数据库变更脚本命名、幂等与格式约定。", "保证数据库变更可追踪且可安全重复执行。", "Checks SQL update script naming, idempotency and format.", "Keeps database changes traceable and safely repeatable."),
    "test-coverage": ("Java 测试覆盖率", "检查单元测试覆盖率是否达到阈值。", "确保关键路径有足够的自动化测试覆盖。", "Checks unit test coverage against the threshold.", "Ensures critical paths have adequate automated coverage."),
    "debug-log-cleanup": ("Java 调试日志清理", "检测遗留的调试输出与临时日志。", "避免生产日志噪音与敏感信息泄露。", "Detects leftover debug output and temporary logs.", "Prevents production log noise and sensitive leakage."),
    "requirement-governance": ("Java 需求治理证据", "检查关联变更的需求治理与证据完整性。", "保证需求实现过程可追溯。", "Checks requirement governance evidence for associated changes.", "Keeps requirement implementation traceable."),
    "api-contract": ("Java API 契约一致性", "检查 Java API 与共享契约/接口定义是否一致。", "防止服务间接口契约漂移。", "Verifies Java APIs match shared contracts.", "Prevents contract drift between services."),
    "db-migration-safety": ("Java 数据库迁移安全", "检查迁移脚本的兼容性、回滚与破坏性操作风险。", "降低生产数据库变更风险。", "Checks migration scripts for compatibility, rollback and destructive risks.", "Reduces production database change risk."),
    "concurrency-check": ("Java 并发风险检查", "扫描共享状态、锁与线程使用等并发风险模式。", "提前发现潜在死锁与竞态问题。", "Scans shared state, locks and threading patterns for concurrency risks.", "Finds potential deadlocks and race conditions early."),
}

_PYTHON: dict[str, tuple[str, str, str, str, str]] = {
    "syntax-compile": ("Python 语法编译", "编译全部 Python 源文件检查语法。", "在测试前发现语法错误。", "Compiles all Python sources to check syntax.", "Catches syntax errors before tests run."),
    "lint-format": ("Python 代码规范/格式", "运行 ruff/flake8 等检查代码风格与潜在问题。", "统一代码风格并提前发现常见缺陷。", "Runs ruff/flake8 to check style and common issues.", "Enforces style and catches common defects."),
    "typecheck": ("Python 类型检查", "运行 mypy 等类型检查工具。", "尽早发现类型不一致问题。", "Runs mypy-style type checking.", "Finds type inconsistencies early."),
    "unit-test": ("Python 单元测试", "运行 pytest/unittest 测试套件。", "验证行为并防止回归。", "Runs the pytest/unittest suite.", "Verifies behavior and prevents regressions."),
    "test-coverage": ("Python 测试覆盖率", "检查测试覆盖率是否达到阈值。", "确保关键逻辑具备自动化测试覆盖。", "Checks test coverage against the threshold.", "Ensures key logic has automated coverage."),
    "architecture-boundary": ("Python 分层导入边界", "检查模块间导入依赖方向与分层边界。", "保持分层架构清晰，减少循环依赖。", "Checks module import direction and layer boundaries.", "Keeps layering clean and reduces cycles."),
    "magic-values": ("Python 魔法值检查", "检测硬编码魔法数字与字符串。", "提升代码可读性与可维护性。", "Detects hard-coded magic numbers and strings.", "Improves readability and maintainability."),
    "debug-log-cleanup": ("Python 调试日志清理", "检测 print、pdb 等调试残留。", "避免生产日志噪音与调试代码遗留。", "Detects leftover print, pdb and debug code.", "Avoids production noise and debug leftovers."),
    "security-baseline": ("Python 安全基线", "检查危险调用与常见不安全模式。", "降低常见安全漏洞风险。", "Checks dangerous calls and common insecure patterns.", "Reduces common security risks."),
    "api-contract": ("Python API 契约一致性", "检查 Python API 与共享契约定义一致。", "防止接口契约漂移。", "Verifies Python APIs match shared contracts.", "Prevents contract drift."),
    "db-migration-safety": ("Python 数据库迁移安全", "检查迁移脚本的兼容性与破坏性操作风险。", "降低数据库变更风险。", "Checks migration scripts for compatibility and destructive risks.", "Reduces database change risk."),
    "dependency-lock": ("Python 依赖锁一致性", "检查依赖声明与 lock 文件是否一致。", "保证可重复构建与依赖安全可控。", "Checks dependency declarations match the lock file.", "Ensures reproducible builds and controlled dependencies."),
    "packaging": ("Python 打包构建", "检查 Python 项目打包与构建配置有效性。", "确保项目可以正确打包发布。", "Checks Python packaging and build configuration.", "Ensures the project can be packaged correctly."),
    "documentation": ("Python 文档覆盖", "检查公共模块与函数文档覆盖情况。", "保证公共 API 具备基本文档说明。", "Checks documentation coverage for public modules and functions.", "Ensures public APIs are documented."),
}

_FRONTEND: dict[str, tuple[str, str, str, str, str]] = {
    "typecheck": ("{fw} 类型检查", "运行 {fw} 项目类型检查。", "在构建前发现类型错误。", "Runs {fw} type checking.", "Finds type errors before build."),
    "build": ("{fw} 构建", "执行 {fw} 项目生产构建。", "验证可打包性与构建期错误。", "Runs the {fw} production build.", "Validates bundling and build-time errors."),
    "lint": ("{fw} 代码检查", "运行 {fw} ESLint 等静态检查。", "提前发现代码质量问题。", "Runs {fw} linting such as ESLint.", "Catches code quality problems early."),
    "format": ("{fw} 格式检查", "检查 {fw} 源码格式规范。", "保持团队代码风格一致。", "Checks {fw} source formatting.", "Keeps code style consistent."),
    "unit-test": ("{fw} 单元测试", "运行 {fw} 单元测试套件。", "防止组件行为回归。", "Runs the {fw} unit tests.", "Prevents component behavior regressions."),
    "layer-discipline": ("{fw} 分层规范", "检查页面、组件、服务等分层依赖边界。", "保持前端分层清晰，避免跨层耦合。", "Checks page/component/service layer boundaries.", "Keeps frontend layering clear."),
    "component-size": ("{fw} 组件规模", "检查组件行数与 props 数量是否超限。", "避免组件过大难以维护。", "Checks component line and prop count limits.", "Keeps components small and maintainable."),
    "hooks-rules": ("React Hooks 规则", "检查 Hooks 调用是否符合规则。", "避免 Hooks 误用导致状态异常。", "Checks React Hooks usage rules.", "Prevents state bugs from hook misuse."),
    "controlled-components": ("Vue 受控组件规范", "检查组件 props/事件与双向绑定使用规范。", "统一组件数据流并保持可预测性。", "Checks Vue props/events and two-way binding conventions.", "Keeps component data flow predictable."),
    "state-patterns": ("React 状态模式", "检查状态管理与派生状态模式。", "减少不必要状态与状态同步问题。", "Checks React state and derived-state patterns.", "Reduces unnecessary state and sync issues."),
    "three-state": ("{fw} 加载/空/错误三态", "检查数据界面是否处理 loading/empty/error 三态。", "保证异常或空数据下仍有明确反馈。", "Checks loading/empty/error states for data views.", "Ensures clear feedback for empty or error states."),
    "accessibility": ("{fw} 可访问性", "检查 a11y 属性与可访问性要求。", "提升键盘与辅助技术可用性。", "Checks accessibility attributes and a11y requirements.", "Improves keyboard and assistive technology access."),
    "api-contract": ("{fw} API 契约对齐", "检查前端 API 类型与调用是否符合共享契约。", "避免前后端契约不一致导致运行期错误。", "Checks frontend API types and calls match shared contracts.", "Prevents runtime contract mismatches."),
    "route-check": ("{fw} 路由注册一致性", "检查路由配置与页面注册是否一致。", "避免页面无法访问或死路由。", "Checks route configuration matches registered pages.", "Avoids unreachable or dead routes."),
    "i18n-check": ("{fw} 国际化键检查", "检查 i18n 键使用与多语言文件是否一致。", "防止缺失翻译或硬编码文案。", "Checks i18n key usage and locale files.", "Prevents missing translations or hard-coded strings."),
    "bundle-budget": ("{fw} 包体积预算", "检查前端 bundle 体积是否超过预算。", "控制首屏性能与资源体积。", "Checks frontend bundle size against the budget.", "Controls first-load performance and asset size."),
    "debug-log-cleanup": ("{fw} 调试日志清理", "检测遗留 console.log/debugger 等调试代码。", "避免生产日志噪音。", "Detects leftover console.log/debugger calls.", "Avoids production log noise."),
    "security-baseline": ("{fw} 安全基线", "检查 XSS、危险 HTML 注入等常见前端安全问题。", "降低前端安全风险。", "Checks common frontend security issues such as XSS and unsafe HTML.", "Reduces frontend security risks."),
    "ssr-hydration": ("React SSR 水合检查", "扫描服务端渲染水合不一致的风险模式。", "减少 SSR 首屏水合错误。", "Scans for server-render hydration mismatch patterns.", "Reduces SSR hydration errors."),
}


def _build_lookup() -> dict[str, dict[str, str]]:
    lookup: dict[str, dict[str, str]] = {key: dict(value) for key, value in _COMMON.items()}
    for suffix, values in _JAVA.items():
        title, desc, purpose, en_desc, en_purpose = values
        lookup[f"backend.java.{suffix}"] = {
            "zh_title": title, "zh_desc": desc, "zh_purpose": purpose,
            "en_desc": en_desc, "en_purpose": en_purpose,
        }
    for suffix, values in _PYTHON.items():
        title, desc, purpose, en_desc, en_purpose = values
        lookup[f"backend.python.{suffix}"] = {
            "zh_title": title, "zh_desc": desc, "zh_purpose": purpose,
            "en_desc": en_desc, "en_purpose": en_purpose,
        }
    for framework, prefix in (("React", "frontend.react"), ("Vue", "frontend.vue")):
        for suffix, values in _FRONTEND.items():
            if suffix in ("hooks-rules", "state-patterns", "ssr-hydration") and framework != "React":
                continue
            if suffix == "controlled-components" and framework != "Vue":
                continue
            title, desc, purpose, en_desc, en_purpose = values
            lookup[f"{prefix}.{suffix}"] = {
                "zh_title": title.format(fw=framework),
                "zh_desc": desc.format(fw=framework),
                "zh_purpose": purpose.format(fw=framework),
                "en_desc": en_desc.format(fw=framework),
                "en_purpose": en_purpose.format(fw=framework),
            }
    return lookup


_LOOKUP = _build_lookup()


def gate_text(gate: dict[str, Any], language: str | None = None) -> dict[str, str]:
    """Return localized title/description/purpose for a gate manifest entry."""
    gate_id = str(gate.get("id") or "")
    lang = normalize_lang(language)
    entry = _LOOKUP.get(gate_id)
    fallback_title = str(gate.get("title") or gate_id)
    fallback_desc = str(gate.get("description") or fallback_title)
    if gate_id.startswith("custom."):
        command = str(gate.get("command") or "")
        pattern = str(gate.get("pattern") or "")
        detail = command or pattern
        if lang == "zh-CN":
            return {
                "title": fallback_title,
                "description": f"项目自定义命令门禁：{detail}" if detail else "项目自定义命令门禁",
                "purpose": "执行项目自定义检查命令，并按 hard_gate 设置提示或阻断门禁运行。",
            }
        return {
            "title": fallback_title,
            "description": f"Project custom command gate: {detail}" if detail else "Project custom command gate",
            "purpose": "Runs a project-defined check command and warns or blocks according to hard_gate.",
        }
    if lang == "zh-CN":
        if entry:
            return {"title": entry["zh_title"], "description": entry["zh_desc"], "purpose": entry["zh_purpose"]}
        return {"title": fallback_title, "description": fallback_desc, "purpose": fallback_desc}
    if entry:
        return {
            "title": fallback_title,
            "description": entry.get("en_desc") or fallback_desc,
            "purpose": entry.get("en_purpose") or fallback_desc,
        }
    return {"title": fallback_title, "description": fallback_desc, "purpose": fallback_desc}


def normalize_lang(language: str | None) -> str:
    value = language or current_language()
    return "zh-CN" if str(value).startswith("zh") else "en"


def all_localized_ids() -> set[str]:
    return set(_LOOKUP)


def gate_tooltip(gate: dict[str, Any], language: str | None = None) -> str:
    """Full hover tooltip: title, id, localized description and purpose."""
    text = gate_text(gate, language)
    gate_id = str(gate.get("id") or "")
    return (
        f"{text['title']}\n{gate_id}\n\n"
        f"{tr('gates.info.description')}: {text['description']}\n"
        f"{tr('gates.info.purpose')}: {text['purpose']}"
    )


__all__ = ["all_localized_ids", "gate_text", "gate_tooltip", "normalize_lang"]
