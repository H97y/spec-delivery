# spec-delivery

[中文](README.md) | **[English](README.en.md)**

> **A production-grade workflow integrating OpenSpec, Superpowers, and grilling** — using **Spec as the Single Source of Truth** for multi-agent AI coding (**Claude Code**, **Codex**, **Antigravity**), designed to be reliable, auditable, and resumable across sessions.

New changes use **automatic quality checks** by default. The agent works from the main OpenSpec contracts, runs TDD and reviews, and validates the archive preview. A (**Planning Check**) validates the plan, scope and acceptance criteria. B (**Delivery Check**) validates tests, reviews, the final snapshot and frozen preview. These are automatic quality gates, not human approvals; the A/B command identifiers and state values are unchanged. Within the requested scope, the agent proceeds after each check and only asks about ambiguity, material risk or a necessary decision.

- **No approval setup is needed.** Codex, Claude Code and Antigravity share the same controller. The default path needs no Swift launch, OS authentication, typed justification, proprietary question hooks, SSH or background service.
- **Upgrades.** Finish active work with its original controller before previewing and syncing the update. Existing instances and records without a mode keep their original independent approvals. Each new instance defaults to `auto`, including projects with prior strict changes. Choose `SD new ID --approval-mode strict` at creation for human approvals. The mode is fixed for that instance.
- **Diagnosis.** `SD next ID` reports the owner, `approvalMode`, stage and next action. Automatic checks record `passed` without creating human approval credentials. Fix missing or failed evidence and rerun the checks. Chat messages cannot override a failure.

> [!NOTE]
> **Upstream upgrade compatibility**: This tool neither forks nor bundles upstream source code; it integrates through version checks and live capability probing.
> - **Minor / body updates**: Same-major updates (OpenSpec `2.x` ≥ `2.4.2`, Superpowers `7.x` ≥ `7.1.0`) and grilling body updates are allowed automatically once `SD doctor` passes, without interrupting in-flight changes (if planning instructions change, `revise A` is prompted before the Planning Check (A)).
> - **Cross-major / breaking changes**: OpenSpec major bumps or CLI JSON protocol changes pause safely and ask for adaptation; incompatible optional Superpowers / grilling degrade with warnings and do not block core delivery. Run `SD doctor` after upgrading upstream (re-run `--sync` if upstream adds new skill names).

> Detailed operations, isolated acceptance, and rollback instructions are in [MAINTENANCE.md](MAINTENANCE.md) (Chinese).

## Problems Solved

| Pain point | How spec-delivery handles it |
| --- | --- |
| Tests skipped or chat treated as authorization | Automatic checks revalidate snapshots, evidence and coverage. Strict mode requires an authenticated decision in the independent queue |
| Progress and approvals are lost across sessions, context compaction, or client switches | Persists state, events, snapshots, evidence, and approval references under `~/.local/state/spec-delivery/`; new sessions resume and check ownership via `SD next` |
| Main specs are edited first and change files are backfilled into `archive/` later | Records baseline and protected-path snapshots on creation; merges semantically in an ignored isolated preview copy and freezes bytes before B; applies frozen bytes deterministically after B and verifies with `SD audit` |
| Upstream tool orchestration conflicts or minor plugin updates disrupt in-flight changes | `SD read` loads method bodies on demand with stage constraints; plugin hashes are audit-only and compatible updates pass via `SD doctor` probing |

## Key Features

