"""仓库身份稳定性、跨历史审计与安全重关联测试。

使用隔离临时 HOME 和临时 Git 仓库，通过真实 sd.py 与 OpenSpec CLI 验证，
不 mock 审计判定本身。
"""

import concurrent.futures
import json
import os
import shutil
import stat
import subprocess
import sys
import unittest
from pathlib import Path

import test_delivery as fixture

COMMAND = ["node", "--test", "--test-reporter=spec", "check.test.mjs"]

PROD_H0 = """# 商品

## Purpose

维护商家商品基本资料、价格与售卖状态，供商家端与消费端读取。商品标题、规格、库存和上下架状态须保持一致且可追溯。

## Requirements

### Requirement: 商品基础信息

系统 SHALL 展示商品基础信息。

#### Scenario: 读取商品详情
- **WHEN** 用户打开商品详情
- **THEN** 返回商品基础信息
"""

PROD_DELTA_1 = """## MODIFIED Requirements

### Requirement: 商品基础信息

系统 SHALL 展示商品基础信息与库存状态。

#### Scenario: 读取商品详情
- **WHEN** 用户打开商品详情
- **THEN** 返回商品基础信息与库存状态
"""

PROD_H1 = PROD_H0.replace(
    "系统 SHALL 展示商品基础信息。\n\n#### Scenario: 读取商品详情\n- **WHEN** 用户打开商品详情\n- **THEN** 返回商品基础信息",
    "系统 SHALL 展示商品基础信息与库存状态。\n\n#### Scenario: 读取商品详情\n- **WHEN** 用户打开商品详情\n- **THEN** 返回商品基础信息与库存状态",
)

PROD_DELTA_2 = """## MODIFIED Requirements

### Requirement: 商品基础信息

系统 SHALL 展示商品基础信息、库存状态与写入安全保障。

#### Scenario: 读取商品详情
- **WHEN** 用户打开商品详情
- **THEN** 返回商品基础信息、库存状态与写入安全保障
"""

PROD_H2 = PROD_H1.replace(
    "系统 SHALL 展示商品基础信息与库存状态。\n\n#### Scenario: 读取商品详情\n- **WHEN** 用户打开商品详情\n- **THEN** 返回商品基础信息与库存状态",
    "系统 SHALL 展示商品基础信息、库存状态与写入安全保障。\n\n#### Scenario: 读取商品详情\n- **WHEN** 用户打开商品详情\n- **THEN** 返回商品基础信息、库存状态与写入安全保障",
)

INV_DELTA_1 = """## ADDED Requirements

### Requirement: 无限库存

系统 SHALL 支持将商品设置为无限库存。

#### Scenario: 设置无限库存
- **WHEN** 商家开启无限库存
- **THEN** 消费端可正常下单且不扣减库存
"""

INV_H1 = """# 库存

## Purpose

管理商品库存数量及无限库存模式，保证消费端下单与商家端库存展示保持一致，并支持商家按商品维度按需切换库存策略。

## Requirements

### Requirement: 无限库存

系统 SHALL 支持将商品设置为无限库存。

#### Scenario: 设置无限库存
- **WHEN** 商家开启无限库存
- **THEN** 消费端可正常下单且不扣减库存
"""

OTHER_DELTA_0 = """## ADDED Requirements

### Requirement: 门店公告

系统 SHALL 展示门店公告。

#### Scenario: 查看公告
- **WHEN** 用户访问门店主页
- **THEN** 显示门店公告
"""

OTHER_H0 = """# 门店

## Purpose

展示门店基础信息与营业公告，让消费端用户在进入门店主页时及时了解门店当前营业状态、重要通知与服务提示内容。

## Requirements

### Requirement: 门店公告

系统 SHALL 展示门店公告。

#### Scenario: 查看公告
- **WHEN** 用户访问门店主页
- **THEN** 显示门店公告
"""

EXTRA_DELTA_3 = """## ADDED Requirements

### Requirement: 运费说明

系统 SHALL 展示运费说明。

#### Scenario: 查看运费
- **WHEN** 用户查看下单页
- **THEN** 显示运费说明
"""

EXTRA_H3 = """# 运费

## Purpose

说明下单时运费计算口径、配送范围与免运费门槛规则，帮助消费端用户在提交订单前清楚了解最终费用构成与适用条件。

## Requirements

### Requirement: 运费说明

系统 SHALL 展示运费说明。

#### Scenario: 查看运费
- **WHEN** 用户查看下单页
- **THEN** 显示运费说明
"""


def make_test_js(expected):
    return (
        "import test from 'node:test';\n"
        "import assert from 'node:assert/strict';\n"
        "import {readFileSync} from 'node:fs';\n"
        f"test('check', () => assert.equal(readFileSync('state.txt', 'utf8'), {expected!r}));\n"
    )


def replace_git_dir_to_change_inode(repo):
    """通过真实复制替换 .git 目录模拟文件系统重建/设备或 inode 变化，路径与 Git 历史完全不变。"""
    git_dir = repo / ".git"
    old_ino = git_dir.stat().st_ino
    backup = repo.parent / (repo.name + ".git-copy-tmp")
    trash = repo.parent / (repo.name + ".git-old-tmp")
    idx = 0
    while trash.exists():
        idx += 1
        trash = repo.parent / f"{repo.name}.git-old-tmp-{idx}"
    if backup.exists():
        shutil.rmtree(backup)
    shutil.copytree(git_dir, backup, symlinks=True)
    git_dir.rename(trash)
    backup.rename(git_dir)
    new_ino = git_dir.stat().st_ino
    if new_ino == old_ino:
        backup2 = repo.parent / (repo.name + ".git-copy-tmp2")
        if backup2.exists():
            shutil.rmtree(backup2)
        shutil.copytree(git_dir, backup2, symlinks=True)
        git_dir.rename(repo.parent / f"{repo.name}.git-old-tmp-extra-{idx}")
        backup2.rename(git_dir)
        new_ino = git_dir.stat().st_ino
    assert new_ino != old_ino, f"expected different inode, got {old_ino}"
    return old_ino, new_ino


def snapshot_bytes(root):
    root = Path(root)
    if not root.exists():
        return {}
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and not p.is_symlink()
    }


def legacy_id_for_git_dir(common_dir):
    sys.path.insert(0, str(fixture.SD.parent))
    import identity

    return identity.legacy_repository(Path(common_dir).resolve())


