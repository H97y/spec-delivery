# spec-delivery

**[中文](README.md)** | [English](README.en.md)

> **集成 OpenSpec、Superpowers 与 grilling 的生产级工作流** —— 以 **Spec 作为唯一权威事实（Single Source of Truth）**，面向多 AI 编程 Agent（**Claude Code**、**Codex**、**Antigravity**），旨在成为稳定、可审计、可跨会话接续的生产级开发工具。

新交付默认使用**自动质量门禁**。Agent 按 OpenSpec 主规格推进规划、TDD、审查、验证和归档。A（**规划校验**）核验计划、范围与验收条件，B（**交付校验**）核验测试、审查、最终快照与冻结预览。两者是自动质量门禁，不是人工审批；命令中的 A/B 与状态值保持兼容。检查通过就继续处理用户要求的阶段，只有业务歧义、重要风险或确需用户决定时才在会话里提问。

- **无需配置审批入口**。Codex、Claude Code 和 Antigravity 复用同一控制器。默认流程无需 Swift、系统认证、手填依据、专有提问钩子、SSH 或额外服务。
- **升级**。旧实例及缺少模式字段的历史记录保留原独立审批规则。先用原版本完成在途交付，再预览并同步安装。新实例默认 `auto`，即使同项目有严格审批历史。需要人工审批时显式执行 `SD new ID --approval-mode strict`，创建后不可切换。
- **排障**。`SD next ID` 返回持有人、`approvalMode`、阶段和下一步。自动检查记录 `passed`，不生成用户批准凭据。失败或证据不足时按提示修复并重验，不接受会话文字放行。

> [!NOTE]
> **上游升级兼容性**：本工具不 fork 也不捆绑上游源码，而是通过版本校验与真实能力探测对接。
> - **小版本 / 正文更新**：同主版本内（OpenSpec `2.x` ≥ `2.4.2`、Superpowers `7.x` ≥ `7.1.0`）及 grilling 正文更新经 `SD doctor` 探测通过后自动放行，不打断在途变更（若规划指令变化，规划校验前会提示 `revise A` 核对）。
> - **跨主版本 / 破坏性变更**：OpenSpec 跨主版本或 CLI JSON 协议变化会安全暂停并提示适配；可选的 Superpowers / grilling 不兼容仅降级告警，不阻塞核心交付。升级上游后建议运行 `SD doctor` 复查（若上游新增技能名，重跑 `--sync` 同步防冲突规则）。

> 详细运维、隔离验收与回滚手册见 [MAINTENANCE.md](MAINTENANCE.md)。

## 解决的问题

| 痛点 | spec-delivery 的做法 |
| --- | --- |
| 跳过测试或用一句同意放行 | 自动检查重新核验快照、证据和覆盖。严格审批只能由用户在独立队列认证 |
| 跨会话、上下文压缩或切换客户端后丢失进度与批准 | 将状态、事件、快照、证据与审批引用持久化到 `~/.local/state/spec-delivery/`，新会话用 `SD next` 一键恢复并核对执行权 |
| 先改主规格、再在归档目录补写变更文件 | 创建时登记基线与受保护路径快照；B 前在隔离副本完成语义合并预览并冻结字节；B 后确定性落盘并用 `SD audit` 反查 Git 差异 |
| 上游工具编排冲突、或插件小版本升级打断在途变更 | `SD read` 按需加载方法正文并注入阶段约束；插件目录哈希仅记审计，通过 `SD doctor` 能力探测自动放行兼容更新 |

## 核心特性