- **Single state-guided entry (`SD next [ID]`)**: Read-only and bounded compact output (instance, stage, ownership, evidence integrity counts, `nextCheck`, and the next executable command), with `--details --offset --limit` pagination for large backlogs. Discovers unfinished `ARCHIVING` transactions without arguments (with `archivingOwners`), quotes `queue` safely for the shell alongside structured `queueArgv`, and never leaks unregistered templates during `DRAFT`.
- **Controlled on-demand method loading & capability matrix (`SD read` / `SD doctor`)**: `SD read --change` shares real-time stage computation with `SD next` (explicitly flagging unverified state on drift). Bodies over 16,000 characters show a size advisory, heading outline, and on-demand flags (`--section` / `--offset` / `--limit` / `--full`) instead of flooding context. `SD doctor` reports a five-stage `capabilities` matrix (`planning`, `implement`, `sync`, `approval`, `archive`).
- **Optional independent approval queue (`skill/scripts/Approval.swift` and desktop backends)**: Opened manually by the user; verifies OS authentication per decision on macOS (`LocalAuthentication`), lists pending requests newest-first, double-checks inspected contents before and after authentication, and supports defer (reopen), reject, revoke (for unarchived decisions), and takeover requests.
- **Commit-free diff review**: Generates per-task and full-change diff packages (`SD package`) from task-start and baseline snapshots without forcing intermediate commits or deleting `.superpowers/sdd/` evidence.
- **Tests and review.** Register each implementation and test file with `--target` and declare checks with `- Verify:`. Reproduce a failing test for each task, implement the change, rerun the same command, then complete the other checks. In auto mode the review file starts with `Result: PASS` or `Result: BLOCKED` followed by substantive findings. Use `--mode sdd` when policy or risk requires independent review. The controller binds records to snapshots. The operator must verify reviewer independence and judgment.
- **Preflight and deterministic archive**: `SD preview` merges main specs in a Git-ignored isolated copy inside the workspace; `SD request B` validates and freezes the bytes; `SD archive` acquires an exclusive worktree lock, runs full-repo strict validation preflight and a second pre-write check, applies only frozen bytes, and supports crash recovery. Truly untouched (zero-write) `ARCHIVING` transactions can exit safely via `SD revise`; once any write or move has occurred, resetting is forbidden.
- **Protected-path audit and Git hook**: `SD audit` inspects Git diffs under `openspec/specs/` and `openspec/changes/` and verifies receipt-expected main specs (no false positives on ordinary code or doc commits). Supports `--change`, `--since`, and `--staged` (index-level check for touched archive receipts), with a non-overwriting `SD hook --install` for `pre-commit`.
- **Stable repository identity and cross-history audit (`SD relink`)**: Atomically persists a random `spec-delivery-id` (`0600`) inside the Git common directory so all worktrees share one identity independent of device/inode changes, while rejecting duplicate/corrupted markers and separate clones. For legacy split histories, `SD relink` previews read-only and `SD relink --apply` (with optional `--from` / `--allow-moved`) idempotently pins verified `ARCHIVED` instances in `history-links.json` without mutating original records, snapshots, or decisions.
- **Multi-client management and strict installers**: `manage.py`, POSIX `install.sh`, and Windows `install.ps1` maintain the shared skill entry `~/.agents/skills/spec-delivery/` and managed route blocks for Claude Code, Codex, and Antigravity, with opt-in client selection, zero-write dry runs, isolated `--update-grilling`, parent-validated atomic project linking with rollback, and safe rollback of global syncs.

## Context Cost and Model Attention

A larger context window does not guarantee reliable instruction following. spec-delivery uses a **compact entry point, stage-specific loading, and deterministic program checks**. The global route delegates to the skill; `SKILL.md` provides entry rules, and detailed references load on demand. `SD next` retrieves persisted stage and next action; `SD read` loads native methods with stage constraints and shows an outline for large bodies. Evidence and snapshots stay on disk rather than being repeatedly pasted into the prompt. Quality does not depend on the model remembering every historical instruction.

### Measured text payload

Snapshot: repository revision `b5ecaea`, OpenSpec 2.4.2, Superpowers 7.1.0, and the installed grilling body (2026-12-29, macOS). Values are measured Unicode characters and UTF-8 bytes, not model tokens.

| Example payload (one read, excluding accumulated history) | Characters | Bytes | Byte reduction vs. eager baseline |
| --- | ---: | ---: | ---: |
| Eager baseline: route + entry + 3 references + 10 upstream method bodies | 112,322 | 120,447 | — |
| Entry: 440 B route + 1,947 B SKILL.md | 1,175 | 2,387 | 98.0% |
| Planning example: entry + baseline.md + plan.md + `SD read grilling` | 6,725 | 11,807 | 90.2% |
| Implementation example: entry + run.md + TDD and code-review `SD read` outputs | 16,318 | 20,638 | 82.9% |

