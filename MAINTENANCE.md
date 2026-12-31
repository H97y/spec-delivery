# spec-delivery 维护手册

[项目主页](README.md) · [技能入口](skill/SKILL.md) · [规划模板](skill/references/plan.md) · [执行与接续](skill/references/run.md)

> 注：若本地存在 `iterations/` 目录，它仅用于保留私有过程记录（已在 `.gitignore` 中忽略，不随仓库分发）。发布前验收对照表以本手册下方「验收对照与已知限制」为准。

仓库保存候选版本。只有显式部署才会改变当前用户的交付入口。共享安装会影响本机其他使用该入口的项目。

## 组件与边界

| 位置 | 职责 |
| --- | --- |
| [manage.py](manage.py) | 预览、依赖检查、安装清单、备份和回滚 |
| [skill/scripts/sd.py](skill/scripts/sd.py) | 从项目根运行。按状态调度命令，写入时核对会话与权限 |
| [state.py](skill/scripts/state.py)、[identity.py](skill/scripts/identity.py) 和 [approval.py](skill/scripts/approval.py) | 持久化实例、仓库持久随机身份与历史关联存储、文件锁、工作区快照、审批请求及只读决定查询 |
| [Approval.swift](skill/scripts/Approval.swift) | 用户主动打开的 macOS 审批队列。使用系统身份认证，确认前后各核对一次实际内容 |
| [native.py](skill/scripts/native.py) 和 [check.py](skill/scripts/check.py) | 探测上游方法、校验增量、任务表、场景映射和 CLI 行号 |
| [evidence.py](skill/scripts/evidence.py) | 运行明确指定的测试并保存报告、日志、差异包及审查记录 |
| [archive.py](skill/scripts/archive.py) 和 [audit.py](skill/scripts/audit.py) | 逐文件核对预览、恢复归档事务、从 Git 反查审批和收据 |
| [tests/](tests/) | 一次性仓库和测试决定夹具，不随技能部署 |

## 交付模式与升级

新实例的 `approvalMode` 默认为 `auto`。规划校验 A 通过后进入 `IMPLEMENTING`，交付校验 B 通过后进入 `READY_TO_ARCHIVE`。默认模式面向用户使用这两个名称，不称为审批；命令、状态协议和 strict 的独立审批语义不变。两次 `SD request` 只登记核验结果、版本和不可变快照，状态为 `passed`，不创建审批请求文件、用户决定或客户端钩子。无需图形会话、系统认证、SSH 或其他服务。只有业务取舍和确需确认的风险才用会话原生提问。客户端权限、沙箱及提交、推送和部署授权保持原样。

- 登记全部 `--target`，含测试。优先按项目规范与风险选审查方式，需独立审查时使用 `--mode sdd`。Agent 核实命令后逐项执行，控制器不直接执行任务文本。auto 每项须有声明命令的 RED、修改后同命令 GREEN、其余必验项和当前快照审查。审查记录首行写 `Result: PASS` 或 `Result: BLOCKED`，正文写实际发现。阻塞项修复后重测重审。最终覆盖、冻结预览、全仓严格预检及落盘后验证继续执行。
- 用 `SD next ID` 定位失败。非零退出、取消、零用例、全跳过、日志缺失或汇总矛盾均不能作为通过证据。Node 使用 spec 或 TAP。未知输出应生成全新的 JUnit XML / Jest JSON 并传 `--report`，或切换可识别的运行器。变更验证声明和目标时先 `SD revise ID A`，仅候选或预览变化时用 `SD revise ID B`。超时或中断后重新运行对应检查。Windows 无法验证 POSIX TZ 时改用测试框架明确断言实际时区。
- 仅在创建时可选 `SD new ID --approval-mode strict`。旧版无模式实例按 strict 读取，不推断或转换授权。严格实例的 A/B 和失联接管仍用原队列。正常跨端交接先 release 再 claim。下述系统认证验收只针对独立审批端。
- 升级前在原版本运行 `SD next` 盘点在途状态。管理器拒绝替换存在未归档实例的控制器。项目挂载也须保留原版本直到交付结束。完成后按下方步骤预览、同步、检查。历史目录原样保留，同一项目后续新实例也默认自动检查。未发布的交互实验版若有实例，使用其原控制器完成，不迁移。

脚本没有传入批准值的接口。聊天、终端输入、工作流状态和缓存都不能单独放行。执行端和审批端共享用户权限，仍需信任本地机器和工具。主动篡改决定库、替换校验器、绕过钩子或回滚整套记录属于本地方案的防护边界。独立审查的身份与实际覆盖还要由审阅人核对。