- **单一状态引导入口（`SD next [ID]`）**：只读返回有界紧凑状态（实例、阶段、执行权归属、证据完整性统计、`nextCheck` 与可执行下一步命令），大量缺口用 `--details --offset --limit` 分页；支持无参数发现未完成 `ARCHIVING` 事务（附 `archivingOwners`），`queue` 经过 shell 安全引用并提供 `queueArgv`；`DRAFT` 阶段不提前吐出未登记模板。
- **按需受控方法读取与能力矩阵（`SD read` / `SD doctor`）**：`SD read --change` 与 `SD next` 共用实时阶段计算（漂移时明示未核实）；正文超过 16,000 字符时仅返回大小提醒、标题目录与按需参数（`--section` / `--offset` / `--limit` / `--full`）。`SD doctor` 输出 `planning`、`implement`、`sync`、`approval`、`archive` 五阶段 `capabilities` 矩阵。
- **可选独立审批队列（`skill/scripts/Approval.swift`）**：macOS 上由用户主动打开，使用 `LocalAuthentication` 逐次认证，待审项按时间倒序置顶；确认前后二次核对实际内容与工作区，支持稍后处理（重开）、拒绝、撤回未归档决定与崩溃接管。
- **无新增提交即可差异审查**：基于任务开始与登记基线的快照生成单任务和全变更差异包（`SD package`），无需为了审查工具强行创建中间 commit，也不删除 `.superpowers/sdd/` 证据。
- **测试与审查**。逐项登记实现和测试文件为 `--target`，任务声明 `- Verify:`。每项先用声明的命令复现 RED，再修改、重跑同一命令并完成其余必验项。自动模式的审查文件以 `Result: PASS` 或 `Result: BLOCKED` 开头，下一行起写实质依据。按规范或风险需要独立审查时用 `--mode sdd`。控制器核对记录与快照，审查者独立性和判断质量由执行方确认。
- **预检与确定性归档**：`SD preview` 在工作区内被 Git 忽略的隔离副本中完成主规格合并，`SD request B` 校验并冻结字节；`SD archive` 在工作树排他锁下先做归档后全仓严格预检与写前二次核验，只应用冻结的字节并支持中断恢复；零落盘事务经严格核验后可由 `SD revise` 安全退出，已落盘事务禁止重置。
- **受保护路径审计与钩子**：`SD audit` 从 Git 差异反查 `openspec/specs/` 与 `openspec/changes/` 并按收据核对主规格完整性（不误报普通业务或文档提交），支持 `--change`、`--since` 和 `--staged`（按索引核对本次归档涉及文件），可通过 `SD hook --install` 安装非覆盖式 `pre-commit` 钩子。
- **稳定仓库身份与跨历史审计（`SD relink`）**：在 Git 公共目录原子保存随机 `spec-delivery-id`（`0600`），所有 worktree 共用且不依赖易变的设备号/inode；检测独立 clone 混用、重复/损坏标记与并发竞争。针对旧版分裂的历史记录，提供只读预览 `SD relink` 与幂等应用 `SD relink --apply`（支持 `--from` 与 `--allow-moved`），在不改动任何原记录、快照或决定的前提下建立摘要固定的 `history-links.json` 供原生 `SD audit` 逐项复验。
- **多客户端统一托管与严格安装器**：`manage.py` 与 POSIX 兼容的 `install.sh` 维护共享技能入口 `~/.agents/skills/spec-delivery/` 及 Claude Code、Codex、Antigravity 的路由标记段，支持按需选择、预览零写入、独立 `--update-grilling`、带父目录边界校验与原子回滚的单项目挂载、严格参数校验及安全回滚。

## 上下文成本与模型注意力

更长的上下文窗口不等于能可靠遵循更多规则。spec-delivery 采用**短入口、按阶段读取、确定性程序校验**：全局路由只负责分流，`SKILL.md` 只说明入口和约束，详细参考按需读取；`SD next` 返回持久化阶段和下一步，`SD read` 按阶段加载原生方法，长正文先返回目录，证据及快照留在本地而非反复粘贴进提示词。不要求模型记住每条历史规则，也不靠延长提示词保证质量。

### 实测文本载荷

测量快照：本仓库 `b5ecaea`，OpenSpec 2.4.2、Superpowers 7.1.0 及当时安装的 grilling 正文（2026-12-29，macOS）。以下为实际 Unicode 字符数与 UTF-8 字节数，不是模型 token 数。

| 对比场景（示例，一次读取，不累计历史） | 字符 | 字节 | 相对全量正文基准减少（字节） |
| --- | ---: | ---: | ---: |
| 一次性加载基准：路由 + 入口 + 3 份参考 + 10 项上游方法正文 | 112,322 | 120,447 | — |
| 入口：440 B 路由 + 1,947 B SKILL.md | 1,175 | 2,387 | 98.0% |
| 规划示例：入口 + baseline.md + plan.md + `SD read grilling` | 6,725 | 11,807 | 90.2% |
| 实施示例：入口 + run.md + TDD、代码审查两个 `SD read` 输出 | 16,318 | 20,638 | 82.9% |

长方法的目录优先机制单独比较实际命令标准输出（同机运行 `SD read NAME` 和 `SD read NAME --full`）：