def rewrite_project_to_legacy(store, old_project, new_project):
    """在测试夹具中构造真正的旧版 st_dev/st_ino 项目目录（不修改生产逻辑）。"""
    old_dir = store / "approvals" / old_project
    new_dir = store / "approvals" / new_project
    assert old_dir.is_dir() and not new_dir.exists()
    shutil.move(str(old_dir), str(new_dir))
    (new_dir / "identity.json").unlink(missing_ok=True)
    for fp in new_dir.rglob("*.json"):
        text = fp.read_text(encoding="utf-8")
        if old_project in text:
            data = json.loads(text)
            if isinstance(data, dict):
                def patch(obj):
                    if isinstance(obj, dict):
                        out = {}
                        for k, v in obj.items():
                            out[k] = new_project if v == old_project else patch(v)
                        if "digest" in out and isinstance(out.get("request"), str) and "gate" in out:
                            pass
                        return out
                    if isinstance(obj, list):
                        return [patch(x) for x in obj]
                    return obj
                fp.write_text(json.dumps(patch(data), ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
    # 重新计算快照摘要与关联 request/queue/authority 引用，保证夹具收据密码学完全自洽。
    sys.path.insert(0, str(fixture.SD.parent))
    from native import signature

    for inst_dir in new_dir.iterdir():
        if not inst_dir.is_dir() or inst_dir.name in ("index", "worktrees"):
            continue
        state_path = inst_dir / "state.json"
        if not state_path.is_file():
            continue
        s = json.loads(state_path.read_text(encoding="utf-8"))
        for gate in list(s.get("requests", {})):
            req = s["requests"][gate]
            uid = req["request"]
            snap_path = inst_dir / "snapshots" / (uid + ".json")
            snap_data = json.loads(snap_path.read_text(encoding="utf-8"))
            if gate == "B" and "A" in s["requests"]:
                snap_data["a"] = s["requests"]["A"]
            snap_path.write_text(json.dumps(snap_data, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
            req["digest"] = signature(snap_data)
            req["project"] = new_project
            app_path = inst_dir / "approvals" / (uid + ".json")
            if app_path.is_file():
                app_path.write_text(json.dumps(req, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
            q_path = store / "queue" / (uid + ".json")
            if q_path.is_file():
                q_path.write_text(json.dumps(req, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
            auth_path = store / "authority" / (uid + ".json")
            if auth_path.is_file():
                auth = json.loads(auth_path.read_text(encoding="utf-8"))
                auth["request"] = req
                auth_path.write_text(json.dumps(auth, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
        state_path.write_text(json.dumps(s, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")


class RepoIdentityBase(unittest.TestCase):
    def setUp(self):
        if not shutil.which("node"):
            self.skipTest("需要 Node")
        case = fixture.Delivery()
        case.strict_by_default = False
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.case = case
        self.repo = case.repo
        self.home = case.home
        self.store = case.store
        self.sd = case.sd
        self.env = case.env
        fixture.put(self.repo / "openspec/specs/catalog/product/spec.md", PROD_H0)
        fixture.put(self.repo / "state.txt", "v0")
        self.git("add", ".")
        self.git("commit", "-qm", "初始商品规格")
        self.base_commit = self.git("rev-parse", "HEAD")

    def execute(self, *args, cwd=None, env=None, ok=True):
        p = subprocess.run(
            args,
            cwd=cwd or self.repo,
            env=env or self.env,
            capture_output=True,
            text=True,
            timeout=90,
        )
        self.assertEqual(p.returncode == 0, ok, (args, p.stdout[-800:], p.stderr[-800:]))
        self.assertNotIn("Traceback", p.stderr)
        return p.stdout if ok else p.stderr

    def git(self, *args, cwd=None):
        return self.execute("git", *args, cwd=cwd).strip()

    def sd_cmd(self, *args, cwd=None, env=None, ok=True):
        out = self.execute(sys.executable, "-I", "-B", str(self.sd), *args, cwd=cwd, env=env, ok=ok)
        return json.loads(out) if ok else out

    def create_and_archive_change(self, name, specs_deltas, merged_specs, state_val, strict=False, cwd=None, env=None):
        root = cwd or self.repo
        new_args = ["new", name, "--target", "check.test.mjs", "--target", "state.txt"]
        if strict:
            new_args += ["--approval-mode", "strict"]
        res_new = self.sd_cmd(*new_args, cwd=root, env=env)
        inst_id = res_new["instance"]
        change_dir = root / "openspec/changes" / name

        ac_lines = []
        ac_idx = 1
        caps = sorted(specs_deltas.keys())
        for cap in caps:
            body = specs_deltas[cap]
            cur_req = None
            for line in body.splitlines():
                if line.startswith("### Requirement: "):
                    cur_req = line[len("### Requirement: ") :].strip()
                elif line.startswith("#### Scenario: ") and cur_req:
                    sc = line[len("#### Scenario: ") :].strip()
                    ac_lines.append(f"- AC-{ac_idx:02d} | {cap} | {cur_req} | {sc}")
                    ac_idx += 1
        ac_refs = " ".join(f"AC-{i:02d}" for i in range(1, ac_idx))
        cap_bullets = "\n".join(f"- `{c}`: 变更能力" for c in caps)
        artifacts = {
            "proposal.md": (
                f"## Why\n\n业务变更 {name}。\n\n## What Changes\n\n- 更新 {name}\n\n"
                f"## Capabilities\n\n### Modified Capabilities\n{cap_bullets}\n\n## Impact\n\n仅更新测试与规格。\n"
            ),
            "design.md": f"## Decisions\n\n实施 {name}。\n",
            "tasks.md": (
                "# Tasks\n\n## Global Constraints\n\n"
                + "\n".join(ac_lines)
                + f"\n\n## 1. 实施\n\n### Task 1.1: 实现并验证 {name}\n\n"
                + f"- [ ] 1.1 {ac_refs} 完成实现并验证。\n"
                + f"- Verify: {json.dumps(dict(command=COMMAND))}\n"
            ),
        }
        while True:
            info = self.sd_cmd("plan", name, cwd=root, env=env)
            if "artifactId" not in info:
                break
            aid = info["artifactId"]
            if aid == "specs":
                for cap, body in specs_deltas.items():
                    fixture.put(change_dir / "specs" / cap / "spec.md", body)
            else:
                fixture.put(change_dir / f"{aid}.md", artifacts[f"{aid}.md"])

        req_a = self.sd_cmd("request", name, "A", cwd=root, env=env)
        if strict:
            fixture.put(
                self.store / "authority" / (req_a["request"] + ".json"),
                json.dumps(dict(request=req_a, decision="approved", note="严格测试批准 A")),
            )
        fixture.put(root / "check.test.mjs", make_test_js(state_val))
        self.sd_cmd("test", name, "1.1", "--red", "--", *COMMAND, cwd=root, env=env)
        fixture.put(root / "state.txt", state_val)
        self.sd_cmd("test", name, "1.1", "--", *COMMAND, cwd=root, env=env)
        pkg = self.sd_cmd("package", name, cwd=root, env=env)
        fixture.put(root / "target/review.md", f"Result: PASS\n核验 {name} 代码与测试断言。")
        self.sd_cmd(
            "review", name, "1.1", "--kind", "self", "--snapshot", pkg["snapshot"],
            "--file", "target/review.md", cwd=root, env=env,
        )
        self.sd_cmd("done", name, "1.1", cwd=root, env=env)
        self.sd_cmd("test", name, "final", "--", *COMMAND, cwd=root, env=env)
        pkg_f = self.sd_cmd("package", name, cwd=root, env=env)
        fixture.put(root / "target/review-final.md", f"Result: PASS\n核验 {name} 最终快照。")
        self.sd_cmd(
            "review", name, "final", "--kind", "self", "--snapshot", pkg_f["snapshot"],
            "--file", "target/review-final.md", cwd=root, env=env,
        )
        prev = self.sd_cmd("preview", name, cwd=root, env=env)
        copy_dir = Path(prev["copy"])
        for rel_spec, content in merged_specs.items():
            fixture.put(copy_dir / "openspec/specs" / rel_spec, content)
        req_b = self.sd_cmd("request", name, "B", cwd=root, env=env)
        if strict:
            fixture.put(
                self.store / "authority" / (req_b["request"] + ".json"),
                json.dumps(dict(request=req_b, decision="approved", note="严格测试批准 B")),
            )
        arch = self.sd_cmd("archive", name, cwd=root, env=env)
        self.assertEqual(arch["stage"], "ARCHIVED")
        return dict(project=req_a["project"], instance=inst_id, requestA=req_a, requestB=req_b, archive=arch)

    def make_split_legacy_history(self):
        """构造无 marker 的旧版分裂历史：P1（strict C0 + auto C1），P2（auto C2 续改同一规格）。"""
        c0 = self.create_and_archive_change(
            "store-notice",
            {"catalog/other": OTHER_DELTA_0},
            {"catalog/other/spec.md": OTHER_H0},
            "v0-strict",
            strict=True,
        )
        c1 = self.create_and_archive_change(
            "merchant-product-ops-and-unlimited-stock",
            {"catalog/product": PROD_DELTA_1, "catalog/inventory": INV_DELTA_1},
            {"catalog/product/spec.md": PROD_H1, "catalog/inventory/spec.md": INV_H1},
            "v1",
        )
        marker = self.repo / ".git/spec-delivery-id"
        self.assertTrue(marker.is_file())
        m1 = c1["project"]
        marker.unlink()
        p1 = legacy_id_for_git_dir(self.repo / ".git")
        rewrite_project_to_legacy(self.store, m1, p1)

        replace_git_dir_to_change_inode(self.repo)
        # 暂时移开 p1 目录以模拟旧版控制器按新 inode 找不到 p1 后继续创建 p2 的历史现场。
        p1_dir = self.store / "approvals" / p1
        p1_stash = self.case.base / f"stash-{p1}"
        shutil.move(str(p1_dir), str(p1_stash))
        try:
            c2 = self.create_and_archive_change(
                "correct-merchant-product-save-and-write-safety",
                {"catalog/product": PROD_DELTA_2},
                {"catalog/product/spec.md": PROD_H2},
                "v2",
            )
            m2 = c2["project"]
            marker.unlink()
            p2 = legacy_id_for_git_dir(self.repo / ".git")
            self.assertNotEqual(p1, p2)
            rewrite_project_to_legacy(self.store, m2, p2)
        finally:
            if p1_stash.exists():
                shutil.move(str(p1_stash), str(p1_dir))
        return p1, p2, c0, c1, c2


class RepoIdentityTests(RepoIdentityBase):
    def test_legacy_split_preview_apply_idempotent_audit_and_next(self):
        p1, p2, _, _, _ = self.make_split_legacy_history()

        # 修复前在旧版无关联状态下，两条原生 audit 均失败。
        err1 = self.sd_cmd(
            "audit", "--change", "merchant-product-ops-and-unlimited-stock",
            "--since", self.base_commit, ok=False,
        )
        self.assertIn("没有登记记录", err1)
        err2 = self.sd_cmd(
            "audit", "--change", "correct-merchant-product-save-and-write-safety",
            "--since", self.base_commit, ok=False,
        )
        self.assertIn("catalog/product/spec.md", err2)
        self.assertIn("缺少匹配的登记或批准结果", err2)

        # 未关联历史存在时，SD new 必须阻断并提示先 relink。
        new_err = self.sd_cmd("new", "blocked-before-relink", ok=False)
        self.assertIn("SD relink", new_err)
        self.assertFalse((self.repo / ".git/spec-delivery-id").exists())

        before_p1 = snapshot_bytes(self.store / "approvals" / p1)
        before_p2 = snapshot_bytes(self.store / "approvals" / p2)
        before_q = snapshot_bytes(self.store / "queue")
        before_a = snapshot_bytes(self.store / "authority")

        # 只读预览：零写入。
        prev = self.sd_cmd("relink")
        self.assertEqual(prev["mode"], "preview")
        self.assertFalse(prev["markerExists"])
        self.assertEqual(prev["rejected"], [])
        self.assertEqual({e["sourceProject"] for e in prev["eligible"]}, {p1, p2})
        self.assertFalse((self.repo / ".git/spec-delivery-id").exists())

        # 应用关联：生成新随机 marker 与 history-links.json，原记录逐字节不变。
        applied = self.sd_cmd("relink", "--apply")
        self.assertTrue(applied["applied"])
        self.assertTrue(applied["markerCreated"])
        marker = self.repo / ".git/spec-delivery-id"
        self.assertTrue(marker.is_file())
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(marker.stat().st_mode), 0o600)
        new_proj = applied["project"]
        self.assertNotIn(new_proj, (p1, p2))
        self.assertEqual(snapshot_bytes(self.store / "approvals" / p1), before_p1)
        self.assertEqual(snapshot_bytes(self.store / "approvals" / p2), before_p2)
        self.assertEqual(snapshot_bytes(self.store / "queue"), before_q)
        self.assertEqual(snapshot_bytes(self.store / "authority"), before_a)

        # 幂等重跑。
        again = self.sd_cmd("relink", "--apply")
        self.assertFalse(again["applied"])
        self.assertEqual(again["project"], new_proj)
        self.assertEqual({e["sourceProject"] for e in again["alreadyLinked"]}, {p1, p2})

        # 原生 audit 与 --since / --staged 全部通过。
        for args in (
            ("audit", "--change", "store-notice", "--since", self.base_commit),
            ("audit", "--change", "merchant-product-ops-and-unlimited-stock", "--since", self.base_commit),
            ("audit", "--change", "correct-merchant-product-save-and-write-safety", "--since", self.base_commit),
            ("audit", "--since", self.base_commit),
        ):
            res = self.sd_cmd(*args)
            self.assertEqual(res["result"], "通过")
        self.git("add", "openspec")
        self.assertEqual(self.sd_cmd("audit", "--staged")["result"], "通过")

        # SD next 可只读查看已关联的 ARCHIVED 实例。
        nxt1 = self.sd_cmd("next", "merchant-product-ops-and-unlimited-stock")
        self.assertEqual(nxt1["stage"], "ARCHIVED")
        self.assertTrue(nxt1["linked"])
        nxt2 = self.sd_cmd("next", "correct-merchant-product-save-and-write-safety")
        self.assertEqual(nxt2["stage"], "ARCHIVED")
        self.assertTrue(nxt2["linked"])

        # 新建变更使用新 marker 标识。
        c3 = self.create_and_archive_change(
            "shipping-note",
            {"catalog/shipping": EXTRA_DELTA_3},
            {"catalog/shipping/spec.md": EXTRA_H3},
            "v3",
        )
        self.assertEqual(c3["project"], new_proj)
        self.assertEqual(self.sd_cmd("audit", "--since", self.base_commit)["result"], "通过")

    def test_marker_survives_inode_change_and_repo_move(self):
        c1 = self.create_and_archive_change(
            "merchant-product-ops-and-unlimited-stock",
            {"catalog/product": PROD_DELTA_1},
            {"catalog/product/spec.md": PROD_H1},
            "v1",
        )
        proj = c1["project"]

        # 1. inode 变化后 marker 不变，audit 仍通过。
        replace_git_dir_to_change_inode(self.repo)
        self.assertEqual(self.sd_cmd("audit", "--since", self.base_commit)["result"], "通过")

        # 2. 携带 marker 移动仓库目录后 identity.json 自动更新并记录 previousCommonDirs。
        moved = self.case.base / "repo-moved"
        self.repo.rename(moved)
        self.repo = moved
        self.assertEqual(self.sd_cmd("audit", "--since", self.base_commit, cwd=moved)["result"], "通过")
        c2 = self.create_and_archive_change(
            "correct-merchant-product-save-and-write-safety",
            {"catalog/product": PROD_DELTA_2},
            {"catalog/product/spec.md": PROD_H2},
            "v2",
            cwd=moved,
        )
        self.assertEqual(c2["project"], proj)
        ident = json.loads((self.store / "approvals" / proj / "identity.json").read_text(encoding="utf-8"))
        self.assertEqual(ident["commonDir"], str((moved / ".git").resolve()))
        self.assertIn("previousCommonDirs", ident)

        # 3. 旧版无 marker 仓库移动：须显式 --from --allow-moved 才能关联。
        (moved / ".git/spec-delivery-id").unlink()
        legacy_p = legacy_id_for_git_dir(moved / ".git")
        rewrite_project_to_legacy(self.store, proj, legacy_p)
        moved2 = self.case.base / "repo-moved-again"
        moved.rename(moved2)
        self.assertEqual(self.sd_cmd("relink", cwd=moved2)["eligible"], [])
        rej = self.sd_cmd("relink", "--from", legacy_p, cwd=moved2)
        self.assertEqual(len(rej["rejected"]), 1)
        self.assertIn("--allow-moved", rej["rejected"][0]["reason"])
        self.sd_cmd("relink", "--from", legacy_p, "--allow-moved", "--apply", cwd=moved2)
        self.assertEqual(self.sd_cmd("audit", "--since", self.base_commit, cwd=moved2)["result"], "通过")

    def test_multiple_worktrees_shared_marker_and_active_isolation(self):
        c1 = self.create_and_archive_change(
            "merchant-product-ops-and-unlimited-stock",
            {"catalog/product": PROD_DELTA_1},
            {"catalog/product/spec.md": PROD_H1},
            "v1",
        )
        proj = c1["project"]
        self.git("add", ".")
        self.git("commit", "-qm", "归档 c1")
        wt2 = self.case.base / "wt-second"
        self.git("worktree", "add", "-q", "-b", "feat/wt2", str(wt2))

        env2 = dict(self.env, SD_SESSION="wt2-session")
        res2 = self.sd_cmd("new", "wt2-change", cwd=wt2, env=env2)
        self.assertEqual(res2["instance"], res2["instance"])
        state2 = json.loads(
            (self.store / "approvals" / proj / res2["instance"] / "state.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state2["project"], proj)
        self.assertEqual(self.sd_cmd("audit", "--since", self.base_commit, cwd=wt2)["result"], "通过")

        # 无 marker 旧项目在活动 worktree 有未归档实例时，拒绝 relink。
        (self.repo / ".git/spec-delivery-id").unlink()
        legacy_p = legacy_id_for_git_dir(self.repo / ".git")
        rewrite_project_to_legacy(self.store, proj, legacy_p)
        prev = self.sd_cmd("relink", "--from", legacy_p)
        self.assertEqual(len(prev["rejected"]), 1)
        self.assertIn("未归档在途实例", prev["rejected"][0]["reason"])
        self.sd_cmd("relink", "--from", legacy_p, "--apply", ok=False)

        # 若该在途实例属于已不存在的其他根目录，relink 跳过它并仅关联 ARCHIVED，绝不当成当前授权。
        shutil.rmtree(wt2)
        self.git("worktree", "prune")
        prev2 = self.sd_cmd("relink", "--from", legacy_p)
        self.assertEqual(prev2["rejected"], [])
        self.assertEqual(len(prev2["eligible"]), 1)
        self.assertEqual(prev2["eligible"][0]["instanceCount"], 1)
        self.assertEqual(len(prev2["eligible"][0]["skippedOtherRootActive"]), 1)
        self.sd_cmd("relink", "--from", legacy_p, "--apply")
        self.sd_cmd("next", "wt2-change", ok=False)

    def test_separate_clone_and_duplicate_marker_rejected(self):
        c1 = self.create_and_archive_change(
            "merchant-product-ops-and-unlimited-stock",
            {"catalog/product": PROD_DELTA_1},
            {"catalog/product/spec.md": PROD_H1},
            "v1",
        )
        orig_proj = c1["project"]
        self.git("add", ".")
        self.git("commit", "-qm", "归档 c1")

        # 同名、同 remote URL、同分支、同 HEAD 的独立 clone。
        origin = self.case.base / "origin.git"
        self.git("clone", "--bare", "-q", str(self.repo), str(origin))
        self.git("remote", "add", "origin", str(origin))
        clone_parent = self.case.base / "clone-dir"
        clone_parent.mkdir()
        clone_repo = clone_parent / self.repo.name
        self.execute("git", "clone", "-q", str(origin), str(clone_repo))
        self.git("checkout", "-q", "feat/example", cwd=clone_repo)

        # 独立 clone 应拒绝关联原活动仓库的 project（即使显式 --from --allow-moved）。
        prev = self.sd_cmd("relink", "--from", orig_proj, "--allow-moved", cwd=clone_repo)
        self.assertEqual(len(prev["rejected"]), 1)
        self.sd_cmd("relink", "--from", orig_proj, "--allow-moved", "--apply", cwd=clone_repo, ok=False)

        # 独立 clone 新建变更获得完全不同的随机 project ID。
        clone_new = self.sd_cmd("new", "clone-change", cwd=clone_repo)
        clone_proj = json.loads((clone_repo / ".git/spec-delivery-id").read_text(encoding="utf-8"))["id"]
        self.assertNotEqual(clone_proj, orig_proj)
        self.assertTrue(clone_new["instance"])

        # 若人工把原仓库 marker 复制到独立 clone，所有操作必须 fail-closed。
        shutil.copy2(self.repo / ".git/spec-delivery-id", clone_repo / ".git/spec-delivery-id")
        err = self.sd_cmd("next", cwd=clone_repo, ok=False)
        self.assertIn("重复仓库身份标识", err)
        self.sd_cmd("audit", cwd=clone_repo, ok=False)
        self.sd_cmd("relink", cwd=clone_repo, ok=False)

    def test_concurrent_init_and_relink_lock(self):
        wt2 = self.case.base / "wt-conc"
        self.git("worktree", "add", "-q", "-b", "feat/conc", str(wt2))

        def run_new(pair):
            cwd, name, sess = pair
            env = dict(self.env, SD_SESSION=sess)
            return self.sd_cmd("new", name, cwd=cwd, env=env)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futs = [
                pool.submit(run_new, (self.repo, "conc-a", "sess-a")),
                pool.submit(run_new, (wt2, "conc-b", "sess-b")),
            ]
            results = [f.result() for f in futs]
        self.assertEqual(len(results), 2)
        marker_id = json.loads((self.repo / ".git/spec-delivery-id").read_text(encoding="utf-8"))["id"]
        for r in results:
            sf = self.store / "approvals" / marker_id / r["instance"] / "state.json"
            self.assertTrue(sf.is_file())

        # relink 排他锁被占用时并发 --apply 报“有未结束的操作，禁止抢占”。
        sys.path.insert(0, str(self.sd.parent))
        import identity

        with identity.acquire_named_lock(self.store, "relink", timeout=0.5):
            lock_err = self.sd_cmd("relink", "--apply", ok=False)
            self.assertIn("有未结束的操作", lock_err)

    def test_tamper_forged_revoked_wrong_baseline_conflict_and_rollback(self):
        p1, p2, c0, c1, _ = self.make_split_legacy_history()

        # 1. 非法 --from 路径越界/格式错误。
        for bad_from in ("../escape", "abc", p1.upper()):
            self.sd_cmd("relink", "--from", bad_from, ok=False)

        # 2. 篡改 completed.json -> relink 拒绝。
        comp1 = self.store / "approvals" / p1 / c1["instance"] / "completed.json"
        orig_comp1 = comp1.read_bytes()
        comp1.write_text("{}", encoding="utf-8")
        self.assertEqual(len(self.sd_cmd("relink", "--from", p1)["rejected"]), 1)
        comp1.write_bytes(orig_comp1)

        # 3. 归档前已撤回决定 -> relink 拒绝。
        auth0 = self.store / "authority" / (c0["requestB"]["request"] + ".json")
        orig_auth0 = auth0.read_bytes()
        a0 = json.loads(orig_auth0)
        a0["decision"] = "revoked"
        a0["time"] = "2000-01-01T00:00:00+00:00"
        auth0.write_text(json.dumps(a0), encoding="utf-8")
        self.assertEqual(len(self.sd_cmd("relink", "--from", p1)["rejected"]), 1)
        auth0.write_bytes(orig_auth0)

        # 4. 错误基线提交（孤儿分支 / 不存在 commit）。
        state1 = self.store / "approvals" / p1 / c1["instance"] / "state.json"
        orig_state1 = state1.read_bytes()
        s1 = json.loads(orig_state1)
        s1["base"] = "0" * 40
        state1.write_text(json.dumps(s1), encoding="utf-8")
        self.assertEqual(len(self.sd_cmd("relink", "--from", p1)["rejected"]), 1)
        state1.write_bytes(orig_state1)

        # 5. 只读 .git 导致 relink --apply 失败回滚，不留孤立 STORE/<new_id>。
        if sys.platform != "win32" and os.getuid() != 0:
            before_dirs = {p.name for p in (self.store / "approvals").iterdir()}
            git_dir = self.repo / ".git"
            old_mode = stat.S_IMODE(git_dir.stat().st_mode)
            try:
                git_dir.chmod(0o555)
                self.sd_cmd("relink", "--apply", ok=False)
            finally:
                git_dir.chmod(old_mode)
            after_dirs = {p.name for p in (self.store / "approvals").iterdir()}
            self.assertEqual(after_dirs, before_dirs)
            self.assertFalse((self.repo / ".git/spec-delivery-id").exists())

        # 6. 正常关联后篡改源 state.json -> audit 必须 fail-closed。
        applied = self.sd_cmd("relink", "--apply")
        new_proj = applied["project"]
        state1.write_bytes(orig_state1 + b"\n")
        self.sd_cmd("audit", "--change", "merchant-product-ops-and-unlimited-stock", ok=False)
        state1.write_bytes(orig_state1)
        self.assertEqual(self.sd_cmd("audit", "--since", self.base_commit)["result"], "通过")

        # 7. 冲突映射：另一项目已关联 p1 时，本仓库尝试再关联 p1 必须拒绝。
        other_repo = self.case.base / "other-repo"
        other_repo.mkdir()
        self.git("init", "-q", "-b", "feat/other", cwd=other_repo)
        self.git("config", "user.name", "t", cwd=other_repo)
        self.git("config", "user.email", "t@example.invalid", cwd=other_repo)
        fixture.put(other_repo / "a.txt", "x")
        self.git("add", ".", cwd=other_repo)
        self.git("commit", "-qm", "init", cwd=other_repo)
        rej = self.sd_cmd("relink", "--from", p1, "--allow-moved", cwd=other_repo)
        self.assertEqual(len(rej["rejected"]), 1)
        self.assertIn("冲突映射", rej["rejected"][0]["reason"])

        # 8. 级联关联（源项目自身有 history-links.json）必须拒绝。
        self.assertIn("级联关联", self.sd_cmd("relink", "--from", new_proj, "--allow-moved", cwd=other_repo)["rejected"][0]["reason"])

        # 9. 错误 --since 提交必须拒绝。
        self.sd_cmd("audit", "--since", "0" * 40, ok=False)

    def test_corrupted_symlink_dir_and_bad_perm_marker(self):
        marker = self.repo / ".git/spec-delivery-id"
        # 损坏 JSON
        marker.write_text("{corrupt", encoding="utf-8")
        if sys.platform != "win32":
            marker.chmod(0o600)
        self.assertIn("损坏", self.sd_cmd("next", ok=False))
        self.assertEqual(marker.read_text(encoding="utf-8"), "{corrupt")
        marker.unlink()

        # 符号链接
        target = self.case.base / "fake-marker"
        target.write_text(json.dumps({"version": 1, "id": "a" * 64}), encoding="utf-8")
        marker.symlink_to(target)
        self.assertIn("链接", self.sd_cmd("next", ok=False))
        marker.unlink()

        # 目录
        marker.mkdir()
        self.assertIn("损坏", self.sd_cmd("next", ok=False))
        marker.rmdir()

        # POSIX 权限过宽 (0o644)
        if sys.platform != "win32":
            marker.write_text(json.dumps({"version": 1, "id": "a" * 64}), encoding="utf-8")
            marker.chmod(0o644)
            self.assertIn("权限", self.sd_cmd("next", ok=False))
            marker.unlink()

    def test_archiving_transaction_blocks_relink(self):
        c1 = self.create_and_archive_change(
            "merchant-product-ops-and-unlimited-stock",
            {"catalog/product": PROD_DELTA_1},
            {"catalog/product/spec.md": PROD_H1},
            "v1",
        )
        proj = c1["project"]
        (self.repo / ".git/spec-delivery-id").unlink()
        legacy_p = legacy_id_for_git_dir(self.repo / ".git")
        rewrite_project_to_legacy(self.store, proj, legacy_p)

        # 模拟一个未完成 ARCHIVING 事务状态。
        tx_uid = "f" * 32
        tx_dir = self.store / "approvals" / legacy_p / tx_uid
        tx_dir.mkdir(parents=True, mode=0o700)
        (tx_dir / "state.json").write_text(
            json.dumps(
                dict(
                    protocol=3,
                    project=legacy_p,
                    instance=tx_uid,
                    id="unfinished-tx",
                    root=str(self.repo),
                    branch="feat/example",
                    base=self.base_commit,
                    stage="ARCHIVING",
                )
            ),
            encoding="utf-8",
        )
        prev = self.sd_cmd("relink", "--from", legacy_p)
        self.assertEqual(len(prev["rejected"]), 1)
        self.assertIn("未完成归档事务", prev["rejected"][0]["reason"])

    def test_unreachable_side_branch_audit_and_corrupted_sibling_links(self):
        """回归 P1/P2：旁支分支归档不得在主线通过 --staged/--since；损坏的他仓 history-links.json 阻断冲突认领。"""
        # 在旁支分支创建并归档 side-change（其基线提交不在主线分支可达历史中）。
        self.git("checkout", "-q", "-b", "feat/side")
        fixture.put(self.repo / "side-only.txt", "side")
        self.git("add", "side-only.txt")
        self.git("commit", "-qm", "旁支独有提交")
        side_base = self.git("rev-parse", "HEAD")
        side_c = self.create_and_archive_change(
            "side-change",
            {"catalog/shipping": EXTRA_DELTA_3},
            {"catalog/shipping/spec.md": EXTRA_H3},
            "v-side",
        )
        side_proj = side_c["project"]
        self.git("add", ".")
        self.git("commit", "-qm", "旁支归档 side-change")
        side_tip = self.git("rev-parse", "HEAD")
        side_dest = side_c["archive"]["archive"]
        side_spec_bytes = (self.repo / "openspec/specs/catalog/shipping/spec.md").read_bytes()
        side_arch_files = {
            p.relative_to(self.repo / side_dest).as_posix(): p.read_bytes()
            for p in sorted((self.repo / side_dest).rglob("*"))
            if p.is_file()
        }

        # 切回主线（不含 side_base），把 side_proj 转为无 marker 旧项目并关联到新 marker。
        self.git("checkout", "-q", "feat/example")
        (self.repo / ".git/spec-delivery-id").unlink()
        legacy_side = legacy_id_for_git_dir(self.repo / ".git")
        rewrite_project_to_legacy(self.store, side_proj, legacy_side)
        applied = self.sd_cmd("relink", "--from", legacy_side, "--apply")
        self.assertTrue(applied["applied"])
        main_proj = applied["project"]

        # P1-a：在主线暂存 side-change 的主规格与归档目录，audit --staged 必须拒绝！
        spec_target = self.repo / "openspec/specs/catalog/shipping/spec.md"
        spec_target.parent.mkdir(parents=True, exist_ok=True)
        spec_target.write_bytes(side_spec_bytes)
        for rel, data in side_arch_files.items():
            fp = self.repo / side_dest / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_bytes(data)
        self.git("add", "openspec")
        err_staged = self.sd_cmd("audit", "--staged", ok=False)
        self.assertIn("缺少匹配的登记或批准结果", err_staged)

        # P1-b：在主线提交该改动后，audit --since <base> 必须拒绝（side_base 不可达于该 commit）！
        self.git("commit", "-qm", "主线误带入旁支归档")
        err_since = self.sd_cmd("audit", "--since", self.base_commit, ok=False)
        self.assertIn("缺少匹配的登记或批准结果", err_since)
        self.git("reset", "--hard", "-q", self.base_commit)

        # P2：若另一仓库的 history-links.json 损坏，冲突检测必须 fail-closed（不得放行认领）。
        other_repo = self.case.base / "other-conflict-repo"
        other_repo.mkdir()
        self.git("init", "-q", "-b", "feat/other", cwd=other_repo)
        self.git("config", "user.name", "t", cwd=other_repo)
        self.git("config", "user.email", "t@example.invalid", cwd=other_repo)
        fixture.put(other_repo / "a.txt", "x")
        self.git("add", ".", cwd=other_repo)
        self.git("commit", "-qm", "init", cwd=other_repo)
        links_file = self.store / "approvals" / main_proj / "history-links.json"
        orig_links = links_file.read_bytes()
        links_file.write_text("{broken-json", encoding="utf-8")
        try:
            rej = self.sd_cmd("relink", "--from", legacy_side, "--allow-moved", cwd=other_repo)
            self.assertEqual(len(rej["rejected"]), 1)
            self.assertIn("history-links.json", rej["rejected"][0]["reason"])
        finally:
            links_file.write_bytes(orig_links)
        # 确认 side_base/side_tip 引用无误（防止 unused 变量）。
        self.assertNotEqual(side_base, self.base_commit)
        self.assertTrue(side_tip)

    def test_p1_forged_marker_missing_identity_and_linked_source_rejected(self):
        """回归 P1：伪造 marker（无登记、随机 ID、已关联旧 ID、原仓删/毁 marker）均不得绕过 relink 串仓。"""
        c1 = self.create_and_archive_change(
            "merchant-product-ops-and-unlimited-stock",
            {"catalog/product": PROD_DELTA_1},
            {"catalog/product/spec.md": PROD_H1},
            "v1",
        )
        orig_marker_proj = c1["project"]
        self.git("add", ".")
        self.git("commit", "-qm", "归档 c1")
        orig_marker = self.repo / ".git/spec-delivery-id"
        orig_marker.unlink()
        old_id = legacy_id_for_git_dir(self.repo / ".git")
        rewrite_project_to_legacy(self.store, orig_marker_proj, old_id)
        old_ident = self.store / "approvals" / old_id / "identity.json"
        self.assertFalse(old_ident.exists())

        # 1. 复现银月反例：clone + 伪造 {version:1, id:old_id} (0600) 必须全命令拒绝且不补写 identity.json。
        clone_dir = self.case.base / "p1-forged-clone"
        self.execute("git", "clone", "-q", str(self.repo), str(clone_dir))
        self.git("checkout", "-q", "feat/example", cwd=clone_dir)
        self.sd_cmd(
            "audit", "--change", "merchant-product-ops-and-unlimited-stock",
            "--since", self.base_commit, cwd=clone_dir, ok=False,
        )
        clone_marker = clone_dir / ".git/spec-delivery-id"
        clone_marker.write_text(json.dumps({"version": 1, "id": old_id}), encoding="utf-8")
        if sys.platform != "win32":
            clone_marker.chmod(0o600)
        for bad_args in (
            ("audit", "--change", "merchant-product-ops-and-unlimited-stock", "--since", self.base_commit),
            ("next",),
            ("next", "merchant-product-ops-and-unlimited-stock"),
            ("new", "forged-new"),
            ("relink",),
            ("relink", "--apply"),
        ):
            err = self.sd_cmd(*bad_args, cwd=clone_dir, ok=False)
            self.assertIn("缺少有效的本地身份登记", err)
        self.assertFalse(old_ident.exists())

        # 2. 伪造不存在的随机 64 位 hex marker 同样 fail-closed，不自动补写。
        fake_id = "e" * 64
        clone_marker.write_text(json.dumps({"version": 1, "id": fake_id}), encoding="utf-8")
        if sys.platform != "win32":
            clone_marker.chmod(0o600)
        for bad_args in (("audit",), ("next",), ("new", "fake-new")):
            err = self.sd_cmd(*bad_args, cwd=clone_dir, ok=False)
            self.assertIn("缺少有效的本地身份登记", err)
        self.assertFalse((self.store / "approvals" / fake_id).exists())
        clone_marker.unlink()

        # 3. 合法 relink 原仓库后，即使有人给旧 sourceProject 塞入 identity.json，作为直接 marker 仍拒绝。
        applied = self.sd_cmd("relink", "--apply")
        self.assertTrue(applied["applied"])
        new_proj = applied["project"]
        self.assertEqual(
            self.sd_cmd("audit", "--change", "merchant-product-ops-and-unlimited-stock", "--since", self.base_commit)["result"],
            "通过",
        )
        old_ident.write_text(
            json.dumps({"version": 1, "project": old_id, "commonDir": str((clone_dir / ".git").resolve())}),
            encoding="utf-8",
        )
        if sys.platform != "win32":
            old_ident.chmod(0o600)
        clone_marker.write_text(json.dumps({"version": 1, "id": old_id}), encoding="utf-8")
        if sys.platform != "win32":
            clone_marker.chmod(0o600)
        err_linked = self.sd_cmd("audit", cwd=clone_dir, ok=False)
        self.assertIn("已关联", err_linked)
        self.sd_cmd("next", cwd=clone_dir, ok=False)
        old_ident.unlink()
        clone_marker.unlink()

        # 4. 复制合法 marker 到 clone，同时删除或损坏原仓 marker：冲突检测仍须拦截（不依赖旧 marker 相等）。
        shutil.copy2(self.repo / ".git/spec-delivery-id", clone_marker)
        orig_marker_bytes = (self.repo / ".git/spec-delivery-id").read_bytes()
        try:
            # 4a. 原仓 marker 被删除，但原 commonDir 仍为活动 Git 仓库。
            (self.repo / ".git/spec-delivery-id").unlink()
            err_del = self.sd_cmd("audit", cwd=clone_dir, ok=False)
            self.assertIn("重复仓库身份标识", err_del)
            # 4b. 原仓 marker 被损坏。
            (self.repo / ".git/spec-delivery-id").write_text("{corrupt", encoding="utf-8")
            if sys.platform != "win32":
                (self.repo / ".git/spec-delivery-id").chmod(0o600)
            err_bad = self.sd_cmd("audit", cwd=clone_dir, ok=False)
            self.assertIn("重复仓库身份标识", err_bad)
        finally:
            (self.repo / ".git/spec-delivery-id").write_bytes(orig_marker_bytes)
            if sys.platform != "win32":
                (self.repo / ".git/spec-delivery-id").chmod(0o600)

        # 5. 已登记仓库自身的 identity.json 被删后，next/audit/new/relink --apply 全部拒绝且不补写。
        new_ident = self.store / "approvals" / new_proj / "identity.json"
        orig_new_ident = new_ident.read_bytes()
        new_ident.unlink()
        try:
            for bad_args in (("next",), ("audit",), ("new", "missing-ident"), ("relink", "--apply")):
                self.assertIn("缺少有效的本地身份登记", self.sd_cmd(*bad_args, ok=False))
            self.assertFalse(new_ident.exists())
        finally:
            new_ident.write_bytes(orig_new_ident)
            if sys.platform != "win32":
                new_ident.chmod(0o600)
        self.assertEqual(self.sd_cmd("audit", "--since", self.base_commit)["result"], "通过")

    def test_p2_fifo_nonblocking_and_atomic_publish(self):
        """回归 P2：FIFO 元数据/锁文件在 3 秒内非阻塞拒绝；POSIX create_only 原子发布且支持无硬链接回退。"""
        if sys.platform == "win32" or not hasattr(os, "mkfifo"):
            self.skipTest("仅 POSIX 验证 mkfifo 与 O_NONBLOCK")

        def run_bounded(*args):
            p = subprocess.run(
                [sys.executable, "-I", "-B", str(self.sd), *args],
                cwd=self.repo,
                env=self.env,
                capture_output=True,
                text=True,
                timeout=3,
            )
            self.assertNotEqual(p.returncode, 0, (args, p.stdout, p.stderr))
            self.assertNotIn("Traceback", p.stderr)
            return p.stderr

        # 1. FIFO at .git/spec-delivery-id
        marker = self.repo / ".git/spec-delivery-id"
        os.mkfifo(marker, 0o600)
        self.assertIn("损坏", run_bounded("next"))
        self.assertIn("损坏", run_bounded("audit"))
        self.assertIn("损坏", run_bounded("relink"))
        marker.unlink()

        # 2. 创建合法仓库与归档后，分别用 FIFO 替换 identity.json、history-links.json、state.json、locks/relink.lock。
        c1 = self.create_and_archive_change(
            "merchant-product-ops-and-unlimited-stock",
            {"catalog/product": PROD_DELTA_1},
            {"catalog/product/spec.md": PROD_H1},
            "v1",
        )
        proj = c1["project"]
        proj_dir = self.store / "approvals" / proj

        ident = proj_dir / "identity.json"
        orig_ident = ident.read_bytes()
        ident.unlink()
        os.mkfifo(ident, 0o600)
        self.assertIn("损坏", run_bounded("next"))
        self.assertIn("损坏", run_bounded("audit"))
        ident.unlink()
        ident.write_bytes(orig_ident)
        ident.chmod(0o600)

        links = proj_dir / "history-links.json"
        os.mkfifo(links, 0o600)
        self.assertIn("损坏", run_bounded("audit"))
        links.unlink()

        sf = proj_dir / c1["instance"] / "state.json"
        orig_sf = sf.read_bytes()
        sf.unlink()
        os.mkfifo(sf, 0o600)
        self.assertIn("损坏", run_bounded("next", "merchant-product-ops-and-unlimited-stock"))
        self.assertIn("损坏", run_bounded("audit"))
        sf.unlink()
        sf.write_bytes(orig_sf)
        sf.chmod(0o600)

        relink_lock = self.store / "locks/relink.lock"
        relink_lock.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        relink_lock.unlink(missing_ok=True)
        os.mkfifo(relink_lock, 0o600)
        self.assertIn("类型异常", run_bounded("relink", "--apply"))
        relink_lock.unlink()

        # 3. 验证 POSIX atomic_write_bytes(create_only=True)：优先 os.link 原子发布，冲突不覆盖，EOPNOTSUPP 安全回退。
        import errno
        from unittest import mock

        sys.path.insert(0, str(self.sd.parent))
        import platform_compat

        target = self.case.base / "atomic-create-test.json"
        with mock.patch("os.link", wraps=os.link) as link_spy:
            platform_compat.atomic_write_bytes(target, b'{"ok":1}\n', create_only=True, mode=0o600)
            self.assertTrue(link_spy.called)
        self.assertEqual(target.read_bytes(), b'{"ok":1}\n')
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        with self.assertRaises(FileExistsError):
            platform_compat.atomic_write_bytes(target, b'{"bad":2}\n', create_only=True, mode=0o600)
        self.assertEqual(target.read_bytes(), b'{"ok":1}\n')

        fallback_target = self.case.base / "atomic-fallback-test.json"
        with mock.patch("os.link", side_effect=OSError(errno.EOPNOTSUPP, "no hardlink")):
            platform_compat.atomic_write_bytes(fallback_target, b'{"fb":1}\n', create_only=True, mode=0o600)
        self.assertEqual(fallback_target.read_bytes(), b'{"fb":1}\n')
        self.assertEqual(stat.S_IMODE(fallback_target.stat().st_mode), 0o600)



if __name__ == "__main__":
    unittest.main()