用户数据位于 `~/.local/state/spec-delivery/`。`approvals/项目标识/实例/` 包含状态、事件、审批引用、证据及预览，`queue/` 存请求，`authority/` 由审批端保存决定。时间戳目录保存安装备份。只运行不包含凭据的命令，使用脱敏的差异、报告、日志及审查记录。私有目录不要提交、分享或清理。

## 隔离验证

自动回归使用 Python 3.9+、Git、Node 和 OpenSpec 2.4.2 同主版本。macOS 独立审批检查另需 Swift。交付写操作支持专用 Git 分支和本地 `schema: spec-driven`。陌生规划存储、自定义生命周期动作等未经适配的写入会暂停。只有执行依赖的上游能力缺失才需处理，Superpowers 适配 7.1.0 起的 7.x 正式版。

从仓库根执行以下命令。自动测试自行创建临时 HOME 和 Git 样例，使用真实 OpenSpec CLI。应用级身份验证另行实测。

```bash
python3 -B tests/test_delivery.py -v
python3 -B tests/test_quality.py -v
python3 -B tests/test_identity.py -v
swiftc -typecheck skill/scripts/Approval.swift
```

演练安装时只在子 Shell 内切换 HOME。需要验证三端和上游时，在隔离目录准备与目标环境一致的已核实插件、方法和客户端配置。下例只检查最小安装。

```bash
(
  set -e
  export HOME="$(mktemp -d)"
  export HOME="$(cd "$HOME" && pwd -P)"
  unset CLAUDE_CONFIG_DIR CODEX_HOME
  mkdir -p "$HOME/.gemini"
  python3 -B manage.py --dry-run --offline
  python3 -B manage.py --sync --offline
  python3 -B manage.py --sync --offline
  cd "$HOME"
  python3 -B .local/share/spec-delivery/manage.py --check --offline
  python3 -B .local/share/spec-delivery/manage.py --rollback
)
```

严格模式验收可用 `bash tests/prepare_acceptance.sh` 新建临时 HOME 和独立仓库。脚本输出待审编号和打开队列的命令，不写审批决定。使用输出中的 HOME 和 PATH，工作目录切到该临时目录下的 `repo/`，避免混入全局安装。在队列命令末尾加 `--check 请求编号` 可只读复算两次审阅内容并探测认证能力。按下方「验收对照与已知限制」逐项记录实际结果、失败和日志位置。至少要实测以下路径。

1. 用户在 macOS 桌面运行 `swift "$HOME/.agents/skills/spec-delivery/scripts/Approval.swift"`。核对仓库、请求编号、版本、范围和差异。取消后从队列重开同一编号，测试拒绝、撤回、认证失败、重复请求和崩溃接管。
2. 在 Claude Code、Codex、Antigravity 的新会话中核对入口、启动注入、Plan 模式、`/grill-me` 和自动发现。用各自的会话标识，通过 `release`、`claim` 和 `next` 接续同一变更。核实 A、任务进度及 B 候选均一致。
3. 在未新增提交的专用样例分支跑完 A、实现、验证、B、归档及审计。用预览核对最后落盘结果，确认全程只获得两次业务批准。验收前保留现有全局入口。

<a id="deploy"></a>
## 发布与检查

部署前盘点各工作区的 `openspec list --json`、活动目录、未完成事务和当前配置。由用户确认历史审计基线。为在途任务保留对应工具，不将旧摘要、聊天、勾选转换为新批准。对待部署源码执行预览，核对目标、手工配置及备份范围。以下后两条命令仅在隔离验收通过后执行。

```bash
python3 -B manage.py --dry-run --offline
python3 -B manage.py --sync --offline
(cd "$HOME" && python3 -B .local/share/spec-delivery/manage.py --check --offline)
```

- 共享入口为 `~/.agents/skills/spec-delivery/`，Claude Code 使用 `~/.claude/skills/spec-delivery` 链接。管理器及其配套源码安装在 `~/.local/share/spec-delivery/`。`--list` 查看管理范围，仓库版 `--check` 比较待发布版本，已安装版 `--check` 核对本地部署。
- 管理器支持通过 `--clients claude,codex,antigravity|all` 按需只配置选中的客户端（偏好保存在 `~/.local/state/spec-delivery/clients.json`，后续 `--check` / `--sync` 默认沿用）。`claude` 维护 `CLAUDE.md`、`settings.json` 与技能软链，`codex` 维护 `AGENTS.md` 和 `config.toml`，`antigravity` 维护 `~/.gemini/AGENTS.md` 路由标记段。支持 `CLAUDE_CONFIG_DIR` 和 `CODEX_HOME`。保留手动禁用项和插件开关。自动发现及更新需在客户端另行实测。
- 用 `python3 -I -B "$HOME/.agents/skills/spec-delivery/scripts/sd.py" doctor` 检查能力。用 `path openspec`、`path superpowers:test-driven-development` 等查看实际路径。原渠道更新上游后复查。在线 `--sync` 可能补取缺失的 grilling，`--update-grilling` 仅用于管理器维护的私有副本。
- `SD audit --since 提交` 逐提交对照第一父提交，并核对当前工作区及暂存区。`SD hook` 仅显示命令，获授权后 `SD hook --install` 才创建本地 pre-commit。已有钩子须手动衔接 `SD audit --staged`，安装不会覆盖。