| 上游方法 | 完整输出（B） | 默认输出（B） | 减少 |
| --- | ---: | ---: | ---: |
| openspec-archive-change | 19,159 | 591 | 96.9% |
| superpowers:executing-plans | 20,042 | 934 | 95.3% |
| superpowers:subagent-driven-development | 20,181 | 1,043 | 94.8% |

**复现与边界**：统计 `manage.py` 的 `RULE`、`skill/SKILL.md`、`skill/references/*.md` 和 `SD path NAME` 对应的原生技能正文（去掉 YAML frontmatter，首尾 trim），以及 `SD read NAME | wc -c` / `SD read NAME --full | wc -c` 的输出。10 项上游方法为 openspec、openspec-archive-change、openspec-sync-specs、grilling 和 `skill/scripts/native.py` 的 6 项 `CORE` Superpowers 方法。默认长正文阈值为 16,000 字符，入口正文通过 ≤2,048 字节回归约束。文件版本、路径长度及所需方法会改变数值；全量基准是用于说明按需载荷的假设对照，不是其他 Agent 的默认消耗，也不是整次任务的 token 节省率。未计用户需求、系统提示、其他技能描述、代码、工具协议、日志及历史消息。不同模型分词器和客户端缓存策略不同，实际 token、累计开销、注意力和遵循率有待在同模型、同任务、同预算的 A/B 实验中测量。

