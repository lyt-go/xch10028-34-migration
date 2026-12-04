import { fetchJson, request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// ---- cross-module APIs ----
export function fetchTrenchGrid(siteCode = '') {
  return fetchJson<{ ok: boolean; grid: any[]; count: number }>(
    `/api/trench-grid?site_code=${encodeURIComponent(siteCode)}`,
  )
}

export function fetchStratumProfile(trenchCode = '') {
  return fetchJson<{ ok: boolean; profile: any[]; count: number }>(
    `/api/stratum-profile?trench_code=${encodeURIComponent(trenchCode)}`,
  )
}

export function fetchRestorationProgress() {
  return fetchJson<{ ok: boolean; total: number; completed: number; in_progress: number; pending: number; redo: number; completion_rate: number; env_issues: number; items: any[] }>(
    '/api/restoration-progress',
  )
}

// ---- 样包关系迁移 ----

const MIGRATION_BASE = '/api/sample-package-migration'

export type MigrationStatus = {
  ok: boolean
  state: string
  effective_at: string
  packages: number
  submissions: number
  acceptances: number
  ledger: { id: number; action: string; from_state: string; to_state: string; acted_at: string; note: string }[]
}

async function migrationPost<T>(path: string, body: Record<string, unknown> = {}): Promise<T> {
  const response = await request(`${MIGRATION_BASE}${path}`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  if (!response.ok) {
    const detail = await response.json().catch(() => ({ detail: '迁移接口调用失败' }))
    throw new Error(detail.detail ?? '迁移接口调用失败')
  }
  return (await response.json()) as T
}

export function fetchMigrationStatus(): Promise<MigrationStatus> {
  return fetchJson<MigrationStatus>(`${MIGRATION_BASE}/status`)
}

export function enableMigration() {
  return migrationPost<Record<string, unknown>>('/enable')
}

export function activateMigration() {
  return migrationPost<Record<string, unknown>>('/activate')
}

export function pauseMigration(note = '') {
  return migrationPost<Record<string, unknown>>('/pause', { note })
}

export function rollbackMigration(note = '') {
  return migrationPost<Record<string, unknown>>('/rollback', { note })
}

export function lookupMigrationRef(legacy_sample_code: string) {
  return migrationPost<Record<string, any>>('/lookup-ref', { legacy_sample_code })
}

export function submitDatingSubmission(payload: {
  submit_no: string
  legacy_sample_code: string
  migration_ref?: string
  channel?: string
  note?: string
}) {
  return migrationPost<Record<string, any>>('/submissions', payload)
}

export function acceptSamplePackage(payload: {
  lab_no: string
  migration_ref?: string
  legacy_sample_code?: string
  note?: string
}) {
  return migrationPost<Record<string, any>>('/acceptances', payload)
}

export function reconcileSamplePackage(payload: {
  legacy_sample_code?: string
  lab_no?: string
  migration_ref?: string
}) {
  return migrationPost<Record<string, any>>('/reconcile', payload)
}

export function traceAcceptance(payload: { lab_no?: string; legacy_sample_code?: string }) {
  return migrationPost<Record<string, any>>('/trace-acceptance', payload)
}