## 仓库身份与跨历史重新关联

- **持久随机身份**：新初始化仓库会在 Git 公共目录（`git rev-parse --git-common-dir`）原子创建 `<common-dir>/spec-delivery-id`（JSON `{version: 1, id: <64位随机hex>}`，POSIX 权限 `0600`），并在 `~/.local/state/spec-delivery/approvals/<project>/identity.json` 登记所在 `commonDir`。同一公共目录下的所有 worktree 共用同一标识；普通目录移动、重挂载或 `.git` 设备号/inode 变化不再分裂历史。绝不以 remote URL、目录名、分支名或 HEAD 相同认定为同一仓库。
- **故障与边界保护**：
  - `spec-delivery-id` 若为符号链接、目录、FIFO/设备等特殊文件、JSON 损坏、字段异常或 POSIX 权限过宽（非当前用户 `0600`），所有相关命令非阻塞 fail-closed 报错且绝不自动覆盖；私有元数据与锁/日志读取统一先 `lstat` 检验普通文件并在 POSIX 上使用 `O_NOFOLLOW | O_NONBLOCK`。
  - `spec-delivery-id` 必须有对应的有效 `identity.json` 支持，且不得为已被其他项目 `history-links.json` 关联的旧 ID；缺失登记的 marker 会拒绝信任且绝不自动补写。若复制仓库或独立 `clone` 导致两个仍存在的 Git 公共目录登记同一标识（即使原仓 marker 已缺失或损坏），`verify_repo_identity` 立即拒绝混用；核对后移除独立副本中的 `<common-dir>/spec-delivery-id`，由副本重新建立独立标识。
  - Windows 上标记文件遵循用户目录权限与 NTFS `create_only`（`O_CREAT | O_EXCL`）语义，无 POSIX `0600` 位检查；POSIX `create_only` 优先写完整临时文件并经 `os.link` 原子发布（仅在文件系统明确不支持硬链接且目标不存在时回退 `O_CREAT | O_EXCL | O_NOFOLLOW`）；并发初始化与 `relink` 通过 `~/.local/state/spec-delivery/locks/` 下的排他锁串行保护。
- **历史重新关联（`SD relink`）**：
  - 只读预览：`SD relink`（不写 `.git/` 或状态目录）。返回 `eligible`、`alreadyLinked`、`rejected` 与建议命令。检测到未关联历史记录时，`SD new` 会阻断并提示先执行 `SD relink`。
  - 安全应用：`SD relink --apply`。为仓库原子创建持久 `spec-delivery-id`，并在新项目目录下写入 `history-links.json`，固定各旧项目已核验 `ARCHIVED` 实例的 `stateDigest`、`completedDigest`、`base`、`destination` 与 `requestB`。**原历史项目目录、`queue/`、`authority/` 逐字节保持只读不变**。若写 marker 失败（如 `.git` 只读），自动清理新建空目录与临时元数据。
  - 仓库曾移动且无 marker：须显式指定 `SD relink --from <旧64位项目ID> --allow-moved` 先预览再加 `--apply`；若原路径仍属于另一个活动的 Git 仓库（独立 clone），即使加 `--allow-moved` 仍无条件拒绝。
  - 严格拒绝边界：篡改/缺失收据、归档前已撤回决定、基线提交在当前仓库不可达、冲突映射（同一旧项目已被其他仓库关联）、级联关联（源项目自身带 `history-links.json`）、路径越界、未完成 `ARCHIVING` 事务及当前活动 worktree 内的未归档实例均会拒绝。已废弃其他根目录的未归档记录仅记入 `skippedOtherRootActive`，绝不作为当前授权或返回给 `SD next`。
  - 审计语义：跨历史 `SD audit` 会逐项重验原身份绑定、A/B 门禁快照、`completed.json` 摘要、Git 基线可达性以及主规格每步前后哈希链；`SD next <已关联变更ID>` 仅只读返回 `ARCHIVED` 与 `linkedFrom` 摘要。

## 故障与回滚