The outline-first mechanism for large methods is measured separately using actual command stdout (`SD read NAME` and `SD read NAME --full` on the same computer):

| Upstream method | Full output (B) | Default output (B) | Reduction |
| --- | ---: | ---: | ---: |
| openspec-archive-change | 19,159 | 591 | 96.9% |
| superpowers:executing-plans | 20,042 | 934 | 95.3% |
| superpowers:subagent-driven-development | 20,181 | 1,043 | 94.8% |

**Reproduction and limitations:** Count `RULE` in `manage.py`, `skill/SKILL.md`, `skill/references/*.md`, the native skill bodies resolved by `SD path NAME` (remove YAML frontmatter and trim the body), and stdout via `SD read NAME | wc -c` / `SD read NAME --full | wc -c`. The ten methods are openspec, openspec-archive-change, openspec-sync-specs, grilling, and the six Superpowers methods in `CORE` in `skill/scripts/native.py`. The default large-body cutoff is 16,000 characters; the entry file has a ≤2,048-byte regression guard. Versions, path lengths, and chosen methods affect the values. The eager baseline is hypothetical, not another agent's default behavior or a whole-task token-savings measurement. User requests, system prompts, other skill descriptions, code, tool protocol, logs and history are excluded. Tokenizers and caching differ across models and clients; actual input tokens, cumulative cost, attention, and instruction-following rates require controlled A/B tests with the same model, task and budget.