设计动机可参考 [Lost in the Middle (TACL 2024)](https://aclanthology.org/2024.tacl-1.9/) 与 [Context Length Alone Hurts LLM Performance Despite Perfect Retrieval (Findings of EMNLP 2025)](https://aclanthology.org/2025.findings-emnlp.1264/)：长输入下相关信息的位置及输入长度可能影响任务表现。这些研究不直接证明 spec-delivery 的提升幅度；本工具用可审计的程序约束保证门禁不被轻易跳过，降低对模型长上下文记忆的依赖。

## 交付状态机与流程总览

### 默认模式：自动质量校验

实线为正常流转及阶段内修复重试，虚线为显式修订或事务恢复。A/B 为强制质量校验，不是人工审批。

```mermaid
flowchart TD
    NEW["未登记"] -->|"SD new"| DRAFT["DRAFT<br/>SD plan：规划产物"]
    DRAFT --> A{"规划校验 A<br/>SD request A"}
    A -->|"不通过：完善并重验"| DRAFT
    A -->|"通过"| IMPL["IMPLEMENTING<br/>当前任务：RED → 实现 → GREEN → 审查"]
    IMPL --> TASK{"任务证据与审查<br/>SD done"}
    TASK -->|"失败：修复、重测、重审"| IMPL
    TASK -->|"通过：还有任务"| IMPL
    TASK -->|"全部任务通过"| VERIFY["VERIFYING<br/>最终回归、审查、隔离预览"]
    VERIFY --> B{"交付校验 B<br/>SD request B"}
    B -->|"不通过：修复候选或补证据"| VERIFY
    B -->|"通过：冻结预览"| READY["READY_TO_ARCHIVE"]
    READY -->|"SD archive"| ARCH["ARCHIVING<br/>事务落盘"]
    ARCH -->|"完成"| DONE["ARCHIVED<br/>SD audit"]

    IMPL -.->|"规划或范围变化：revise A"| DRAFT
    VERIFY -.->|"规划或范围变化：revise A"| DRAFT
    READY -.->|"候选或预览变化：revise B"| VERIFY
    READY -.->|"规划或范围变化：revise A"| DRAFT
    ARCH -.->|"中断：核对事务并执行同一 archive"| ARCH
    ARCH -.->|"仅确认零落盘后：revise B"| VERIFY
```

### 失败处理与接续

| 场景 | 恢复策略 |
| --- | --- |
| A 前规划缺失或校验失败 | 完善产物、验收条件及范围，重跑 `SD request ID A`；未通过不得进入实施 |
| 任务或最终测试失败、超时、审查阻塞 | 当前阶段内诊断修复、重跑对应测试与审查；临时故障可重试，实际缺陷先修复。控制器阻断并提示下一步，Agent 主动重试，不盲目自动重跑 |
| 规划、规则、范围或验证声明变化 | `SD revise ID A` 回到 DRAFT，重新核验规划；当前实现保守地重置任务进度与有效证据引用，不表示丢弃工作树代码 |
| B 已通过后候选或预览变化 | `SD revise ID B` 保留 A 与已完成任务，回到 VERIFYING 重验最终证据和隔离预览；不能用于更改任务范围 |
| 归档中断 | `SD next ID` 核对事务后继续同一 `SD archive ID`；仅经核验零落盘事务可安全退出并修订；已有写入时不得重置 |
| 上下文压缩、客户端切换或会话中断 | `SD next ID` 读取持久状态及下一步；正常交接用 `SD release ID` → `SD claim ID`，失联则走独立接管认证；不得跳过已有校验 |
| 新业务歧义、重大风险或必要取舍 | 在会话内向用户提问；根据结论保持当前阶段或修订 A，不把用户回复当作跳过质量校验的凭据 |
| 已归档后需要继续修改 | 保留原归档和收据；行为不变的局部修复按项目规则验证，新增业务契约使用新变更，不重开已归档实例 |

### 可选严格模式（strict）

只有创建时显式选择 `--approval-mode strict` 的新实例及旧严格实例才使用独立审批。A/B 校验照常执行，通过校验后分别等待 `AWAITING_A`、`AWAITING_B` 的人类认证决定；A 获批进入实施，B 获批进入 `ACCEPTED` 后归档；拒绝、撤回未消费的决定或要求调整范围时按对应 A/B 修订重验。默认 auto 不经过这些等待状态，失联接管认证保持独立。

- **授权边界**：专用分支不自动授予 `git commit`、`merge`、`push`、部署或清理权限。
- **轻量例外**：只读问答、纯文档、纯样式、仅补测和不改变行为的低风险局部修改不启动交付流程，按项目规则直接验证。

## 外部依赖

本仓库**不包含**也不 fork 以下上游工具，运行时直接从你的本机环境读取，升级也通过各自原渠道完成。

### 1. 基础环境

| 依赖 | 要求 | 说明 |
| --- | --- | --- |
| **Python** | 3.9+ | 仅使用标准库，无额外 `pip` 依赖；入口脚本自动探测 `python3` → `python`（Windows 另支持 `py -3`） |
| **Git** | 常用现代版本 | 交付写操作须在专用分支（非 `main` / `master` / detached HEAD）上进行；Windows 建议通过 `.gitattributes` 将 `openspec/**` 固定为 LF |
| **独立审批端** | 按平台自动选择 | **macOS**：Swift（AppKit + `LocalAuthentication`）；**Linux 桌面**：`tkinter` + `pkexec`（polkit）；**Windows 桌面**：`tkinter` + Windows Hello（PowerShell WinRT）。仅严格审批及失联接管依赖认证端 |

### 多平台兼容说明

自动检查在三端共用同一实现。下表的认证后端仅用于严格审批和失联接管。全局路由保持不变。

| 平台 | 安装入口 | 文件锁 / 目录链接 / 权限 | 独立审批端 | 当前验证状态 |
| --- | --- | --- | --- | --- |
| **macOS** | `install.sh`（`sh`/`bash`/`zsh`） | `fcntl.flock` / 符号链接 / `uid + 0700` | `Approval.swift`（AppKit + `LocalAuthentication`） | 自动回归、`swiftc -typecheck`、`--check` 已通过；真实系统认证弹窗待桌面实测 |
| **Linux** | `install.sh`（`sh`/`bash`/`zsh`） | `fcntl.flock` / 符号链接 / `uid + 0700` | `approval_linux.py`（`tkinter` + `pkexec` polkit，需图形会话） | 后端探测与共享审批核心单测通过；真机 `polkit` 弹窗待实测 |
| **Windows（WSL2，推荐）** | `install.sh` | 同 Linux（完整 POSIX 环境） | 同 Linux（无图形会话时停在待审阶段） | 建议优先使用 WSL2 获得完整 POSIX 体验 |
| **Windows（原生）** | `install.ps1`（PowerShell 5.1+ / 7+） | `msvcrt.locking` / 无权限时回退 NTFS 目录联接 / 尽力收紧 `icacls` | `approval_windows.py`（`tkinter` + Windows Hello / `UserConsentVerifier`） | 后端探测与共享审批核心单测通过；`pwsh` 语法解析与真机认证/文件锁待实测 |

- **Python 解释器探测**：`install.sh`、`prepare_acceptance.sh` 与 `Approval.swift` 按 `python3` → `python` 自动回退并校验版本 `>= 3.9`；`install.ps1` 按 `py -3` → `python3` → `python` 探测。若本机只有 `python`（3.9+），手工执行本文档命令时将 `python3` 替换为 `python` 即可。
- **换行符提示（Windows）**：建议在目标项目 `.gitattributes` 中添加 `openspec/** text eol=lf`，避免 `core.autocrlf` 导致字节摘要校验差异。
- **Windows 运行时兼容**：统一显式使用 UTF-8 读写并注入 `PYTHONUTF8=1`；优先尊重非空 `HOME` 环境变量；通过 `shutil.which` 自动解析 npm `.cmd` / `.bat` shim（如 `openspec.cmd`）；Claude 全局入口在无软链权限时支持目录联接回退与回滚；`SD doctor` 实际探测 Windows Hello（`UserConsentVerifier`）可用性；带 `--timezone` 的测试在 Windows 下会附带 `timezoneWarning` ，自动模式请改用测试框架内可验证的时区断言，严格模式保留人工复核。
- **降级原则**。独立审批不可用时仅暂停依赖认证的操作。未安装可选同步方法时按 `SD preview` 返回的指令在隔离副本合并。

### 2. 上游技能与工具依赖

| 外部依赖 | 级别 | 兼容范围与来源 | 在工作流中的职责 |
| --- | --- | --- | --- |
| **OpenSpec** | **必需** | CLI `2.4.2+`（当前适配 2.x 同主版本）及原生 OpenSpec 技能（`openspec`、`openspec-sync-specs`、`openspec-archive-change` 等）；当前写入流程要求仓库内本地 `schema: spec-driven` | 主规格真相源、变更四件套、严格校验、产物规则与同步语义。升级后运行 `SD doctor` 核验模板与指令输出 |
| **Superpowers** | **可选** | `7.1.0+`（当前适配 7.x 同主版本，来自 Claude Code Marketplace 或 Codex 插件缓存） | 通过 `SD read superpowers:<技能名>` 按需复用 TDD、系统调试、代码审查、完成前验证等方法论正文。**未安装、跨主版本或缓存多份时自动降级为内置流程，不阻断主交付** |
| **grilling** | **可选** | 优先复用用户已安装版本；执行在线 `manage.py --sync` 时可按需从 `mattpocock/skills` 拉取到 `~/.local/share/spec-delivery/grilling/SKILL.md`（可用 `--update-grilling` 刷新） | A 前需求澄清与设计树访谈，结论沉淀进 `proposal.md` / `design.md`。**离线模式或未安装时自动退回内置简短澄清规则** |

### 三方工具分工边界

| 工具 | 负责 | 不负责（由 spec-delivery 与项目规则接管） |
| --- | --- | --- |
| **grilling** | 澄清未决业务取舍与关键约束 | 不另建独立访谈计划，不代替 OpenSpec 产物 |
| **OpenSpec** | 规格契约、增量校验、同步语义与模板 | 不直接决定审批授权，B 前只在隔离副本合并 |
| **Superpowers** | 按需提供 TDD / 调试 / 审查 / 验证方法 | 不接管分支、worktree、自动 commit、证据清理或 `finishing-a-development-branch` |

## 安装与多客户端配置

提供两种方式：**全局安装一次（推荐，所有项目通用）** 和 **单项目快捷挂载（免全局改配置）**。

### 方式一：按需选择客户端安装（推荐）

`./install.sh` **不会静默修改全部客户端**。在终端直接运行会弹出交互菜单，由你选择仅安装 Claude Code、Codex、Antigravity、多选、全部，或仅挂载到单个项目：

```bash
# 交互式选择目标 Agent（不会修改未选中的客户端）
./install.sh --offline

# 或非交互直接指定单个 / 多个客户端
./install.sh --clients codex --offline
./install.sh --clients claude,antigravity --offline
./install.sh --clients all --dry-run --offline   # 先预览，不落盘

# 检查本地部署与上游兼容性（--check 自动沿用上次选择的客户端）
python3 -B "$HOME/.local/share/spec-delivery/manage.py" --check --offline
python3 -I -B "$HOME/.agents/skills/spec-delivery/scripts/sd.py" doctor
```

### 方式二：单项目快捷挂载 / 直放 `skill/`

不想修改全局配置时，可将仓库内的 **`skill/` 子目录**（而非仓库根目录）挂载或复制到目标项目的 `skills/` 目录。`SKILL.md` 与 `references/run.md` 已采用相对技能目录定位脚本，脚本与 `Approval.swift` 也完全路径无关，放入后即可直接运行：

```bash
# 一键软链挂载到目标项目的 .agents/skills/spec-delivery 与 .claude/skills/spec-delivery
./install.sh --project /path/to/your-project
# 等价于：python3 -B manage.py --link-project /path/to/your-project
```

也可手动复制或软链：`ln -s /path/to/spec-delivery/skill /path/to/your-project/.agents/skills/spec-delivery`。

> 注意：`./install.sh --project` 会预检全部父目录与同名冲突；发现已有同名文件/目录、指向别处的软链或符号链接父目录时直接报错并回滚（不会跳过、覆盖或残留半成品）。在 Git 仓库根挂载时会自动在本地 `.git/info/exclude` 写入托管排除块（不修改 `.gitignore`）。

### 两种方式差异

| 维度 | 全局安装（推荐） | 单项目挂载 / 直放 `skill/` |
| --- | --- | --- |
| 覆盖范围 | 本机所有项目通用 | 仅当前目标项目 |
| 全局路由（`CLAUDE.md` / `AGENTS.md`） | 自动维护标记段 | 不修改 |
| 抑制原生 `openspec*` / `superpowers:*` 自动发现 | 自动维护（Claude / Codex） | 不修改（建议显式调用 `/spec-delivery` 或 `$spec-delivery`） |
| 私有 `grilling` 补拉与管理器 `--rollback` | 支持 | 不包含（仍可复用已安装的外部技能） |
| 状态与证据目录 | 统一位于 `~/.local/state/spec-delivery/` | 统一位于 `~/.local/state/spec-delivery/`（不污染项目仓库） |

### 常用管理参数

| 命令 | 作用 |
| --- | --- |
| `python3 -B manage.py --list` | 查看受管的客户端路由、原生资源、Superpowers 与不干预的用户技能 |
| `python3 -B manage.py --dry-run [--offline]` | 预览变更，不写入文件（支持与 `--link-project` / `--update-grilling` / `--clients` 组合） |
| `python3 -B manage.py --sync [--clients LIST] [--offline]` | 按所选客户端（`claude,codex,antigravity` 或 `all`）部署，未传时沿用上次选择；每次写入均生成私有备份 |
| `python3 -B manage.py --link-project PATH [--dry-run]` | 校验父级边界并原子将 `skill/` 软链挂载到单个目标项目（Git 仓根写入 `.git/info/exclude`，失败完整回滚，不改全局配置） |
| `python3 -B manage.py --check [--clients LIST] [--offline]` | 检查待同步差异与上游脚本兼容性 |
| `python3 -B manage.py --update-grilling [--dry-run]` | 仅更新管理器维护的私有 `grilling` 副本与备份（不修改客户端配置，不覆盖用户自有安装） |
| `python3 -B manage.py --rollback` | 按最新有效备份安全回滚（检测到手动修改、协议冲突或在途事务时停止） |

部署位置与客户端托管范围（支持 `CLAUDE_CONFIG_DIR` 与 `CODEX_HOME` 环境变量）：

- **共享技能入口**：`~/.agents/skills/spec-delivery/`
- **已部署管理器与源码包**：`~/.local/share/spec-delivery/`
- **Claude Code**：创建软链接 `~/.claude/skills/spec-delivery`，维护 `~/.claude/CLAUDE.md` 路由标记段与 `~/.claude/settings.json` 中的 `skillOverrides`（保留你原有的插件开关与 `off` 项）
- **Codex**：维护 `~/.codex/AGENTS.md` 路由标记段与 `~/.codex/config.toml` 托管块
- **Antigravity**：当 `~/.gemini/` 存在时，维护 `~/.gemini/AGENTS.md` 路由标记段

日常调用方式：

- **Codex**：`$spec-delivery`
- **Claude Code**：`/spec-delivery`
- **Antigravity / 自然语言**：“按交付流程处理……”

> 首次部署或更新上游插件后，建议在新会话中验证启动注入、Plan 模式、`/grill-me` 与技能自动发现行为。旧会话可重新读取最新版 `spec-delivery` 后启动新变更；已创建的实例保留原模式。

## 端到端工作流与命令速查

先定义兼容 `zsh`、`bash` 与 `sh` 的 shell 函数（避免将含空格的命令串直接放进变量）：

```sh
# 全局安装
SD() {
  python3 -I -B "$HOME/.agents/skills/spec-delivery/scripts/sd.py" "$@"
}
# 单项目挂载时改为：
# SD() { python3 -I -B ".agents/skills/spec-delivery/scripts/sd.py" "$@"; }
```

在**目标 Git 项目的根目录**且处于**专用分支**上执行：

```sh
# 0. 检查当前状态或新建变更（纯终端无客户端会话变量时，生成一次唯一 ID 并在本终端复用）
export SD_SESSION="$(uuidgen)"
SD next
SD new my-change --target src/label.mjs --target src/label.test.mjs

# 1. 按依赖顺序逐项获取 OpenSpec 模板与规则并编写产物（proposal / design / specs / tasks）
SD plan my-change

# 2. 规划校验 A：自动核验计划与范围
SD request my-change A
SD next my-change

# 3. 实施每个任务（示例：Task 1.1）
SD test my-change 1.1 --red -- node --test src/label.test.mjs
# 确认预期断言失败后实施，再跑 GREEN。审查文件由审查者写明结论和依据。
SD test my-change 1.1 -- node --test src/label.test.mjs
SD package my-change                                          # 可选：先查看任务差异包
SD review my-change 1.1 --kind self --file .superpowers/sdd/review-1.1.md
SD done my-change 1.1

# 4. 最终验证、隔离合并预览与交付校验 B（重跑原命令，或通过 JUnit/Jest 报告证明覆盖目标文件）
SD test my-change final -- node --test src/label.test.mjs
SD review my-change final --kind self --file .superpowers/sdd/review-final.md
SD preview my-change                                          # 仅在返回的 copy 目录编辑合并后的主规格
SD request my-change B
SD next my-change  # 确认 READY_TO_ARCHIVE

# 5. 确定性归档与审计
SD archive my-change
SD audit --change my-change
SD hook --install                                             # 可选：安装非覆盖式 pre-commit 钩子
```

### 关键约定

- **报告排障**。优先使用 `node --test --test-reporter=spec` 或 TAP。非零退出、零用例、全跳过、取消、汇总矛盾或未知输出均无法作为通过证据。多段通过结果逐批核对。未知报告改用新生成的 JUnit XML 或 Jest JSON，按 `- Verify:` 传 `--report`。最终宽命令替代窄命令须有测试类或文件覆盖证明。
- **会话与执行权**：持有人身份绑定“来源 + 客户端 + 会话 ID”。写操作优先自动识别 `CODEX_THREAD_ID`、`ANTIGRAVITY_CONVERSATION_ID` 或 `CLAUDE_CODE_SESSION_ID`（兼容 `CLAUDE_SESSION_ID`）（存在多个客户端会话变量时报错提示清理）；无内置变量时用 `export SD_SESSION="$(uuidgen)"` 并在本终端保持（禁止跨终端照抄固定 ID，可配合 `SD_CLIENT`）。正常交接用 `SD release ID` → `SD claim ID`；原会话失联时用 `SD claim ID --request-takeover` 经审批队列确认接管。
- **`tasks.md` 验证声明**：每个任务复选框后需至少一条 `- Verify:` JSON 声明，例如：
  ```markdown
  - Verify: {"command":["mvn","test"],"timezone":"UTC","reports":["target/surefire-reports/TEST-*.xml"],"classes":["example.LabelTest"]}
  ```
  静态检查可单列 `"static":true`，不能替代实际测试。
- **`--mode` 审查门禁语义**：默认 `--mode inline` 允许 `--kind self` 或 `independent`；`--mode sdd` 强制每项任务及 `final` 均登记 `--kind independent` 独立审查（仅控制审查门禁，不调用 Superpowers 端到端执行器）。
- **`SD revise ID A/B`**：`revise A` 默认增量保留已配置的 `--target`、`--input`、`--generated`、`--also`、`--exclude` 与 `--mode`（仅在需要整体清空重设范围时显式加 `--reset-scope`；受保护基线因其他已批准变更归档而更新时可加 `--refresh-baseline`）。`revise B` 仅用于保留 A 并重验候选/预览（传入范围、模式或基线参数会被拒绝并提示改用 `revise A`；对于经严格核验尚未发生任何落盘或移动的 `ARCHIVING` 事务，也可安全退出并重新验收）。

## 仓库结构

```text
spec-delivery/
├── install.sh                    # POSIX（sh/bash/zsh）全局安装 / 单项目挂载入口
├── install.ps1                   # Windows PowerShell 安装 / 单项目挂载入口
├── manage.py                     # 预览、部署、项目挂载、检查、grilling 更新、备份与安全回滚
├── README.md                     # 中文说明文档（默认）
├── README.en.md                  # 英文说明文档
├── MAINTENANCE.md                # 维护、隔离验收、故障排查与发布回滚手册
├── LICENSE                       # MITNC-1.0 许可证
├── .gitignore                    # 忽略本地 iterations/ 与运行缓存
├── skill/
│   ├── SKILL.md                  # 共享技能入口
│   ├── agents/openai.yaml        # 技能展示元数据
│   ├── references/
│   │   ├── baseline.md           # 基线与现行规格核对规则
│   │   ├── plan.md               # 变更四件套、任务表与 - Verify: 规范
│   │   └── run.md                # 跨会话接续、测试、审查、预览与归档流程
│   └── scripts/
│       ├── sd.py                 # 主控制器 CLI
│       ├── state.py              # 项目/实例状态、文件锁与工作区快照
│       ├── identity.py           # 持久随机仓库身份、重复检测与跨历史关联存储
│       ├── platform_compat.py    # 跨平台兼容薄抽象（锁、权限、原子写、联接、审批后端）
│       ├── approval.py           # 质量快照与严格审批查询
│       ├── approval_core.py      # 独立审批队列共享核心（无命令行批准参数）
│       ├── approval_linux.py     # Linux 桌面审批队列（tkinter + polkit/pkexec）
│       ├── approval_windows.py   # Windows 桌面审批队列（tkinter + Windows Hello）
│       ├── Approval.swift        # macOS 独立审批队列（AppKit + LocalAuthentication）
│       ├── native.py             # 上游依赖探测与兼容性指纹
│       ├── check.py              # OpenSpec 增量、场景映射与任务表校验
│       ├── evidence.py           # 测试执行、报告解析、差异包与审查记录绑定
│       ├── archive.py            # 隔离副本合并预览、确定性落盘与中断恢复
│       └── audit.py              # 受保护路径 Git 反查审计与 pre-commit 钩子
└── tests/
    ├── test_delivery.py          # 隔离临时 HOME 自动化测试（不随技能部署）
    ├── test_quality.py           # 自动质量门禁和兼容性测试
    ├── test_identity.py          # 仓库身份稳定性、跨历史审计与安全重关联测试
    └── prepare_acceptance.sh     # 真实 macOS 审批队列验收夹具脚本
```

> 注：若本地存在 `iterations/` 目录，它仅用于存放私有迭代方案、审查与验证记录，已写入 `.gitignore` 不会推送到远端。

## 安全模型与防护边界

- **本地数据目录**：运行状态保存在 `~/.local/state/spec-delivery/`（权限 `0700`），其中 `approvals/` 存状态、事件、快照与证据，`queue/` 存审批请求，`authority/` 由审批端写入决定。
- **不接受凭据与自批参数**：拒绝明文凭证参数（如 `password=`、`api_key=`、`access_token=`、`secret=`），日志与审查记录应保持脱敏。
- **本地边界说明**：审批端与执行端在同一登录用户下运行，脚本能够拦截正常路径的跳过、自批、缓存篡改与漏测；但无法阻止同用户拥有写权限的进程直接修改文件、替换校验器或跳过本地 Git 钩子。需要强防篡改时，应配合远端独立 CI 验签与受保护分支规则。

## 测试与维护

本版在 macOS 上独立复跑了 35 项既有回归、8 项自动门禁与 11 项仓库身份/跨历史审计测试，共 54 项全部通过；真实 Codex、Claude Code CLI 已读取自动门禁状态（使用模拟模型请求）。Antigravity 图形端、手机及 Linux / Windows 真机完整验收仍需补充。

```bash
python3 -B tests/test_delivery.py -v
python3 -B tests/test_quality.py -v
python3 -B tests/test_identity.py -v
swiftc -typecheck skill/scripts/Approval.swift
sh -n install.sh && bash -n install.sh && zsh -n install.sh
```

真实验收流程（`tests/prepare_acceptance.sh`）、隔离安装演练、升级检查与回滚步骤见 [MAINTENANCE.md](MAINTENANCE.md)。

## 许可证

本项目采用 **MIT + NO CLAUDE License (MITNC-1.0)**（`LicenseRef-MITNC-1.0`），完整条款见 [LICENSE](LICENSE)。
