"""样包关系迁移领域逻辑。

职责：
1. 版本状态机：legacy → enabling → enabled，可暂停(paused)、回切(rolled_back)，全程留痕；
2. 旧档迁移：把生效前的土样记录逐条换写为记录级样包，保留原记录 id 与旧查询字段，
   并签发样包迁移对照凭据 migration_ref；
3. 两处测年业务接口（保管员送检申请、实验室实际受理）凭 migration_ref 关联；
4. 同一实际样包在途送检去重、超时补报幂等、未知回执只待核不算通过；
5. 签收校对：新旧格式同一签收核对，并指出下一步该凭哪份回执办理确认。
"""
from __future__ import annotations

from typing import Any

from app.migration_store import (
    ACC_ACCEPTED,
    ACC_PENDING_REVIEW,
    ACC_UNKNOWN,
    REQ_ACCEPTED,
    REQ_DUPLICATE,
    REQ_OPEN,
    REQ_RESENT,
    STATE_ENABLED,
    STATE_ENABLING,
    STATE_LEGACY,
    STATE_PAUSED,
    STATE_ROLLED_BACK,
    migration_store as mstore,
)
from app.store import store

# 允许的版本流转
_ALLOWED_TRANSITIONS = {
    STATE_LEGACY: {STATE_ENABLING},
    STATE_ENABLING: {STATE_ENABLED, STATE_PAUSED, STATE_ROLLED_BACK},
    STATE_ENABLED: {STATE_PAUSED, STATE_ROLLED_BACK},
    STATE_PAUSED: {STATE_ENABLING, STATE_ROLLED_BACK},
    STATE_ROLLED_BACK: {STATE_ENABLING},
}


class MigrationError(Exception):
    """业务规则拒绝，携带可读原因。"""


