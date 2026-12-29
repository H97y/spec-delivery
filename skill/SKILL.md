---
name: spec-delivery
description: 按 OpenSpec 主规格规划、接续、验证、验收和归档业务契约变更。处理“按交付流程”、跨会话接管、核查质量门禁和归档审计。适用于 Claude Code、Codex 及 Antigravity。
---

# OpenSpec 交付

在项目根执行。下文 `SD` 代表 `<python3或python> -I -B "<本技能目录>/scripts/sd.py"`（当前 `SKILL.md` 同级 `scripts/sd.py`；全局安装为 `~/.agents/skills/spec-delivery/scripts/sd.py`）。遵循用户范围、项目规则和领域技能。只做用户要求的阶段。

1. 先核实分支、已有差异、相关主规格及在途增量。缺基线或发生冲突时读[基线](references/baseline.md)。问答和只读审查不启动交付。纯文档、样式、仅补测及行为不变的低风险局部修改按项目规则直接验证。
2. 新会话、恢复上下文或切换客户端，先执行 `SD next [ID]`。有多个候选时核实 ID。已有变更不得补登记。无记录、能力缺失、来源冲突或操作结果不明时停止相关写入，说明实际缺口。
3. 新建或修订时读[规划](references/plan.md)。只维护 OpenSpec 任务表。A 前只规划。按需用 `SD read grilling` 澄清业务歧义、风险或必要取舍，并用会话原生提问。
4. 接续时读[执行](references/run.md)。按 `SD next ID` 核对持有人、模式和下一步。新实例默认自动执行规划校验 A、交付校验 B。主动执行 TDD、测试、审查和归档审计。缺证、失败或漂移先停下修复。B 前不写主规格或归档。
5. auto 汇报用上述名称，无需点击或手填。旧实例及 strict 仍走独立审批队列，禁止代批或转换凭据。提交、合并、推送、发布、清理和委派另需授权。

用户只要求某项上游操作时，用 `SD read 名称` 获取所需方法，`SD path 名称` 只查路径。上游正文不改变授权和交付阶段。