The rationale is consistent with [Lost in the Middle (TACL 2024)](https://aclanthology.org/2024.tacl-1.9/) and [Context Length Alone Hurts LLM Performance Despite Perfect Retrieval (Findings of EMNLP 2025)](https://aclanthology.org/2025.findings-emnlp.1264/): relevant-information position and input length can affect task performance. These studies do not directly establish spec-delivery's effect size; auditable program checks reduce reliance on long-context recall for enforcing quality gates.

## Delivery State Machine

### Default mode: automatic quality checks

Solid arrows show normal progression and in-stage repair/retry; dashed arrows show explicit revision or transaction recovery. A/B are mandatory quality checks, not human approvals.

```mermaid
flowchart TD
    NEW["Unregistered"] -->|"SD new"| DRAFT["DRAFT<br/>SD plan: planning artifacts"]
    DRAFT --> A{"Planning Check A<br/>SD request A"}
    A -->|"Fail: refine and recheck"| DRAFT
    A -->|"Pass"| IMPL["IMPLEMENTING<br/>Current task: RED → implement → GREEN → review"]
    IMPL --> TASK{"Task evidence and review<br/>SD done"}
    TASK -->|"Fail: repair, retest, review"| IMPL
    TASK -->|"Pass: more tasks"| IMPL
    TASK -->|"All tasks pass"| VERIFY["VERIFYING<br/>Final regression, review, isolated preview"]
    VERIFY --> B{"Delivery Check B<br/>SD request B"}
    B -->|"Fail: repair candidate or evidence"| VERIFY
    B -->|"Pass: freeze preview"| READY["READY_TO_ARCHIVE"]
    READY -->|"SD archive"| ARCH["ARCHIVING<br/>Apply transaction"]
    ARCH -->|"Complete"| DONE["ARCHIVED<br/>SD audit"]

    IMPL -.->|"Plan/scope changes: revise A"| DRAFT
    VERIFY -.->|"Plan/scope changes: revise A"| DRAFT
    READY -.->|"Candidate/preview changes: revise B"| VERIFY
    READY -.->|"Plan/scope changes: revise A"| DRAFT
    ARCH -.->|"Interrupted: verify and rerun same archive"| ARCH
    ARCH -.->|"Only verified zero writes: revise B"| VERIFY
```

### Failure handling and resumption

| Situation | Recovery strategy |
| --- | --- |
| Incomplete planning or Check A fails | Complete artifacts, acceptance criteria and scope; rerun `SD request ID A`. No implementation before passing |
| Task or final tests fail, time out, or review blocks | Diagnose, repair, retest and review within the current stage. Retry transient failures; fix actual defects first. The controller blocks and guides the next step; the agent retries instead of blindly rerunning automatically |
| Planning, rules, scope or declared checks change | `SD revise ID A` returns to DRAFT for revalidation. The current conservative implementation resets task progress and active evidence references, not worktree code |
| Candidate or preview changes after B passes | `SD revise ID B` retains A and completed tasks, returns to VERIFYING, and rechecks final evidence and isolated preview. It cannot change task scope |
| Archive interruption | Inspect the transaction via `SD next ID` and resume with the same `SD archive ID`. Only a verified zero-write transaction can exit safely for revision; do not reset after any writes |
| Context compaction, client change or session interruption | `SD next ID` reads persisted state and the next action. Normal handoff is `SD release ID` → `SD claim ID`; lost-session takeover requires separate authentication. Do not skip existing checks |
| New business ambiguity, material risk or necessary decision | Ask in conversation; continue the current stage or revise A according to the answer. A chat response cannot bypass quality checks |
| Further work after archival | Preserve the archive and receipt. Verify behavior-preserving local fixes under project rules; a new business contract requires a new change, not reopening an archived instance |

### Optional strict mode

Only new instances explicitly created with `--approval-mode strict` and legacy strict instances use independent approvals. A/B checks still run; after checks pass, the instance waits for authenticated human decisions in `AWAITING_A` and `AWAITING_B`. A approval enables implementation; B approval enables archive from `ACCEPTED`. Rejected or unconsumed revoked decisions, or scope-change requests, require the corresponding A/B revision and recheck. Default auto skips these waiting states; lost-session takeover authentication remains separate.

- **Authorization boundary**: Dedicated branches never implicitly grant `git commit`, `merge`, `push`, deploy, or cleanup permissions.
- **Lightweight exceptions**: Read-only Q&A, pure docs, pure styling, test-only changes, and low-risk behavior-preserving local edits do not enter the delivery workflow and are verified directly under project rules.

## External Dependencies

This repository **does not bundle or fork** upstream tools; they are read directly from your local environment and upgraded through their original channels.

### 1. Base Environment

| Dependency | Requirement | Notes |
| --- | --- | --- |
| **Python** | 3.9+ | Standard library only (no `pip` dependencies); entry scripts auto-probe `python3` → `python` (Windows also checks `py -3`) |
| **Git** | Modern version | Delivery write operations require a dedicated branch (not `main`, `master`, or detached HEAD); on Windows, pinning `openspec/**` to LF via `.gitattributes` is recommended |
| **Independent approval UI** | Selected by OS | **macOS**: Swift (AppKit + `LocalAuthentication`); **Linux desktop**: `tkinter` + `pkexec` (polkit); **Windows desktop**: `tkinter` + Windows Hello (PowerShell WinRT). Required only for strict approvals and forced takeover |

### Cross-Platform Compatibility

All clients share the automatic checks. The authentication backends below apply only to strict approvals and takeover of an unavailable owner. Global routing is unchanged.

| Platform | Installer | Locking / Links / Permissions | Approval Backend | Current Verification Status |
| --- | --- | --- | --- | --- |
| **macOS** | `install.sh` (`sh`/`bash`/`zsh`) | `fcntl.flock` / symlinks / `uid + 0700` | `Approval.swift` (AppKit + `LocalAuthentication`) | Automated regression tests, `swiftc -typecheck`, and `--check` passed; interactive OS auth dialog still requires manual desktop verification |
| **Linux** | `install.sh` (`sh`/`bash`/`zsh`) | `fcntl.flock` / symlinks / `uid + 0700` | `approval_linux.py` (`tkinter` + `pkexec` polkit, GUI session required) | Backend probing and shared approval-core unit tests passed; real `polkit` dialog pending Linux desktop verification |
| **Windows (WSL2, recommended)** | `install.sh` | Same as Linux (full POSIX) | Same as Linux (holds pending without GUI) | Recommended for full POSIX parity |
| **Windows (native)** | `install.ps1` (PowerShell 5.1+ / 7+) | `msvcrt.locking` / NTFS junction fallback without symlink privilege / best-effort `icacls` | `approval_windows.py` (`tkinter` + Windows Hello / `UserConsentVerifier`) | Backend probing and shared approval-core unit tests passed; `pwsh` syntax parsing and real Windows auth/locking pending native verification |

- **Python interpreter probing**: `install.sh`, `prepare_acceptance.sh`, and `Approval.swift` automatically fall back from `python3` to `python` (verifying `>= 3.9`); `install.ps1` checks `py -3` → `python3` → `python`. If your machine only provides `python` (3.9+), substitute `python` for `python3` in manual commands.
- **Line endings (Windows)**: Add `openspec/** text eol=lf` to `.gitattributes` to avoid byte-digest mismatches caused by `core.autocrlf`.
- **Windows runtime behavior**: File and subprocess I/O explicitly use UTF-8 with `PYTHONUTF8=1`; non-empty `HOME` is respected over `USERPROFILE`; npm `.cmd`/`.bat` shims (e.g. `openspec.cmd`) are resolved via `shutil.which`; Claude's global link supports NTFS junction fallback and rollback when symlink privilege is unavailable; `SD doctor` probes live Windows Hello (`UserConsentVerifier`) availability; tests using `--timezone` emit `timezoneWarning` because Windows child processes may ignore POSIX `TZ`. In auto mode verify the timezone explicitly inside the test framework.
- **Unavailable dependencies.** A missing authentication backend blocks only operations that need it. Without the optional sync skill, follow the instructions returned by `SD preview` inside the isolated copy.

### 2. Upstream Skill & Tool Dependencies

| External Tool | Level | Supported Range & Source | Role |
| --- | --- | --- | --- |
| **OpenSpec** | **Required** | CLI `2.4.2+` (2.x same-major) and native OpenSpec skills (`openspec`, `openspec-sync-specs`, `openspec-archive-change`, etc.); writes require repo-local `schema: spec-driven` | Main spec truth source, change artifacts, strict validation, sync semantics, and templates. Re-run `SD doctor` after upgrades |
| **Superpowers** | **Optional** | `7.1.0+` (7.x same-major from Claude Code Marketplace or Codex plugin cache) | On-demand TDD, debugging, review, and verification guides via `SD read superpowers:<name>`. **Missing, cross-major, or ambiguous caches degrade gracefully to built-in steps** |
| **grilling** | **Optional** | Prefers any user-installed copy; online `manage.py --sync` may fetch from `mattpocock/skills` to `~/.local/share/spec-delivery/grilling/SKILL.md` (refresh with `--update-grilling`) | Pre-A requirement clarification and design-tree interviews captured in `proposal.md` / `design.md`. **Offline or missing installs fall back to brief built-in clarification** |

### Division of Responsibilities

| Tool | Owns | Does NOT own (governed by spec-delivery & project rules) |
| --- | --- | --- |
| **grilling** | Clarifying unresolved business trade-offs and key constraints | Separate interview plans or replacing OpenSpec artifacts |
| **OpenSpec** | Spec contracts, delta validation, sync semantics, and templates | Approval authorization; merging before B happens only in an isolated copy |
| **Superpowers** | On-demand TDD / debugging / review / verification methods | Branching, worktrees, auto-commits, evidence cleanup, or `finishing-a-development-branch` |

## Installation & Multi-Client Setup

Two installation modes are supported: **global installation (recommended, shared across projects)** and **single-project linking (no global config changes)**.

### Option 1: Opt-In Global Installation (Recommended)

`./install.sh` **never silently modifies all clients**. Running it in an interactive terminal opens a menu so you can pick Claude Code, Codex, Antigravity, multiple clients, all, or single-project linking:

```bash
# Interactive client selection (leaves unselected clients untouched)
./install.sh --offline

# Or non-interactive explicit selection
./install.sh --clients codex --offline
./install.sh --clients claude,antigravity --offline
./install.sh --clients all --dry-run --offline   # preview only, no writes

# Verify deployment and upstream compatibility (--check reuses the last selection)
python3 -B "$HOME/.local/share/spec-delivery/manage.py" --check --offline
python3 -I -B "$HOME/.agents/skills/spec-delivery/scripts/sd.py" doctor
```

On native Windows PowerShell, use `.\install.ps1` with the same flags (e.g. `.\install.ps1 --clients codex --dry-run --offline`).

### Option 2: Single-Project Link / Direct `skill/` Placement

To avoid touching global config, link or copy the **`skill/` subdirectory** (not the repository root) into the target project's `skills/` directory:

```bash
# Link into .agents/skills/spec-delivery and .claude/skills/spec-delivery
./install.sh --project /path/to/your-project
# Equivalent to: python3 -B manage.py --link-project /path/to/your-project
```

Manual linking also works: `ln -s /path/to/spec-delivery/skill /path/to/your-project/.agents/skills/spec-delivery`.

> Note: `./install.sh --project` validates all parent directories and conflicts first. Existing files/directories, foreign symlinks, or symlinked parent directories fail with full rollback (never skipping, overwriting, or leaving partial state). When linking at a Git repo root, it writes a managed block into local `.git/info/exclude` (never modifying `.gitignore`).

### Global vs. Single-Project Comparison

| Dimension | Global Install (Recommended) | Single-Project Link / Direct `skill/` |
| --- | --- | --- |
| Scope | All projects for this user | Only the target project |
| Global routing (`CLAUDE.md` / `AGENTS.md`) | Managed marker block | Untouched |
| Suppress native `openspec*` / `superpowers:*` auto-discovery | Managed (Claude / Codex) | Untouched (invoke `/spec-delivery` or `$spec-delivery` explicitly) |
| Private `grilling` fetch & manager `--rollback` | Supported | Not included (external installs are still reused) |
| State & evidence store | `~/.local/state/spec-delivery/` | `~/.local/state/spec-delivery/` (keeps project repo clean) |

### Common Manager Flags

| Command | Purpose |
| --- | --- |
| `python3 -B manage.py --list` | Inspect managed client routes, native resources, Superpowers, and unmanaged user skills |
| `python3 -B manage.py --dry-run [--offline]` | Preview changes without writing (works with `--link-project`, `--update-grilling`, `--clients`) |
| `python3 -B manage.py --sync [--clients LIST] [--offline]` | Deploy to selected clients (`claude,codex,antigravity`, or `all`); reuses last selection if omitted; saves private backups |
| `python3 -B manage.py --link-project PATH [--dry-run]` | Validate parent boundaries and atomically link `skill/` into one project (writes `.git/info/exclude` at repo root; rolls back on error) |
| `python3 -B manage.py --check [--clients LIST] [--offline]` | Check pending sync drift and upstream script compatibility |
| `python3 -B manage.py --update-grilling [--dry-run]` | Update only the private `grilling` copy and backup (never touches client configs or user-owned installs) |
| `python3 -B manage.py --rollback` | Safely roll back using the latest valid backup (stops on manual edits, protocol mismatch, or active transactions) |

Managed locations (respects `CLAUDE_CONFIG_DIR` and `CODEX_HOME`):

- **Shared skill entry**: `~/.agents/skills/spec-delivery/`
- **Deployed manager & package**: `~/.local/share/spec-delivery/`
- **Claude Code**: `~/.claude/skills/spec-delivery` link, `~/.claude/CLAUDE.md` route block, and `skillOverrides` in `~/.claude/settings.json` (preserves your plugin switches and `off` entries)
- **Codex**: `~/.codex/AGENTS.md` route block and managed block in `~/.codex/config.toml`
- **Antigravity**: `~/.gemini/AGENTS.md` route block when `~/.gemini/` exists

Daily invocation:

- **Codex**: `$spec-delivery`
- **Claude Code**: `/spec-delivery`
- **Antigravity / natural language**: “follow the spec-delivery workflow…” (or “按交付流程处理……”)

> After initial setup or upstream plugin updates, verify startup injection, Plan mode, `/grill-me`, and skill auto-discovery in a fresh session. An existing session can start a new change after re-reading the latest `spec-delivery` skill; existing instances retain their original mode.

## End-to-End Quick Start

Define a portable shell function compatible with `zsh`, `bash`, and `sh` (avoid storing a multi-word command string in a variable):

```sh
# Global install
SD() {
  python3 -I -B "$HOME/.agents/skills/spec-delivery/scripts/sd.py" "$@"
}
# Single-project link:
# SD() { python3 -I -B ".agents/skills/spec-delivery/scripts/sd.py" "$@"; }
```

From the **root of your target Git repo** on a **dedicated branch**:

```sh
# 0. Inspect state or register a new change (in a plain terminal without client session vars, set once per terminal)
export SD_SESSION="$(uuidgen)"
SD next
SD new my-change --target src/label.mjs --target src/label.test.mjs

# 1. Fetch OpenSpec templates/rules step-by-step and write proposal / design / specs / tasks
SD plan my-change

# 2. Planning Check (A): validate the plan and scope
SD request my-change A
SD next my-change

# 3. Implement each task (example: Task 1.1)
SD test my-change 1.1 --red -- node --test src/label.test.mjs
# Verify the expected assertion failed, implement the change, then rerun it.
# The reviewer writes a verdict and findings in the review file.
SD test my-change 1.1 -- node --test src/label.test.mjs
SD package my-change                                          # optional: inspect diff package first
SD review my-change 1.1 --kind self --file .superpowers/sdd/review-1.1.md
SD done my-change 1.1

# 4. Final verification, isolated merge preview & Delivery Check (B) (re-run original command, or prove file coverage via JUnit/Jest report)
SD test my-change final -- node --test src/label.test.mjs
SD review my-change final --kind self --file .superpowers/sdd/review-final.md
SD preview my-change                                          # edit merged main specs only inside the returned copy directory
SD request my-change B
SD next my-change  # Verify READY_TO_ARCHIVE

# 5. Deterministic archive & audit
SD archive my-change
SD audit --change my-change
SD hook --install                                             # optional: install non-overwriting pre-commit hook
```

### Key Conventions

- **Report troubleshooting.** Prefer `node --test --test-reporter=spec` or TAP. Nonzero exits, empty or fully skipped runs, cancellations, inconsistent counts and unknown output cannot pass. Passing batches are checked separately. For unsupported output, generate fresh JUnit XML or Jest JSON and use `--report` as declared in `- Verify:`. A broader final command needs class or file coverage proof.
- **Session & ownership**: Ownership binds `source + client + session ID`. Write operations prefer `CODEX_THREAD_ID`, `ANTIGRAVITY_CONVERSATION_ID`, or `CLAUDE_CODE_SESSION_ID` (also accepts `CLAUDE_SESSION_ID`) (conflicting multiple client vars error explicitly). In a plain terminal, run `export SD_SESSION="$(uuidgen)"` and reuse it within that terminal (never copy fixed IDs across terminals; `SD_CLIENT` may also be set). Normal handoff uses `SD release ID` → `SD claim ID`; crashed sessions use `SD claim ID --request-takeover` via the approval queue.
- **`- Verify:` declarations in `tasks.md`**: Each task checkbox needs at least one non-static `- Verify:` JSON declaration, e.g.:
  ```markdown
  - Verify: {"command":["mvn","test"],"timezone":"UTC","reports":["target/surefire-reports/TEST-*.xml"],"classes":["example.LabelTest"]}
  ```
  Static checks may be declared separately with `"static":true`, which cannot replace actual tests.
- **`--mode` review gate semantics**: Default `--mode inline` allows `--kind self` or `independent`. `--mode sdd` requires `--kind independent` on every task and `final` (enforces the review gate only; it does not launch Superpowers' end-to-end executor).
- **`SD revise ID A/B`**: `revise A` incrementally keeps existing `--target`, `--input`, `--generated`, `--also`, `--exclude`, and `--mode` (use `--reset-scope` only to clear and redefine everything; use `--refresh-baseline` when protected paths changed solely due to other approved archives). `revise B` preserves A and re-verifies the candidate/preview (scope/mode/baseline flags are rejected with a hint to use `revise A`; truly untouched zero-write `ARCHIVING` transactions can also exit safely after strict verification).

## Repository Structure

```text
spec-delivery/
├── install.sh                    # POSIX (sh/bash/zsh) global install / single-project link entry
├── install.ps1                   # Windows PowerShell install / single-project link entry
├── manage.py                     # Preview, deploy, project linking, check, grilling update, backup & rollback
├── README.md                     # Chinese documentation (default)
├── README.en.md                  # English documentation
├── MAINTENANCE.md                # Maintenance, isolated acceptance, troubleshooting & rollback guide (Chinese)
├── LICENSE                       # MITNC-1.0 license
├── .gitignore                    # Ignores local iterations/ and runtime caches
├── skill/
│   ├── SKILL.md                  # Shared skill entry
│   ├── agents/openai.yaml        # Skill display metadata
│   ├── references/
│   │   ├── baseline.md           # Baseline & current-spec verification rules
│   │   ├── plan.md               # Artifacts, task table, and - Verify: specification
│   │   └── run.md                # Cross-session resume, test, review, preview & archive flow
│   └── scripts/
│       ├── sd.py                 # Main controller CLI
│       ├── state.py              # Project/instance state, file locks & workspace snapshots
│       ├── identity.py           # Persistent random repo identity, duplicate check & history links
│       ├── platform_compat.py    # Cross-platform shim (locks, permissions, atomic writes, junctions, backends)
│       ├── approval.py           # Quality snapshots and strict approvals
│       ├── approval_core.py      # Shared desktop approval queue core (no CLI approve flags)
│       ├── approval_linux.py     # Linux desktop approval queue (tkinter + polkit/pkexec)
│       ├── approval_windows.py   # Windows desktop approval queue (tkinter + Windows Hello)
│       ├── Approval.swift        # macOS independent approval queue (AppKit + LocalAuthentication)
│       ├── native.py             # Upstream dependency probing & compatibility fingerprints
│       ├── check.py              # OpenSpec delta, scenario mapping & task table validator
│       ├── evidence.py           # Test runner, report parser, diff package & review binding
│       ├── archive.py            # Isolated merge preview, deterministic apply & recovery
│       └── audit.py              # Protected-path Git audit & pre-commit hook
└── tests/
    ├── test_delivery.py          # Isolated temp-HOME automated test suite (not deployed)
    ├── test_quality.py           # Automatic checks and compatibility tests
    ├── test_identity.py          # Stable repo identity, cross-history audit & relink tests
    └── prepare_acceptance.sh     # Real macOS approval-queue acceptance fixture script
```

> Note: A local `iterations/` directory, if present, stores private planning/review notes and is ignored via `.gitignore`.

## Security Model & Boundaries

- **Local state directory**: Runtime data lives in `~/.local/state/spec-delivery/` (`0700`), with `approvals/` (state, events, snapshots, evidence), `queue/` (requests), and `authority/` (decisions written by the approval UI).
- **No plaintext credentials or self-approval flags**: Rejects common credential parameters (`password=`, `api_key=`, `access_token=`, `secret=`). Keep logs and review records redacted.
- **Same-UID threat boundary**: Because the approval UI and controller share the login user, scripts stop normal-path skips, self-approvals, cache tampering, and missed tests, but cannot prevent a same-UID process with write permissions from modifying files directly, replacing validators, or bypassing local Git hooks. For stronger tamper resistance, pair with remote independent CI verification and protected branch rules.

## Testing & Maintenance

All 54 tests (35 existing regressions, 8 automatic quality-gate tests, and 11 repository-identity/cross-history-audit tests) passed in an independent macOS rerun. Real Codex and Claude Code CLIs read automatic gate state using simulated model requests. Full acceptance on the Antigravity GUI, mobile clients, and native Linux / Windows machines remains to be verified.

```bash
python3 -B tests/test_delivery.py -v
python3 -B tests/test_quality.py -v
python3 -B tests/test_identity.py -v
swiftc -typecheck skill/scripts/Approval.swift
sh -n install.sh && bash -n install.sh && zsh -n install.sh
```

See [MAINTENANCE.md](MAINTENANCE.md) for real-machine acceptance (`tests/prepare_acceptance.sh`), isolated install drills, upgrade checks, and rollback procedures.

## License

Licensed under the **MIT + NO CLAUDE License (MITNC-1.0)** (`LicenseRef-MITNC-1.0`). See [LICENSE](LICENSE) for full terms.
