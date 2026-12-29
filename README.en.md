# spec-delivery

[中文](README.md) | **[English](README.en.md)**

> **A production-grade workflow integrating OpenSpec, Superpowers, and grilling** — using **Spec as the Single Source of Truth** for multi-agent AI coding (**Claude Code**, **Codex**, **Antigravity**), designed to be reliable, auditable, and resumable across sessions.

It unifies **OpenSpec** (main specs and delta contracts), optional **Superpowers** (TDD, debugging, and review methodology), and optional **grilling** (design-tree requirement clarification) behind a single lightweight delivery controller so that every design decision, scope boundary, and acceptance criterion stays anchored to controlled specs. A normal contract change requires only two human confirmations through an independent approval channel: **A (approve implementation)** and **B (accept candidate and authorize one-shot sync & archive)**. Git commit, merge, push, release, and cleanup always require separate user authorization.

> [!NOTE]
> **Upstream upgrade compatibility**: This tool neither forks nor bundles upstream source code; it integrates through version checks and live capability probing.
> - **Minor / body updates**: Same-major updates (OpenSpec `2.x` ≥ `2.4.2`, Superpowers `7.x` ≥ `7.1.0`) and grilling body updates are allowed automatically once `SD doctor` passes, without interrupting in-flight changes (if planning instructions change, `revise A` is prompted before requesting Gate A).
> - **Cross-major / breaking changes**: OpenSpec major bumps or CLI JSON protocol changes pause safely and ask for adaptation; incompatible optional Superpowers / grilling degrade with warnings and do not block core delivery. Run `SD doctor` after upgrading upstream (re-run `--sync` if upstream adds new skill names).

> Detailed operations, isolated acceptance, and rollback instructions are in [MAINTENANCE.md](MAINTENANCE.md) (Chinese).

## Problems Solved

| Pain point | How spec-delivery handles it |
| --- | --- |
| Models treat "keep going" as pre-authorization for later versions or pass self-computed digests | Removes self-approval flags such as `--approved` / `--accepted`; every approval can only be written after user authentication in an independent approval queue |
| Progress and approvals are lost across sessions, context compaction, or client switches | Persists state, events, snapshots, evidence, and approval references under `~/.local/state/spec-delivery/`; new sessions resume and check ownership via `SD next` |
| Main specs are edited first and change files are backfilled into `archive/` later | Records baseline and protected-path snapshots on creation; merges semantically in an ignored isolated preview copy and freezes bytes before B; applies approved bytes deterministically after B and verifies with `SD audit` |
| Upstream tool orchestration conflicts or minor plugin updates disrupt in-flight changes | `SD read` loads method bodies on demand with stage constraints; plugin hashes are audit-only and compatible updates pass via `SD doctor` probing |

## Key Features

- **Single state-guided entry (`SD next [ID]`)**: Read-only and bounded compact output (instance, stage, ownership, evidence integrity counts, `nextCheck`, and the next executable command), with `--details --offset --limit` pagination for large backlogs. Discovers unfinished `ARCHIVING` transactions without arguments (with `archivingOwners`), quotes `queue` safely for the shell alongside structured `queueArgv`, and never leaks unregistered templates during `DRAFT`.
- **Controlled on-demand method loading & capability matrix (`SD read` / `SD doctor`)**: `SD read --change` shares real-time stage computation with `SD next` (explicitly flagging unverified state on drift). Bodies over 16,000 characters show a size advisory, heading outline, and on-demand flags (`--section` / `--offset` / `--limit` / `--full`) instead of flooding context. `SD doctor` reports a five-stage `capabilities` matrix (`planning`, `implement`, `sync`, `approval`, `archive`).
- **Independent approval queue (`skill/scripts/Approval.swift` and desktop backends)**: Opened manually by the user; verifies OS authentication per decision on macOS (`LocalAuthentication`), lists pending requests newest-first, double-checks inspected contents before and after authentication, and supports defer (reopen), reject, revoke (for unarchived decisions), and takeover requests.
- **Commit-free diff review**: Generates per-task and full-change diff packages (`SD package`) from task-start and approved-baseline snapshots without forcing intermediate commits or deleting `.superpowers/sdd/` evidence.
- **Snapshot-bound test and review evidence**: Declares acceptance checks via `- Verify:` JSON lines in `tasks.md`; `SD test` captures logs, exit codes, and JUnit XML / Jest JSON details. Multi-batch output is parsed per independent batch (zero-test, all-skipped, and failed batches block; multiple passing batches require manual review). At `final`, a broader command only satisfies a narrower rule when reported `classes` or `files` prove coverage. Historical typos or exploratory failures do not permanently poison acceptance.
- **Preflight and deterministic archive**: `SD preview` merges main specs in a Git-ignored isolated copy inside the workspace; `SD request B` validates and freezes the bytes; `SD archive` acquires an exclusive worktree lock, runs full-repo strict validation preflight and a second pre-write check, applies only approved bytes, and supports crash recovery. Truly untouched (zero-write) `ARCHIVING` transactions can exit safely via `SD revise`; once any write or move has occurred, resetting is forbidden.
- **Protected-path audit and Git hook**: `SD audit` inspects Git diffs under `openspec/specs/` and `openspec/changes/` and verifies receipt-expected main specs (no false positives on ordinary code or doc commits). Supports `--change`, `--since`, and `--staged` (index-level check for touched archive receipts), with a non-overwriting `SD hook --install` for `pre-commit`.
- **Multi-client management and strict installers**: `manage.py`, POSIX `install.sh`, and Windows `install.ps1` maintain the shared skill entry `~/.agents/skills/spec-delivery/` and managed route blocks for Claude Code, Codex, and Antigravity, with opt-in client selection, zero-write dry runs, isolated `--update-grilling`, parent-validated atomic project linking with rollback, and safe rollback of global syncs.

