"""样包关系迁移端到端测试（仅用标准库，自行拉起 uvicorn，使用临时 SQLite）。

运行（在 backend 目录下）：
    python -I tests/e2e_sample_package_migration.py

覆盖：
  旧编号查询保留、旧工作台继续送检、先签实物后补报、超时只看待回执、
  同送检号补报幂等、同一实际样包去重、未知回执待核不算通过、
  新旧格式同一签收校对、下一步确认指引、暂停/回切后原签收回溯与旧档可查。
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
PORT = int(os.environ.get("E2E_PORT", "8023"))
BASE = f"http://127.0.0.1:{PORT}"

_passed = 0


def check(condition: bool, label: str) -> None:
    global _passed
    if not condition:
        raise AssertionError(label)
    _passed += 1
    print(f"  PASS  {label}")


def request(method: str, path: str, payload: dict | None = None,
            expect_error: int | None = None):
    # 对查询串中的非 ASCII 字段（如中文筛选条件）做百分号编码
    if "?" in path:
        head, query = path.split("?", 1)
        path = head + "?" + urllib.parse.quote(query, safe="=&%")
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read().decode())
            if expect_error is not None:
                raise AssertionError(f"{path} 预期 {expect_error}，却成功返回")
            return body
    except urllib.error.HTTPError as exc:
        if expect_error is None:
            raise
        check(exc.code == expect_error, f"{path} 返回预期状态码 {expect_error}")
        return json.loads(exc.read().decode())


def wait_health(proc: subprocess.Popen) -> None:
    for _ in range(60):
        if proc.poll() is not None:
            raise RuntimeError("服务进程提前退出")
        try:
            with urllib.request.urlopen(BASE + "/api/health", timeout=2) as resp:
                if json.loads(resp.read().decode()).get("ok"):
                    return
        except Exception:
            time.sleep(0.5)
    raise RuntimeError("服务启动超时")


def action(module: str, entry_id: int, act: str):
    return request("POST", f"/api/{module}/{entry_id}/actions", {"action": act})


def main() -> None:
    tmp = tempfile.mkdtemp(prefix="e2e_mig_")
    db_path = Path(tmp) / "e2e.sqlite3"
    env = dict(os.environ, WORKBENCH_DB=str(db_path))
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", str(PORT)],
        cwd=BACKEND, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        wait_health(proc)
        print("== 0. 旧格式基线 ==")
        st = request("GET", "/api/sample-package-migration/status")
        check(st["state"] == "legacy" and st["packages"] == 0, "初始为 legacy 且无样包关系")

        # 旧查询字段在迁移前可用
        s03 = request("GET", "/api/soil_sample_tag?样品编号=SAMPLE-0003&size=50")
        check(any(r["样品编号"] == "SAMPLE-0003" and r["id"] == 3 for r in s03["items"]),
              "旧查询字段「样品编号=SAMPLE-0003」迁移前可查，记录 id=3")

        # 记录 SAMP-999：保管员在旧版土样页面递交
        created = request("POST", "/api/soil_sample_tag", {"values": {
            "样品编号": "SAMP-999", "取样探方": "TREN-0002", "取样层位": "STRA-0002",
            "取样目的": "碳十四测年", "取样方法": "柱状采样",
            "取样人": "保管员", "取样日期": "2026-11-01"}})
        check(created["ok"], "旧版页面登记土样 SAMP-999")
        samp999_id = created["entry"]["id"]
        r = action("soil_sample_tag", samp999_id, "登记样品")
        check(r["entry"]["status"] == "已取样", "SAMP-999 登记样品后为已取样")

        # 旧工作台凭既有流程继续办理送检（跨模块校验通过）
        d_created = request("POST", "/api/dating_test", {"values": {
            "送检样品": "SAMP-999", "测年方法": "碳十四(AMS)", "测年结果": "待检测",
            "误差范围": "待定", "置信区间": "95%", "检测机构": "北京大学考古实验室",
            "检测日期": "2026-11-02"}})
        check(d_created["ok"], "旧工作台为 SAMP-999 建立测年送检记录")
        dating_id = d_created["entry"]["id"]
        r = action("dating_test", dating_id, "送检测试")
        check(r["entry"]["status"] == "已送检", "旧工作台送检测试可继续办理（已送检）")
        r = action("dating_test", dating_id, "记录结果")
        check(r["entry"]["status"] == "已出结果", "记录结果后为已出结果")
        pipe = request("GET", f"/api/sample-dating/{samp999_id}")
        check(pipe["has_result"] is False, "未确认的测年记录 has_result=False（不算检测通过）")

        # 迁移域：旧版工作台递交送检申请（无凭据，因为迁移尚未启用）
        sub = request("POST", "/api/sample-package-migration/submissions", {
            "submit_no": "SAMP-999", "legacy_sample_code": "SAMP-999",
            "channel": "legacy_workbench", "note": "旧版工作台递交，等待回执"})
        check(sub["ok"] and sub["submission"]["state"] == "待回执",
              "迁移前送检申请登记为「待回执」")

        # 快照旧档，迁移后必须逐字节保留 modules 表对应 JSON
        with sqlite3.connect(db_path) as raw:
            before_soil = raw.execute(
                "SELECT records FROM modules WHERE name='soil_sample_tag'").fetchone()[0]
            before_dating = raw.execute(
                "SELECT records FROM modules WHERE name='dating_test'").fetchone()[0]

        print("== 1. 启用迁移并换写记录级样包 ==")
        en = request("POST", "/api/sample-package-migration/enable")
        check(en["state"] == "enabling", "状态切换 legacy -> enabling")
        check(en["migrated"] == 19, f"18 条存量 + SAMP-999 共迁移 19 条（实际 {en['migrated']}）")
        ref999 = f"MAP-SAMP-{samp999_id:04d}"

        with sqlite3.connect(db_path) as raw:
            after_soil = raw.execute(
                "SELECT records FROM modules WHERE name='soil_sample_tag'").fetchone()[0]
            after_dating = raw.execute(
                "SELECT records FROM modules WHERE name='dating_test'").fetchone()[0]
            pkg_count = raw.execute("SELECT COUNT(*) FROM sample_packages").fetchone()[0]
            row = raw.execute(
                "SELECT legacy_sample_id, legacy_sample_code, migration_ref "
                "FROM sample_packages WHERE legacy_sample_code='SAMP-999'").fetchone()
        check(before_soil == after_soil and before_dating == after_dating,
              "modules 旧档 JSON 迁移前后完全一致（旧 id/旧查询字段保留）")
        check(pkg_count == 19, "sample_packages 记录级样包 19 条")
        check(row == (samp999_id, "SAMP-999", ref999),
              f"SAMP-999 样包保留旧 id、旧编号并签发凭据 {ref999}")

        # 旧编号查询依旧可用
        look = request("POST", "/api/sample-package-migration/lookup-ref",
                       {"legacy_sample_code": "SAMP-999"})
        check(look["migrated"] and look["package"]["migration_ref"] == ref999,
              "迁移后凭旧编号 SAMP-999 仍可查到对照凭据")
        look03 = request("POST", "/api/sample-package-migration/lookup-ref",
                         {"legacy_sample_code": "SAMPLE-0003"})
        check(look03["migrated"] and look03["package"]["legacy_sample_id"] == 3,
              "SAMPLE-0003 迁移后保留旧记录 id=3")
        nope = request("POST", "/api/sample-package-migration/lookup-ref",
                       {"legacy_sample_code": "SAMPLE-0999"})
        check(nope["ok"] is False and nope["found"] is False,
              "从不存在的旧编号给出未找到，不伪造对应")

        print("== 2. 实验室先签实物，登记席只看到超时 ==")
        acc = request("POST", "/api/sample-package-migration/acceptances", {
            "lab_no": "LAB-999", "migration_ref": ref999,
            "note": "实验室已把样包签进 LAB-999"})
        check(acc["accepted"] and acc["acceptance"]["state"] == "已签收",
              "实验室凭凭据签收实物为「已签收」")
        check(acc["acceptance"]["submit_no"] is None,
              "旧版无凭据送检未被自动关联（登记席仍只看到超时）")

        rec = request("POST", "/api/sample-package-migration/reconcile",
                      {"legacy_sample_code": "SAMP-999"})
        check(rec["same_signoff"]["verified"] is False,
              "签收尚未与送检申请对上，同一签收校对未通过")
        check(rec["next_step"]["action"] == "等待回执/补报"
              and rec["next_step"]["submit_no"] == "SAMP-999",
              "下一步指引：从旧版页面按同一送检号 SAMP-999 补发")

        print("== 3. 保管员从旧版页面补发同一送检号（幂等）==")
        resend = request("POST", "/api/sample-package-migration/submissions", {
            "submit_no": "SAMP-999", "legacy_sample_code": "SAMP-999",
            "migration_ref": ref999, "channel": "legacy_workbench"})
        check(resend["resent"], "同送检号补报被识别为补报而非新送检")
        check(resend["submission"]["state"] == "已受理",
              "补报对上 LAB-999 签收后申请结案为已受理，未产生重复在途送检")

        rec2 = request("POST", "/api/sample-package-migration/reconcile",
                       {"migration_ref": ref999})
        check(rec2["same_signoff"]["verified"] is True
              and "LAB-999" in rec2["same_signoff"]["signed_lab_nos"]
              and "SAMP-999" in rec2["same_signoff"]["linked_submit_nos"],
              "新旧格式核出同一签收：LAB-999 对照到送检号 SAMP-999")
        check(rec2["next_step"]["action"] == "确认年代"
              and rec2["next_step"]["lab_no"] == "LAB-999",
              "下一步明确：凭受理回执 LAB-999 办理确认")

        again = request("POST", "/api/sample-package-migration/submissions", {
            "submit_no": "SAMP-999", "legacy_sample_code": "SAMP-999",
            "migration_ref": ref999})
        check(again["ok"] is False and again["duplicate"],
              "同一送检号再次补报被幂等拦截（已有受理回执）")
        fresh = request("POST", "/api/sample-package-migration/submissions", {
            "submit_no": "SAMP-999-NEW", "legacy_sample_code": "SAMP-999",
            "migration_ref": ref999})
        check(fresh["ok"] is False and fresh.get("already_received") is True,
              "已接收的同一实际样包换新送检号也被拦截，不重复送检")

        print("== 4. 新格式常规流程、在途去重、未知回执待核 ==")
        ref03 = "MAP-SAMP-0003"
        s1 = request("POST", "/api/sample-package-migration/submissions", {
            "submit_no": "SUB-0300", "legacy_sample_code": "SAMPLE-0003",
            "migration_ref": ref03})
        check(s1["ok"] and s1["submission"]["state"] == "待回执", "新格式送检 SUB-0300 在途")
        s2 = request("POST", "/api/sample-package-migration/submissions", {
            "submit_no": "SUB-0301", "legacy_sample_code": "SAMPLE-0003",
            "migration_ref": ref03})
        check(s2["ok"] is False and s2["duplicate"]
              and s2.get("already_received") is False
              and s2["open_submission"]["submit_no"] == "SUB-0300",
              "同一实际样包在途送检被去重拦截，指向原送检 SUB-0300")
        a03 = request("POST", "/api/sample-package-migration/acceptances", {
            "lab_no": "LAB-0300", "migration_ref": ref03})
        check(a03["accepted"] and a03["acceptance"]["submit_no"] == "SUB-0300",
              "两处业务接口凭凭据关联：LAB-0300 自动对上 SUB-0300")
        s3 = request("POST", "/api/sample-package-migration/submissions", {
            "submit_no": "SUB-0302", "legacy_sample_code": "SAMPLE-0003",
            "migration_ref": ref03})
        check(s3["ok"] is False and s3.get("already_received") is True,
              "签收后再次送检被拦截")

        unknown = request("POST", "/api/sample-package-migration/acceptances", {
            "lab_no": "LAB-777", "migration_ref": "MAP-SAMP-0000",
            "note": "凭据对不上任何旧档"})
        check(unknown["pending_review"] and unknown["acceptance"]["state"] == "待核",
              "无法对应旧档的未知回执只登记「待核」")
        rec_u = request("POST", "/api/sample-package-migration/reconcile",
                        {"lab_no": "LAB-777"})
        check(rec_u["ok"] is False and rec_u["matched"] is False
              and rec_u["pending_review"] is True,
              "未知回执校对不通过、提示待核且不影响旧编号查询")
        tr_u = request("POST", "/api/sample-package-migration/trace-acceptance",
                       {"lab_no": "LAB-777"})
        check(tr_u["acceptances"][0]["state"] == "待核",
              "未知回执始终不是「已签收」，不能算检测通过")

        print("== 5. 生效、暂停、回切的状态机与原签收回溯 ==")
        act = request("POST", "/api/sample-package-migration/activate")
        check(act["state"] == "enabled" and bool(act["effective_at"]),
              "enabling -> enabled 并记录生效时间")
        request("POST", "/api/sample-package-migration/activate", expect_error=409)

        request("POST", "/api/sample-package-migration/pause", {"note": "暂停迁移"})
        st = request("GET", "/api/sample-package-migration/status")
        check(st["state"] == "paused", "迁移暂停，恢复原格式服务")
        legacy_still = request("GET", "/api/soil_sample_tag?样品编号=SAMP-999&size=50")
        check(any(r["id"] == samp999_id for r in legacy_still["items"]),
              "暂停期间旧格式服务与旧编号查询正常")
        rec_p = request("POST", "/api/sample-package-migration/reconcile",
                        {"legacy_sample_code": "SAMP-999"})
        check(rec_p["same_signoff"]["verified"], "暂停期间仍能核对已保存的同一签收")
        tr_p = request("POST", "/api/sample-package-migration/trace-acceptance",
                       {"lab_no": "LAB-999"})
        check(tr_p["acceptances"][0]["state"] == "已签收",
              "暂停后可找回原签收 LAB-999")

        rb = request("POST", "/api/sample-package-migration/rollback",
                     {"note": "回切旧格式"})
        check(rb["state"] == "rolled_back", "回切到旧格式服务")
        # 回切后旧工作台继续可用
        c888 = request("POST", "/api/soil_sample_tag", {"values": {
            "样品编号": "SAMP-888", "取样探方": "TREN-0002", "取样层位": "STRA-0002",
            "取样目的": "浮选分析", "取样方法": "块状取样",
            "取样人": "保管员", "取样日期": "2026-12-01"}})
        r888 = action("soil_sample_tag", c888["entry"]["id"], "登记样品")
        check(r888["entry"]["status"] == "已取样", "回切后旧工作台登记/动作正常")
        look_rb = request("POST", "/api/sample-package-migration/lookup-ref",
                          {"legacy_sample_code": "SAMP-999"})
        check(look_rb["migrated"], "回切后迁移对照与旧编号查询都保留")
        tr_rb = request("POST", "/api/sample-package-migration/trace-acceptance",
                        {"legacy_sample_code": "SAMP-999"})
        check(any(a["lab_no"] == "LAB-999" and a["state"] == "已签收"
                  for a in tr_rb["acceptances"]),
              "回切后仍能找回 LAB-999 原签收情况")

        # rolled_back -> enabling 允许，且迁移幂等（含新增 SAMP-888）
        re_en = request("POST", "/api/sample-package-migration/enable")
        check(re_en["state"] == "enabling" and re_en["packages"] == 20,
              "回切后可再次启用，样包幂等扩到 20 条（新增 SAMP-888）")
        look888 = request("POST", "/api/sample-package-migration/lookup-ref",
                          {"legacy_sample_code": "SAMP-888"})
        check(look888["migrated"] and look888["package"]["legacy_sample_id"]
              == c888["entry"]["id"],
              "SAMP-888 迁移后保留旧记录 id")
        ledger = request("GET", "/api/sample-package-migration/status")["ledger"]
        actions = [e["action"] for e in ledger]
        check(actions == ["enable", "activate", "pause", "rollback", "enable"],
              f"版本切换全程留痕：{actions}")

        print(f"\n全部通过：{_passed} 项断言")
    finally:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    main()
