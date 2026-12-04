"""样包关系迁移接口。

路径前缀 /api/sample-package-migration，与通用资源路由 /api/{module} 区分，
并在 main.py 中先于资源路由注册，避免动态路径抢先匹配。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.sample_package_migration import (
    MigrationError,
    migration_service,
)

router = APIRouter(prefix="/api/sample-package-migration", tags=["样包关系迁移"])


class StateNotePayload(BaseModel):
    note: str | None = None


class LookupPayload(BaseModel):
    legacy_sample_code: str


class SubmitPayload(BaseModel):
    submit_no: str
    legacy_sample_code: str
    migration_ref: str | None = None
    channel: str | None = None
    note: str | None = None


class AcceptPayload(BaseModel):
    lab_no: str
    migration_ref: str | None = None
    legacy_sample_code: str | None = None
    note: str | None = None


class ReconcilePayload(BaseModel):
    legacy_sample_code: str | None = None
    lab_no: str | None = None
    migration_ref: str | None = None


class TracePayload(BaseModel):
    lab_no: str | None = None
    legacy_sample_code: str | None = None


def _run(call):
    try:
        return call()
    except MigrationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/status")
def get_status() -> dict[str, Any]:
    return migration_service.status()


@router.post("/enable")
def enable() -> dict[str, Any]:
    return _run(migration_service.enable)


@router.post("/activate")
def activate() -> dict[str, Any]:
    return _run(migration_service.activate)


@router.post("/pause")
def pause(payload: StateNotePayload) -> dict[str, Any]:
    return _run(lambda: migration_service.pause(payload.note or "迁移暂停，恢复原格式服务"))


@router.post("/rollback")
def rollback(payload: StateNotePayload) -> dict[str, Any]:
    return _run(lambda: migration_service.rollback(payload.note or "回切旧格式服务"))


@router.get("/packages")
def list_packages() -> dict[str, Any]:
    return migration_service.list_packages()


@router.post("/lookup-ref")
def lookup_ref(payload: LookupPayload) -> dict[str, Any]:
    return migration_service.lookup_ref(payload.legacy_sample_code)


# 测年业务接口一：保管员送检申请（凭样包迁移对照凭据关联）
@router.post("/submissions")
def submit_dating(payload: SubmitPayload) -> dict[str, Any]:
    return _run(lambda: migration_service.submit(
        submit_no=payload.submit_no,
        legacy_sample_code=payload.legacy_sample_code,
        migration_ref=payload.migration_ref,
        channel=payload.channel,
        note=payload.note or "",
    ))


# 测年业务接口二：实验室实际受理（先签实物，再关联凭据）
@router.post("/acceptances")
def accept_package(payload: AcceptPayload) -> dict[str, Any]:
    return _run(lambda: migration_service.accept(
        lab_no=payload.lab_no,
        migration_ref=payload.migration_ref,
        legacy_sample_code=payload.legacy_sample_code,
        note=payload.note or "",
    ))


@router.post("/reconcile")
def reconcile(payload: ReconcilePayload) -> dict[str, Any]:
    return migration_service.reconcile(
        legacy_sample_code=payload.legacy_sample_code,
        lab_no=payload.lab_no,
        migration_ref=payload.migration_ref,
    )


@router.post("/trace-acceptance")
def trace_acceptance(payload: TracePayload) -> dict[str, Any]:
    return migration_service.trace_acceptance(
        lab_no=payload.lab_no,
        legacy_sample_code=payload.legacy_sample_code,
    )