class SamplePackageMigrationService:
    # ---------- 版本状态机 ----------
    def status(self) -> dict[str, Any]:
        with mstore.txn() as db:
            meta = mstore.get_state(db)
            return {
                "ok": True,
                "state": meta["state"],
                "effective_at": meta["effective_at"],
                "packages": len(mstore.list_packages(db)),
                "submissions": len(mstore.list_submissions(db)),
                "acceptances": len(mstore.list_acceptances(db)),
                "ledger": mstore.list_ledger(db),
            }

    def _transition(self, action: str, target: str, note: str = "",
                    set_effective: bool = False) -> dict[str, Any]:
        with mstore.txn() as db:
            current = mstore.get_state(db)["state"]
            if target not in _ALLOWED_TRANSITIONS.get(current, set()):
                raise MigrationError(
                    f"样包关系版本不能从「{current}」切换到「{target}」"
                )
            effective_at = None
            if set_effective:
                from app.migration_store import _now
                effective_at = _now()
            mstore._set_state(db, target, effective_at)
            mstore.write_ledger(db, action, current, target, note)
            return self._snapshot(db)

    def enable(self) -> dict[str, Any]:
        """启用迁移：legacy → enabling，并把存量旧档换写为记录级样包。"""
        with mstore.txn() as db:
            current = mstore.get_state(db)["state"]
            if STATE_ENABLING not in _ALLOWED_TRANSITIONS.get(current, set()):
                raise MigrationError(f"当前版本「{current}」不能启用样包关系迁移")
            from app.migration_store import _now
            mstore._set_state(db, STATE_ENABLING, "")
            mstore.write_ledger(db, "enable", current, STATE_ENABLING,
                                "新格式开始换写样包关系")
            migrated = self._migrate_legacy_rows(db)
            return self._snapshot(db, migrated=migrated)

    def activate(self) -> dict[str, Any]:
        """校对生效：enabling → enabled，记录生效时间。"""
        return self._transition("activate", STATE_ENABLED,
                                "样包关系新格式生效", set_effective=True)

    def pause(self, note: str = "迁移暂停，恢复原格式服务") -> dict[str, Any]:
        return self._transition("pause", STATE_PAUSED, note)

    def rollback(self, note: str = "回切旧格式服务") -> dict[str, Any]:
        return self._transition("rollback", STATE_ROLLED_BACK, note)

    # ---------- 旧档迁移 ----------
    @staticmethod
    def _ref_for(legacy_sample_id: int) -> str:
        # 对照凭据稳定可复算：同一旧记录多次迁移得到同一凭据
        return f"MAP-SAMP-{int(legacy_sample_id):04d}"

    @staticmethod
    def _pkg_code_for(legacy_sample_id: int) -> str:
        return f"PKG-{int(legacy_sample_id):04d}"

    def _migrate_legacy_rows(self, db) -> list[dict[str, Any]]:
        """把生效前的土样存量逐条换写为记录级样包（旧档只读，不修改）。"""
        migrated: list[dict[str, Any]] = []
        for sample in store.rows("soil_sample_tag"):
            legacy_id = int(sample["id"])
            legacy_code = str(sample.get("样品编号", ""))
            ref = self._ref_for(legacy_id)
            # 实际样包指纹：同一实物（探方+层位+编号）指纹一致，用于送检去重
            fingerprint = "|".join([
                legacy_code,
                str(sample.get("取样探方", "")),
                str(sample.get("取样层位", "")),
            ])
            package = mstore.upsert_package(
                db,
                package_code=self._pkg_code_for(legacy_id),
                legacy_sample_id=legacy_id,
                legacy_sample_code=legacy_code,
                migration_ref=ref,
                physical_fingerprint=fingerprint,
            )
            migrated.append(package)
        return migrated

    def list_packages(self) -> dict[str, Any]:
        with mstore.txn() as db:
            return {"ok": True, "items": mstore.list_packages(db)}

    def lookup_ref(self, legacy_code: str) -> dict[str, Any]:
        """旧编号查询：迁移后仍可凭旧样品编号找到对照凭据与样包。"""
        with mstore.txn() as db:
            package = mstore.find_package_by_legacy_code(db, legacy_code)
            if package is None:
                # 旧编号可查性不受迁移影响：回到旧档确认记录本身仍在
                legacy = next(
                    (r for r in store.rows("soil_sample_tag")
                     if str(r.get("样品编号", "")) == str(legacy_code)),
                    None,
                )
                if legacy is None:
                    return {"ok": False, "found": False,
                            "message": f"旧编号 {legacy_code} 在旧档与样包关系中均无记录"}
                return {
                    "ok": True, "found": True, "migrated": False,
                    "legacy_sample": legacy,
                    "message": "旧档可查，但迁移期未建立样包对应，标记待核，不影响旧编号查询",
                }
            return {"ok": True, "found": True, "migrated": True, "package": package}

    # ---------- 测年业务接口一：保管员送检申请 ----------
    def submit(self, *, submit_no: str, legacy_sample_code: str,
               migration_ref: str | None = None, channel: str | None = None,
               note: str = "") -> dict[str, Any]:
        """递交送检申请。

        * 同一送检号补报幂等（超时后从旧版页面补发同一个送检号）；
        * 同一实际样包已有在途送检时拦截，不重复送检；
        * 旧版页面补报允许先无凭据，后续按旧编号回填对照。
        """
        with mstore.txn() as db:
            state = mstore.get_state(db)["state"]
            use_channel = channel or ("legacy_workbench" if state in (STATE_LEGACY, STATE_ROLLED_BACK)
                                      else "new_format")

            existing = mstore.find_submission_by_no(db, submit_no)
            if existing is not None:
                return self._submit_resend_or_reject(db, existing, migration_ref, note)

            legacy = self._require_legacy_sample(legacy_sample_code)
            package = self._resolve_package(db, legacy, migration_ref)
            if package is not None:
                # 已经接收（实验室签收）的同一实际样包，绝不重复送检。
                if mstore.has_accepted_acceptance_for_package(db, int(package["id"])):
                    blocked = mstore.insert_submission(
                        db, submit_no=submit_no,
                        migration_ref=package["migration_ref"],
                        legacy_sample_id=legacy["id"],
                        legacy_sample_code=legacy_sample_code,
                        package_id=int(package["id"]), channel=use_channel,
                        state=REQ_DUPLICATE,
                        note="该实际样包实验室已签收，拦截重复送检",
                    )
                    return {"ok": False, "duplicate": True, "already_received": True,
                            "submission": blocked,
                            "message": "同一实际样包已被实验室接收，未重复送检"}
                open_req = mstore.find_open_submission_for_package(db, int(package["id"]))
                if open_req is not None:
                    blocked = mstore.insert_submission(
                        db, submit_no=submit_no,
                        migration_ref=package["migration_ref"],
                        legacy_sample_id=legacy["id"],
                        legacy_sample_code=legacy_sample_code,
                        package_id=int(package["id"]), channel=use_channel,
                        state=REQ_DUPLICATE,
                        note=f"同一实际样包已有在途送检 {open_req['submit_no']}，拦截重复送检",
                    )
                    return {"ok": False, "duplicate": True, "already_received": False,
                            "submission": blocked, "open_submission": open_req,
                            "message": "同一实际样包已在送检途中，未重复送检"}

            created = mstore.insert_submission(
                db, submit_no=submit_no,
                migration_ref=package["migration_ref"] if package else migration_ref,
                legacy_sample_id=legacy["id"],
                legacy_sample_code=legacy_sample_code,
                package_id=int(package["id"]) if package else None,
                channel=use_channel, state=REQ_OPEN, note=note,
            )
            return {"ok": True, "duplicate": False, "submission": created,
                    "package": package,
                    "message": "送检申请已递交，等待实验室受理回执"}

    def _submit_resend_or_reject(self, db, existing: dict[str, Any],
                                 migration_ref: str | None, note: str) -> dict[str, Any]:
        """同一送检号再次递交：仅在尚未受理（超时无回执）时允许补报，且幂等。"""
        if existing["state"] == REQ_ACCEPTED:
            return {"ok": False, "duplicate": True, "submission": existing,
                    "message": "该送检号已有受理回执，无需补报，也不会重复送检"}
        updated = mstore.update_submission(
            db, existing["submit_no"], state=REQ_RESENT,
            migration_ref=migration_ref or existing.get("migration_ref"),
            note=note or "回执超时，保管员从旧版页面补发同一送检号",
        )
        # 补报带上对照凭据后，把实验室已签收但此前挂空的受理回执关联回本送检号，
        # 使新旧格式能核出同一签收（启用前的回执可能只记了旧编号）。
        ref = updated.get("migration_ref") if updated else None
        linked_signed = False
        if ref:
            package = mstore.find_package_by_ref(db, ref)
            if package is not None:
                for acc in mstore.list_acceptances(db):
                    same_package = (
                        acc.get("package_id") == package["id"]
                        or acc.get("legacy_sample_code") == package["legacy_sample_code"]
                    )
                    if same_package and not acc.get("submit_no"):
                        mstore.update_acceptance(
                            db, acc["lab_no"], state=acc["state"],
                            package_id=package["id"],
                            legacy_sample_code=package["legacy_sample_code"],
                            submit_no=existing["submit_no"],
                            note=(acc.get("note") or "") + "；补报后关联送检号",
                        )
                        if acc["state"] == ACC_ACCEPTED:
                            linked_signed = True
        if linked_signed:
            updated = mstore.update_submission(
                db, existing["submit_no"], state=REQ_ACCEPTED,
                note="补报凭据后已对上实验室签收，申请结案",
            )
        return {"ok": True, "duplicate": False, "resent": True, "submission": updated,
                "message": "同一送检号补报已登记，沿用原送检号，不产生新的在途送检"}

    # ---------- 测年业务接口二：实验室实际受理 ----------
    def accept(self, *, lab_no: str, migration_ref: str | None = None,
               legacy_sample_code: str | None = None, note: str = "") -> dict[str, Any]:
        """实验室签收实物。先签实物，再关联凭据；凭据对不上只待核，不算检测通过。"""
        with mstore.txn() as db:
            existing = mstore.find_acceptance_by_lab_no(db, lab_no)
            if existing is not None:
                return {"ok": True, "already": True, "acceptance": existing,
                        "message": "该实验室受理号已登记，重复签收不重复受理"}

            package = None
            if migration_ref:
                package = mstore.find_package_by_ref(db, migration_ref)
            if package is None and legacy_sample_code:
                package = mstore.find_package_by_legacy_code(db, legacy_sample_code)

            if package is None:
                # 无法建立对应的旧档：待核，但不影响其旧编号可查
                unknown = mstore.insert_acceptance(
                    db, lab_no=lab_no, migration_ref=migration_ref,
                    package_id=None, legacy_sample_code=legacy_sample_code,
                    submit_no=None, state=ACC_PENDING_REVIEW,
                    note=note or "凭据无法对应样包/旧档，登记待核，不算检测通过",
                )
                return {"ok": True, "accepted": False, "pending_review": True,
                        "acceptance": unknown,
                        "message": "实物已签收，但无法建立对照，列为待核，不能算检测通过"}

            # 找到在途送检申请并关联（同一送检号维度）
            submission = self._match_open_submission(db, package, legacy_sample_code)
            submit_no = submission["submit_no"] if submission else None
            acceptance = mstore.insert_acceptance(
                db, lab_no=lab_no, migration_ref=package["migration_ref"],
                package_id=int(package["id"]),
                legacy_sample_code=package["legacy_sample_code"],
                submit_no=submit_no, state=ACC_ACCEPTED,
                note=note or "实物已签收，凭据对照一致",
            )
            if submission is not None:
                mstore.update_submission(
                    db, submission["submit_no"], state=REQ_ACCEPTED,
                    note="实验室已签收实物",
                )
            return {"ok": True, "accepted": True, "pending_review": False,
                    "acceptance": acceptance, "submission": submission,
                    "message": "实物已签收并与送检申请对照成功"}

    def _match_open_submission(self, db, package: dict[str, Any],
                               legacy_sample_code: str | None) -> dict[str, Any] | None:
        """只凭对照凭据/样包关联在途送检。

        旧版工作台在迁移生效前递交、未带凭据的送检不会在此被自动关联——
        实验室虽已签实物，登记席仍只看到超时，须等保管员从旧版页面补报凭据后再对上。
        """
        ref = package["migration_ref"]
        candidates = [
            s for s in mstore.list_submissions(db)
            if s.get("migration_ref") == ref or s.get("package_id") == package["id"]
        ]
        for s in candidates:
            if s["state"] in (REQ_OPEN, REQ_RESENT):
                return s
        return candidates[-1] if candidates else None

    # ---------- 签收校对与下一步确认指引 ----------
    def reconcile(self, *, legacy_sample_code: str | None = None,
                  lab_no: str | None = None, migration_ref: str | None = None) -> dict[str, Any]:
        """核对新旧格式上的同一签收，并给出下一步该凭哪份回执办理确认。"""
        with mstore.txn() as db:
            meta = mstore.get_state(db)
            package = self._locate_package(db, legacy_sample_code, lab_no, migration_ref)
            if package is None:
                return {"ok": False, "matched": False, "pending_review": True,
                        "migration_state": meta["state"],
                        "effective_at": meta["effective_at"],
                        "message": "无法建立样包对应，列为待核；旧编号仍可在土样采集旧档查询"}

            ref = package["migration_ref"]
            # 启用前旧版页面递交、暂未带凭据的申请按旧编号一并纳入，保证“只看到超时”可被核对
            submissions = [s for s in mstore.list_submissions(db)
                           if s.get("migration_ref") == ref
                           or s.get("package_id") == package["id"]
                           or str(s.get("legacy_sample_code", ""))
                           == str(package["legacy_sample_code"])]
            acceptances = [a for a in mstore.list_acceptances(db)
                           if a.get("migration_ref") == ref
                           or a.get("package_id") == package["id"]
                           or str(a.get("legacy_sample_code", ""))
                           == str(package["legacy_sample_code"])]

            signed = [a for a in acceptances if a["state"] == ACC_ACCEPTED]
            pending = [a for a in acceptances if a["state"] in (ACC_PENDING_REVIEW, ACC_UNKNOWN)]
            same_signoff = self._cross_format_signoff(submissions, signed)

            next_step = self._next_confirmation_step(submissions, signed, pending)
            return {
                "ok": True, "matched": True, "package": package,
                "migration_state": meta["state"],
                "effective_at": meta["effective_at"],
                "migration_ref": ref,
                "legacy_sample_id": package["legacy_sample_id"],
                "legacy_sample_code": package["legacy_sample_code"],
                "submissions": submissions,
                "acceptances": acceptances,
                "same_signoff": same_signoff,
                "pending_review_count": len(pending),
                "next_step": next_step,
            }

    def _locate_package(self, db, legacy_sample_code, lab_no, migration_ref):
        if migration_ref:
            package = mstore.find_package_by_ref(db, migration_ref)
            if package:
                return package
        if lab_no:
            acc = mstore.find_acceptance_by_lab_no(db, lab_no)
            if acc and acc.get("package_id"):
                return next((p for p in mstore.list_packages(db)
                             if p["id"] == acc["package_id"]), None)
            if acc and acc.get("legacy_sample_code"):
                package = mstore.find_package_by_legacy_code(db, acc["legacy_sample_code"])
                if package:
                    return package
        if legacy_sample_code:
            return mstore.find_package_by_legacy_code(db, legacy_sample_code)
        return None

    @staticmethod
    def _cross_format_signoff(submissions: list[dict[str, Any]],
                              signed: list[dict[str, Any]]) -> dict[str, Any]:
        """新旧格式同一签收：受理回执是否能对照到送检申请（含旧版工作台渠道）。"""
        if not signed:
            return {"verified": False, "reason": "尚无已签收受理回执"}
        submit_nos = {s["submit_no"] for s in submissions}
        linked = [a for a in signed if a.get("submit_no") in submit_nos]
        legacy_channel = [s for s in submissions if s.get("channel") == "legacy_workbench"]
        return {
            "verified": bool(linked),
            "signed_lab_nos": [a["lab_no"] for a in signed],
            "linked_submit_nos": [a.get("submit_no") for a in linked],
            "legacy_workbench_requests": [s["submit_no"] for s in legacy_channel],
        }

    @staticmethod
    def _next_confirmation_step(submissions: list[dict[str, Any]],
                                signed: list[dict[str, Any]],
                                pending: list[dict[str, Any]]) -> dict[str, Any]:
        """告诉保管员下一步该从哪份回执办确认。"""
        # 已签收且已对上送检申请的回执，才是可办确认的依据
        linked_signed = [a for a in signed if a.get("submit_no")]
        if linked_signed:
            acc = linked_signed[-1]
            return {
                "action": "确认年代",
                "basis": "lab_acceptance",
                "lab_no": acc["lab_no"],
                "submit_no": acc.get("submit_no"),
                "message": f"凭实验室受理回执 {acc['lab_no']} 办理测年结果确认（送检号 {acc.get('submit_no')}）",
            }
        in_flight = [s for s in submissions if s["state"] in (REQ_OPEN, REQ_RESENT)]
        if in_flight:
            s = in_flight[-1]
            hint = "实物可能已到实验室但回执未对上，" if signed else ""
            return {
                "action": "等待回执/补报",
                "basis": "dating_submission",
                "submit_no": s["submit_no"],
                "message": f"送检 {s['submit_no']} 尚无关联受理回执；{hint}若已超时，从旧版页面按同一送检号补发",
            }
        if signed:
            # 有签收但没有任何送检申请可对照
            acc = signed[-1]
            return {
                "action": "人工待核",
                "basis": "lab_acceptance",
                "lab_no": acc["lab_no"],
                "message": f"受理 {acc['lab_no']} 已签收但无送检申请可对照，先人工待核",
            }
        if pending:
            acc = pending[-1]
            return {
                "action": "人工待核",
                "basis": "lab_acceptance",
                "lab_no": acc["lab_no"],
                "message": f"受理 {acc['lab_no']} 无法对照旧档，先人工待核，不得据此确认检测通过",
            }
        return {"action": "发起送检", "basis": "none",
                "message": "暂无送检与受理记录，先递交送检申请"}

    # ---------- 暂停/回切后的原签收回溯 ----------
    def trace_acceptance(self, *, lab_no: str | None = None,
                         legacy_sample_code: str | None = None) -> dict[str, Any]:
        """迁移暂停或回切后找回原签收情况。"""
        with mstore.txn() as db:
            meta = mstore.get_state(db)
            acceptances = mstore.list_acceptances(db)
            if lab_no:
                acceptances = [a for a in acceptances if a["lab_no"] == lab_no]
            if legacy_sample_code:
                acceptances = [a for a in acceptances
                               if a.get("legacy_sample_code") == legacy_sample_code]
            return {
                "ok": True,
                "migration_state": meta["state"],
                "effective_at": meta["effective_at"],
                "acceptances": acceptances,
                "message": "迁移数据在暂停/回切后仍完整保留，可找回原签收情况",
            }

    # ---------- 辅助 ----------
    @staticmethod
    def _require_legacy_sample(legacy_sample_code: str) -> dict[str, Any]:
        legacy = next(
            (r for r in store.rows("soil_sample_tag")
             if str(r.get("样品编号", "")) == str(legacy_sample_code)),
            None,
        )
        if legacy is None:
            raise MigrationError(f"旧档中不存在土样 {legacy_sample_code}，送检申请被拒绝")
        return legacy

    def _resolve_package(self, db, legacy: dict[str, Any],
                         migration_ref: str | None) -> dict[str, Any] | None:
        if migration_ref:
            package = mstore.find_package_by_ref(db, migration_ref)
            if package is not None:
                return package
        # 凭据缺省或对不上时，尝试按旧编号找已迁移样包
        return mstore.find_package_by_legacy_code(db, str(legacy.get("样品编号", "")))

    @staticmethod
    def _snapshot(db, migrated: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        meta = mstore.get_state(db)
        result: dict[str, Any] = {
            "ok": True, "state": meta["state"], "effective_at": meta["effective_at"],
            "packages": len(mstore.list_packages(db)),
            "submissions": len(mstore.list_submissions(db)),
            "acceptances": len(mstore.list_acceptances(db)),
        }
        if migrated is not None:
            result["migrated"] = len(migrated)
        return result


migration_service = SamplePackageMigrationService()