## Delivery State Machine

```mermaid
flowchart LR
    NEW["Unregistered"] -->|SD new| DRAFT["DRAFT<br/>SD plan"]
    DRAFT -->|SD request A| WAIT_A["AWAITING_A<br/>Approval queue"]
    WAIT_A -->|Approve A| IMPL["IMPLEMENTING<br/>test / review / done"]
    WAIT_A -->|Reject / revoke / rescope| DRAFT
    IMPL -->|All tasks done| VERIFY["VERIFYING<br/>final evidence & preview"]
    VERIFY -->|SD request B| WAIT_B["AWAITING_B<br/>Approval queue"]
    WAIT_B -->|Approve B| ACC["ACCEPTED<br/>SD archive"]
    WAIT_B -->|Reject / revoke| VERIFY
    WAIT_B -->|rescope| DRAFT
    ACC -->|SD archive| ARCH["ARCHIVING<br/>Apply & recover"]
    ARCH -->|Verified| DONE["ARCHIVED<br/>SD audit"]
```

- **Only two human approvals on the happy path**: Gate A approves the implementation plan; Gate B accepts the frozen candidate and authorizes a one-shot spec sync and archive from the preview.
- **Authorization boundary**: Dedicated branches never implicitly grant `git commit`, `merge`, `push`, deploy, or cleanup permissions.
- **Lightweight exceptions**: Read-only Q&A, pure docs, pure styling, test-only changes, and low-risk behavior-preserving local edits do not enter the delivery workflow and are verified directly under project rules.

## External Dependencies

This repository **does not bundle or fork** upstream tools; they are read directly from your local environment and upgraded through their original channels.

### 1. Base Environment

| Dependency | Requirement | Notes |
| --- | --- | --- |
| **Python** | 3.9+ | Standard library only (no `pip` dependencies); entry scripts auto-probe `python3` → `python` (Windows also checks `py -3`) |
| **Git** | Modern version | Delivery write operations require a dedicated branch (not `main`, `master`, or detached HEAD); on Windows, pinning `openspec/**` to LF via `.gitattributes` is recommended |
| **Independent approval UI** | Selected by OS | **macOS**: Swift (AppKit + `LocalAuthentication`); **Linux desktop**: `tkinter` + `pkexec` (polkit); **Windows desktop**: `tkinter` + Windows Hello (PowerShell WinRT). When missing, `SD doctor` reports `blocked(...)` and holds at awaiting approval |

### Cross-Platform Compatibility

All platform differences live inside the installers and `skill/scripts/platform_compat.py` with **zero increase to permanent model context (`SKILL.md` and global routing `RULE` remain untouched)**.

| Platform | Installer | Locking / Links / Permissions | Approval Backend | Current Verification Status |
| --- | --- | --- | --- | --- |
| **macOS** | `install.sh` (`sh`/`bash`/`zsh`) | `fcntl.flock` / symlinks / `uid + 0700` | `Approval.swift` (AppKit + `LocalAuthentication`) | 35/35 automated tests, `swiftc -typecheck`, and `--check` passed; interactive OS auth dialog still requires manual desktop verification |
| **Linux** | `install.sh` (`sh`/`bash`/`zsh`) | `fcntl.flock` / symlinks / `uid + 0700` | `approval_linux.py` (`tkinter` + `pkexec` polkit, GUI session required) | Backend probing and shared approval-core unit tests passed; real `polkit` dialog pending Linux desktop verification |
| **Windows (WSL2, recommended)** | `install.sh` | Same as Linux (full POSIX) | Same as Linux (holds pending without GUI) | Recommended for full POSIX parity |
| **Windows (native)** | `install.ps1` (PowerShell 5.1+ / 7+) | `msvcrt.locking` / NTFS junction fallback without symlink privilege / best-effort `icacls` | `approval_windows.py` (`tkinter` + Windows Hello / `UserConsentVerifier`) | Backend probing and shared approval-core unit tests passed; `pwsh` syntax parsing and real Windows auth/locking pending native verification |

