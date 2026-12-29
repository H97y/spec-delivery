# 变更与任务格式

## 规划校验 A

1. 在专用分支执行 `SD next`。新实例用 `SD new ID`，默认 auto，只有明确要求独立审批时才加 `--approval-mode strict`（已知目标文件时可一并传 `--target`，也可待 `design.md`/`tasks.md` 写完后在规划校验 A 前通过 `SD revise ID A --target ...` 增量补齐）。核对返回的实例、在途变更、分支与已登记的首个产物指令 `plan`。后续产物用 `SD plan ID` 逐项获取依赖、输出位置、上下文、模板及规则，写完当前产物再取下一个；`SD next` 在 `DRAFT` 阶段只返回下一待写产物名和命令引导，不提前吐出未登记模板。遇到冲突先核实，禁止改写其他会话的产物。
2. 默认 spec-driven 只维护 proposal、增量 specs、design 和 tasks。说明动机、非目标、影响、关键选择、风险及回退。以主规格为基础按实际路径编写 ADDED、MODIFIED、REMOVED 或 RENAMED。修改时保留完整需求块及仍成立的场景。核对原名、原路径、删除原因、迁移及跨域影响。不要另写 Superpowers 设计或执行计划。
3. 新建标准任务表按下例。在首个编号组之前列出场景映射，每个增量场景一行，原样引用完整能力路径、需求名和场景名。移除用旧需求名和 `REMOVED`，改名用旧需求名和 `RENAMED`。AC 仅在此变更内唯一，可以多任务覆盖同一场景。每个任务一个复选框，引用一个或多个 AC，给出验证方式。子步骤使用数字列表。把文件、接口、依赖、预期、风险写到可直接执行的程度。归档不计作可勾选任务。

```markdown
# Tasks

## Global Constraints

只改订单展示，保持支付流程不变。

- AC-01 | order/presentation | 状态展示 | 状态未知
- AC-02 | order/presentation | 状态展示 | 已付款

## 1. 订单状态

### Task 1.1: 统一支付结果展示

- [ ] 1.1 AC-01 AC-02 实现展示，运行 `node --test label.test.mjs` 验证待确认及已支付。

- Verify: {"command":["node","--test","label.test.mjs"]}
- Verify: {"command":["node","--test"]}

**Files:** label.mjs, label.test.mjs
**Interfaces:** orderLabel(status) 返回状态文案。
**Depends:** 无。

1. RED 用 `node --test label.test.mjs` 复现。Expected: 未知状态断言失败。
2. GREEN 改为待确认，再跑同一命令。Expected: 两个场景均通过。
3. 运行 `node --test`。Expected: 相关套件实际执行且无失败。
```

## 验证条件

每个复选框后至少一条实际测试的 `- Verify: ` JSON 声明。它定义验收条件。脚本不会把任务正文当命令运行。相同命令在不同时区执行时逐条列出。明确预期测试类时必须关联报告。静态检查单列 `"static":true`，不能替代测试。

```markdown
- Verify: {"command":["mvn","test"],"timezone":"UTC","reports":["target/surefire-reports/TEST-*.xml"],"classes":["example.LabelTest"]}
```

## 登记范围与规划校验 A

- 写操作的会话设置见[执行](run.md)。`--mode` 只控制审查门禁，不调用 Superpowers 的 `executing-plans` 或 `subagent-driven-development` 端到端执行器：默认 `--mode inline` 允许任务级与 `final` 审查使用 `--kind self`（或 `independent`）；`--mode sdd` 强制每项任务及 `final` 均登记 `--kind independent` 独立审查，项目规范或风险要求独立审查时选用，缺权限或审查者时停止并说明。不擅自创建 worktree 或提交。
- `new` 或规划校验 A 前的 `revise ID A` 可重复提供 `--also 能力路径`、`--target 目标文件`、`--input 显式测试输入` 和 `--generated 未忽略的生成文件`。即便匹配 Git 忽略规则，显式输入仍会核对。默认纳入已有改动和未知新文件。仅用 `--exclude '路径=已查明的无关原因'` 排除登记时已有的单文件差异。不得排除受保护路径、构建声明和目标。列明已有实现的来源、时间及疑点，不能将其追认为本次 TDD 的结果。
- 自动模式逐项登记 `--target`（包含测试文件），输入只读。执行 `SD request ID A` 进行规划校验：核对产物、范围、场景映射和严格校验结果。通过后按 `SD next ID` 直接实施。严格实例在原队列等待。规划、规则或范围发生变化先核对，再执行 `SD revise ID A`。`revise ID A` 默认增量保留已配置的 `--target`、`--input`、`--generated`、`--also`、`--exclude` 与 `--mode`（审批端要求纳入的排除路径传 `--target` 后会自动移出排除清单；仅在需整体清空重设范围时显式加 `--reset-scope`）。复核任务及规则，重新检查。
- 自动写入只适配仓库内明确配置的 spec-driven。旧任务表、外部 store 或其他 schema 先只读报告，禁止自行迁移。工具升级、缺少上游或审批不可用时用 `SD doctor` 排查。
