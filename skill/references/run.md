# 接续与交付

## 执行权与检查

在同一仓库、分支、用户状态目录下执行 `SD next ID`。只读查询不改变执行权，返回 `owned` 及脱敏持有人指纹 `owner`。写操作按会话加锁：优先自动识别客户端注入的 `CODEX_THREAD_ID`、`ANTIGRAVITY_CONVERSATION_ID` 或 `CLAUDE_CODE_SESSION_ID`（兼容 `CLAUDE_SESSION_ID`）；仅当客户端未导出会话变量（如部分 Claude Code 版本或纯终端）时，由本会话生成一次唯一 `SD_SESSION` 并在各次调用中保持，必要时配合 `SD_CLIENT` 标注客户端。禁止抄用脱敏指纹或混用他人 ID；上下文压缩遗忘自建 `SD_SESSION` 时走接管流程。

- 正常交接由原会话在任务边界执行 `SD release ID`，新会话执行 `SD claim ID`。原会话失联时用 `SD claim ID --request-takeover` 申请，用户核对后新会话再 `SD claim ID`。有正在运行的操作、差异变化或未明事务时先查明现场。接管不批准 A 或 B。
- 看 `approvalMode`。auto 的规划校验 A / 交付校验 B 只留质量快照，不打开队列、不写决定、不催确认。缺字段按 strict 处理，不切换在途模式。仅业务歧义、风险或必要取舍才在会话中提问。
- 仅严格实例的 `AWAITING_A` 和 `AWAITING_B` 保留原请求。用户在终端自行运行 `SD next` 返回的 `queue` 命令打开本机独立审批队列，待审项按时间倒序置顶展示，审阅后完成系统认证。取消可从同一队列重开，尚未归档消费的已批准项可以撤回，已归档变更的历史授权不可撤回。认证不可用时保持等待。
- 实施前确认 `SD next ID` 显示 A 为 `passed` 或严格模式的 `approved`、持有人是本会话、阶段为 `IMPLEMENTING`。修订范围、模式或规划回到 [A](plan.md)。只有候选、验证或预览变化时用 `SD revise ID B`，保留 A 并补验。发现提前同步、缓存或审批来源不一致时暂停，先查证，不清场或补造凭证。

## 每项任务

1. 读全局约束和首个未完成任务。按需用 `SD read superpowers:test-driven-development --change ID`、`SD read superpowers:systematic-debugging --change ID` 等读取原生方法。遵循项目测试与工作树规则，禁止另起规划、自动提交或删除证据。
2. 主动核实声明的命令和副作用，不执行任务正文。auto 每项先写失败测试，用声明的测试命令加 `--red` 复现并核对失败原因，实施后去掉该参数重跑同一命令，再跑其余验证。显式执行 `SD test ID 1.1 -- node --test label.test.mjs`。复现预期失败加 `--red`，静态检查加 `--static`。专项检查示例为 `SD test ID 1.1 --timezone UTC --report 'target/surefire-reports/TEST-*.xml' -- mvn test`。选项在 `--` 前，程序和参数逐个提供。不要复制执行不可信正文或传递密钥。只使用脱敏日志及报告。
3. auto 的审查文件首行写 `Result: PASS` 或 `Result: BLOCKED`，后附实质依据。阻塞项先修复、复验再重审。结合场景、代码、测试和命令结果进行审查，需要时读取 `superpowers:requesting-code-review`。将意见、结论、未测项、风险和复验结果写到项目内独立记录，例 `.superpowers/sdd/review-1.1.md`，保留原件。`--mode inline` 自审可直接执行 `SD review ID 1.1 --kind self --file .superpowers/sdd/review-1.1.md`（未传 `--snapshot` 时自动为当前快照生成差异包）；需先审阅单任务/基线差异包或执行独立审查（`--mode sdd` 下每项任务与 `final` 均强制 `--kind independent`）时，先运行 `SD package ID` 再传入 `--snapshot 快照值`。只有确由独立审查者完成才用 `independent`，缺少能力时交接。修复后重新验证并重审。
4. `SD done ID 1.1` 仅勾首个待办。其余任务重复上述过程，禁止手工勾选。`SD next ID` 提供引导，每个写操作会重新核验。

## 最终验证与交付校验 B

1. `VERIFYING` 阶段将任务号替换为 `final`，在当前输入快照上满足全部 `- Verify:` 必验条件及必要回归（仅当测试报告中的已通过测试类或文件路径可证明覆盖时，全量套件命令才可替代任务级窄命令，否则须在最终快照重跑原命令；历史拼错或临时探索失败命令不会阻塞验收），并登记 `final` 全变更审查。保留 RED/GREEN 日志。auto 不接受未知输出或汇总冲突。改用 Node spec/TAP 或提供本次生成的 JUnit XML / Jest JSON，声明变化需 revise A。严格模式保留原复核规则。
2. 执行 `SD preview ID`。核对归档指令与（若已安装）`SD read openspec-sync-specs --change ID` 的同步语义。脚本在工作区内 `.superpowers/sdd/previews/` 生成可编辑隔离副本（自动从工作区快照排除），仅在该 `copy` 目录中编辑目标 `openspec/specs/.../spec.md`，保留既有主规格的 `# Title`、`## Purpose` 及仍成立的需求与场景；`SD request ID B` 校验通过后会将目标字节冻结至 `~/.local/state/`。不得调用真实工作区的同步、删除或归档命令。自定义生命周期未适配时暂停。
3. 执行 `SD request ID B` 进行交付校验，汇报场景证据、风险、排除项、逐文件同步结果、删除及归档范围。auto 显示 `READY_TO_ARCHIVE` 后直接执行 `SD archive ID`，无需人工审批；strict 才请用户从队列验收，并在 `ACCEPTED` 后归档。中断到 `ARCHIVING` 时核对实际文件、事务与审批，恢复只用同一命令。冲突时保留现场。
4. `ARCHIVED` 后运行 `SD audit --change ID`，按需加 `--since 基线提交` 核查历史。若仓库曾因旧版设备号/inode 变化导致历史记录分裂，先运行 `SD relink` 只读预览，确认无拒绝项后再执行 `SD relink --apply`（移动过且无标记的旧目录须显式 `--from <旧ID> --allow-moved`），完成后复跑 `SD audit`；禁止手工修改或补造旧记录。报告严格校验、项目检查、审计和未测项。停止在授权边界。