- **Python interpreter probing**: `install.sh`, `prepare_acceptance.sh`, and `Approval.swift` automatically fall back from `python3` to `python` (verifying `>= 3.9`); `install.ps1` checks `py -3` → `python3` → `python`. If your machine only provides `python` (3.9+), substitute `python` for `python3` in manual commands.
- **Line endings (Windows)**: Add `openspec/** text eol=lf` to `.gitattributes` to avoid byte-digest mismatches caused by `core.autocrlf`.
- **Windows runtime behavior**: File and subprocess I/O explicitly use UTF-8 with `PYTHONUTF8=1`; non-empty `HOME` is respected over `USERPROFILE`; npm `.cmd`/`.bat` shims (e.g. `openspec.cmd`) are resolved via `shutil.which`; Claude's global link supports NTFS junction fallback and rollback when symlink privilege is unavailable; `SD doctor` probes live Windows Hello (`UserConsentVerifier`) availability; tests using `--timezone` emit `timezoneWarning` and require manual review because Windows child processes may ignore POSIX `TZ`.
- **Degradation policy**: Without a GUI session or OS authentication backend, `SD doctor` reports `blocked(...)` and pauses at the awaiting-approval stage. It never downgrades to a terminal `y/n` prompt or unauthenticated loopback HTTP. When optional `openspec-sync-specs` is absent, `SD preview` directs merging inside the isolated copy using the returned `specs`/`archive` instructions instead.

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

> After initial setup or upstream plugin updates, verify startup injection, Plan mode, `/grill-me`, and skill auto-discovery in a fresh session.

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

# 2. Request Gate A (supports incremental scope/mode updates via revise A)
SD request my-change A
# User opens the independent approval queue and authenticates:
swift "$HOME/.agents/skills/spec-delivery/scripts/Approval.swift"
# Single-project link:
# swift ".agents/skills/spec-delivery/scripts/Approval.swift"

# 3. Implement each task (example: Task 1.1)
SD test my-change 1.1 --red -- node --test src/label.test.mjs
SD test my-change 1.1 -- node --test src/label.test.mjs
SD package my-change                                          # optional: inspect diff package first
SD review my-change 1.1 --kind self --file .superpowers/sdd/review-1.1.md
SD done my-change 1.1

# 4. Final verification & isolated merge preview (re-run original command, or prove file coverage via JUnit/Jest report)
SD test my-change final --report target/junit.xml -- node --test --test-reporter=junit --test-reporter-destination=target/junit.xml
SD review my-change final --kind self --file .superpowers/sdd/review-final.md
SD preview my-change                                          # edit merged main specs only inside the returned copy directory
SD request my-change B
# User reviews and authorizes archive in the independent approval queue

# 5. Deterministic archive & audit
SD archive my-change
SD audit --change my-change
SD hook --install                                             # optional: install non-overwriting pre-commit hook
```

### Key Conventions

- **Session & ownership**: Ownership binds `source + client + session ID`. Write operations prefer `CODEX_THREAD_ID`, `ANTIGRAVITY_CONVERSATION_ID`, or `CLAUDE_SESSION_ID` (conflicting multiple client vars error explicitly). In a plain terminal, run `export SD_SESSION="$(uuidgen)"` and reuse it within that terminal (never copy fixed IDs across terminals; `SD_CLIENT` may also be set). Normal handoff uses `SD release ID` → `SD claim ID`; crashed sessions use `SD claim ID --request-takeover` via the approval queue.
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
│       ├── platform_compat.py    # Cross-platform shim (locks, permissions, atomic writes, junctions, backends)
│       ├── approval.py           # Read-only decision lookup & request submission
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
    └── prepare_acceptance.sh     # Real macOS approval-queue acceptance fixture script
```

> Note: A local `iterations/` directory, if present, stores private planning/review notes and is ignored via `.gitignore`.

## Security Model & Boundaries

- **Local state directory**: Runtime data lives in `~/.local/state/spec-delivery/` (`0700`), with `approvals/` (state, events, snapshots, evidence), `queue/` (requests), and `authority/` (decisions written by the approval UI).
- **No plaintext credentials or self-approval flags**: Rejects common credential parameters (`password=`, `api_key=`, `access_token=`, `secret=`). Keep logs and review records redacted.
- **Same-UID threat boundary**: Because the approval UI and controller share the login user, scripts stop normal-path skips, self-approvals, cache tampering, and missed tests, but cannot prevent a same-UID process with write permissions from modifying files directly, replacing validators, or bypassing local Git hooks. For stronger tamper resistance, pair with remote independent CI verification and protected branch rules.

## Testing & Maintenance

```bash
python3 -B tests/test_delivery.py -v
swiftc -typecheck skill/scripts/Approval.swift
sh -n install.sh && bash -n install.sh && zsh -n install.sh
```

See [MAINTENANCE.md](MAINTENANCE.md) for real-machine acceptance (`tests/prepare_acceptance.sh`), isolated install drills, upgrade checks, and rollback procedures.

## License

Licensed under the **MIT + NO CLAUDE License (MITNC-1.0)** (`LicenseRef-MITNC-1.0`). See [LICENSE](LICENSE) for full terms.