- 接续先用 `SD next ID`。待审保留原编号。审批端缺记录时先核实来源。候选变化按影响执行 `SD revise ID B` 或 `SD revise ID A`。已进入归档事务时核对工作区及收据，再以 `SD archive ID` 恢复。不要删除状态、改写勾选或手工补档。
- 如需撤销最近一次安装，运行 `python3 -B "$HOME/.local/share/spec-delivery/manage.py" --rollback`。管理器逐文件比对备份和当前内容，保留审批、事务和证据。用户后续修改、协议不兼容或在途任务会阻断相关操作。核实提示的私有备份、`pending.json` 和磁盘现场后再处理，禁止整目录覆盖。

## 验收对照与已知限制

下表脱敏汇总公开承诺对应的自动化用例、仍需人工实测的项以及本地方案的防护边界。

| 维度 / 编号 | 核心承诺 | 自动化覆盖（`tests/test_delivery.py`） | 人工验收 / 已知限制 |
| --- | --- | --- | --- |
| 自动质量检查 | 默认无审批文件、RED/GREEN、跨端恢复、失败阻断和历史兼容 | `tests/test_quality.py` | 真机客户端权限和审查者身份需要运行环境保障 |
| 严格审批门禁（T01–T05, T15） | 禁止自批、篡改缓存、重放或跨项目复用；取消保留原编号；带空格路径 `queue` 安全引用 | `test_T01_T02_T03_T04_T05_T07_T15`、`test_round2_p2_2_quoted_approval_queue` | 真实 Touch ID/密码对话框、取消重开与认证失败须在 macOS 桌面实测 |
| 执行权与脱敏（T06, T13） | 来源+客户端+会话 ID 隔离、冲突诊断、事件白名单脱敏、旧记录安全迁移、崩溃接管 | `test_T06_T13_switch`、`test_T13_changed_owner`、会话与脱敏回归、`test_round2_p2_1_session_source_isolation_and_legacy` | 三端真实启动注入与跨客户端自然交接须在新会话实测 |
| 规划与范围（T08, T10, T19） | 中文/多编号 AC 一致、禁止提前改主规格、`revise B` 拒改范围、`next` 有界输出与门禁一致 | `test_T08_T10_T12`、`test_T10_proof_and_order`、`test_T19_scope`、规划与 `revise B` 回归、`test_round2_p2_3_next_gate_consistency_and_archiving_owner`、`test_round2_p2_4_bounded_output_and_doctor_matrix` | 外部 store 与非 `spec-driven` schema 仅只读报告 |
| 测试与覆盖（T14, T23–T25） | `final` 须由报告类或文件证明覆盖；多批次零用例/全跳过/失败阻断，多通过批次自动逐项验证，严格模式维持复核 | `test_T14_T23_T24_T25`、`test_T14_requirements`、`final` 覆盖与零用例回归、`test_round2_p1_1_multibatch_runner_parsing` | 自动模式拒绝无法核验的结果，严格模式保留人工依据 |
| 归档、预检与审计（T09, T11, T16, T20） | 工作树统一锁顺序、写前全仓预检与二次核验、零落盘事务可安全退出、主规格缺件与暂存审计 | `test_T09_T20_T25`、`test_T11_audit`、`test_T16_recovery`、`test_T16_moved`、并行与审计回归、`test_round2_p1_2_archive_race_and_untouched_exit` | 同 UID 恶意进程主动篡改记录或跳过本地 Git 钩子不在本地方案防护边界内 |
| 仓库身份与跨历史审计 | 持久随机 marker、worktree 共享、inode/移动稳定、clone/重复 marker 隔离、`SD relink` 幂等与防篡改、跨历史 `audit` 哈希链 | `tests/test_identity.py` | Linux/Windows `create_only` 与锁语义待真机实测；真仓迁移须在安装新版后由维护者显式执行 `SD relink --apply` 并复验 |
| 安装与可选依赖（T17, T21, T22） | 严格参数解析、父级软链拦截、排除规则与挂载原子回滚、独立 `--update-grilling`、`doctor` 能力矩阵 | `test_T17_T21_integrity`、`test_T22_clients`、安装预览与降级回归、`test_round2_p1_3_link_project_boundary_and_atomicity`、`test_round2_p1_4_install_sh_strict_args` | 跨主版本上游升级须适配后复查；`Approval.swift` 目前通过 `swiftc -typecheck` 与 `--check` 检查 |
| 跨平台兼容与解释器回退 | `python3`→`python`（`>=3.9`）自动回退、`platform_compat` 抽象、三端独立审批后端（零上下文增量） | `test_cross_platform_python_fallback_and_installers`、`test_cross_platform_compat_and_approval_core` | macOS 本机已实测；Linux `polkit` 与 Windows `UserConsentVerifier` / `msvcrt` / `icacls` / `install.ps1` 须在对应真机桌面实测 |
