<template>
  <section class="page" data-module="sample_package_migration">
    <header class="page-head">
      <div>
        <h2>样包关系迁移</h2>
        <p class="page-desc">
          将土样与测年存量迁移到记录级样包关系；迁移期间保留旧编号查询，凭样包迁移对照凭据
          （migration_ref）关联送检申请与实验室受理，暂停或回切后仍可找回原签收。
        </p>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">样包关系版本</span>
        <strong class="stat-value">{{ stateLabel }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">记录级样包</span>
        <strong class="stat-value">{{ status.packages ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">送检申请</span>
        <strong class="stat-value">{{ status.submissions ?? 0 }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">实验室受理</span>
        <strong class="stat-value">{{ status.acceptances ?? 0 }}</strong>
      </article>
    </div>

    <p v-if="status.effective_at" class="status-legend">生效时间：{{ status.effective_at }}</p>

    <section class="panel">
      <h3>版本切换（全程留痕）</h3>
      <div class="page-actions wrap">
        <button class="btn primary" type="button" :disabled="busy" @click="run(enableMigration, '启用迁移并换写样包关系')">启用迁移</button>
        <button class="btn" type="button" :disabled="busy" @click="run(activateMigration, '校对生效时间')">校对生效</button>
        <button class="btn ghost" type="button" :disabled="busy" @click="run(() => pauseMigration('迁移暂停，恢复原格式服务'), '暂停迁移')">暂停（恢复原格式）</button>
        <button class="btn ghost" type="button" :disabled="busy" @click="run(() => rollbackMigration('回切旧格式服务'), '回切旧格式')">回切旧格式</button>
        <button class="btn" type="button" :disabled="busy" @click="load">刷新状态</button>
      </div>
      <table v-if="status.ledger?.length" class="data-table compact">
        <thead>
          <tr><th>动作</th><th>原状态</th><th>目标状态</th><th>时间</th><th>说明</th></tr>
        </thead>
        <tbody>
          <tr v-for="e in status.ledger" :key="e.id">
            <td>{{ e.action }}</td><td>{{ e.from_state }}</td><td>{{ e.to_state }}</td>
            <td>{{ e.acted_at }}</td><td>{{ e.note }}</td>
          </tr>
        </tbody>
      </table>
    </section>

    <section class="panel">
      <h3>旧编号查询（迁移后保留）</h3>
      <form class="inline-form" @submit.prevent="doLookup">
        <input v-model="legacyCode" placeholder="输入旧样品编号，如 SAMP-999 / SAMPLE-0003" />
        <button class="btn" type="submit" :disabled="busy">查对照凭据</button>
      </form>
      <pre v-if="lookupResult" class="result">{{ pretty(lookupResult) }}</pre>
    </section>

    <section class="panel">
      <h3>测年业务接口一：保管员送检申请</h3>
      <form class="grid-form" @submit.prevent="doSubmit">
        <label><span>送检号（同一送检号补报幂等）</span><input v-model="submitForm.submit_no" required /></label>
        <label><span>旧样品编号</span><input v-model="submitForm.legacy_sample_code" required /></label>
        <label><span>样包迁移对照凭据（可空）</span><input v-model="submitForm.migration_ref" /></label>
        <label><span>渠道</span>
          <select v-model="submitForm.channel">
            <option value="">按版本自动判定</option>
            <option value="legacy_workbench">旧版工作台</option>
            <option value="new_format">新格式</option>
          </select>
        </label>
        <label class="full"><span>备注</span><input v-model="submitForm.note" /></label>
        <div class="full page-actions"><button class="btn primary" type="submit" :disabled="busy">递交/补报送检</button></div>
      </form>
      <pre v-if="submitResult" class="result">{{ pretty(submitResult) }}</pre>
    </section>

    <section class="panel">
      <h3>测年业务接口二：实验室实际受理（先签实物）</h3>
      <form class="grid-form" @submit.prevent="doAccept">
        <label><span>实验室受理号</span><input v-model="acceptForm.lab_no" placeholder="LAB-999" required /></label>
        <label><span>对照凭据</span><input v-model="acceptForm.migration_ref" /></label>
        <label><span>旧样品编号（凭据缺失时）</span><input v-model="acceptForm.legacy_sample_code" /></label>
        <label class="full"><span>备注</span><input v-model="acceptForm.note" /></label>
        <div class="full page-actions"><button class="btn primary" type="submit" :disabled="busy">登记实物签收</button></div>
      </form>
      <pre v-if="acceptResult" class="result">{{ pretty(acceptResult) }}</pre>
    </section>

    <section class="panel">
      <h3>签收校对与下一步确认指引</h3>
      <form class="grid-form" @submit.prevent="doReconcile">
        <label><span>旧样品编号</span><input v-model="reconcileForm.legacy_sample_code" /></label>
        <label><span>受理号</span><input v-model="reconcileForm.lab_no" /></label>
        <label><span>对照凭据</span><input v-model="reconcileForm.migration_ref" /></label>
        <div class="full page-actions">
          <button class="btn primary" type="submit" :disabled="busy">核对同一签收</button>
          <button class="btn" type="button" :disabled="busy" @click="doTrace">找回原签收（暂停/回切）</button>
        </div>
      </form>
      <pre v-if="reconcileResult" class="result">{{ pretty(reconcileResult) }}</pre>
    </section>

    <footer class="page-foot">
      <span v-if="message" class="error-text">{{ message }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  acceptSamplePackage,
  activateMigration,
  enableMigration,
  fetchMigrationStatus,
  lookupMigrationRef,
  pauseMigration,
  reconcileSamplePackage,
  rollbackMigration,
  submitDatingSubmission,
  traceAcceptance,
  type MigrationStatus,
} from '@/api/backend-service'

const emptyStatus: MigrationStatus = {
  ok: false, state: 'legacy', effective_at: '', packages: 0, submissions: 0, acceptances: 0, ledger: [],
}
const status = reactive<MigrationStatus>({ ...emptyStatus })
const busy = ref(false)
const message = ref('')

const STATE_LABELS: Record<string, string> = {
  legacy: '旧格式服务（未启用）',
  enabling: '迁移启用中（换写样包关系）',
  enabled: '新格式已生效',
  paused: '迁移暂停（恢复原格式）',
  rolled_back: '已回切旧格式',
}
const stateLabel = computed(() => STATE_LABELS[status.state] ?? status.state)

const legacyCode = ref('')
const lookupResult = ref<unknown>(null)
const submitResult = ref<unknown>(null)
const acceptResult = ref<unknown>(null)
const reconcileResult = ref<unknown>(null)

const submitForm = reactive({ submit_no: '', legacy_sample_code: '', migration_ref: '', channel: '', note: '' })
const acceptForm = reactive({ lab_no: '', migration_ref: '', legacy_sample_code: '', note: '' })
const reconcileForm = reactive({ legacy_sample_code: '', lab_no: '', migration_ref: '' })

function pretty(value: unknown): string {
  return JSON.stringify(value, null, 2)
}

async function load() {
  try {
    const data = await fetchMigrationStatus()
    Object.assign(status, data)
  } catch (error) {
    message.value = error instanceof Error ? error.message : '迁移状态读取失败'
  }
}

async function run(fn: () => Promise<unknown>, okMessage: string) {
  busy.value = true
  message.value = ''
  try {
    await fn()
    message.value = okMessage
    await load()
  } catch (error) {
    message.value = error instanceof Error ? error.message : '操作失败'
  } finally {
    busy.value = false
  }
}

async function doLookup() {
  busy.value = true
  message.value = ''
  try {
    lookupResult.value = await lookupMigrationRef(legacyCode.value.trim())
  } catch (error) {
    message.value = error instanceof Error ? error.message : '查询失败'
  } finally {
    busy.value = false
  }
}

async function doSubmit() {
  busy.value = true
  message.value = ''
  try {
    submitResult.value = await submitDatingSubmission({
      submit_no: submitForm.submit_no.trim(),
      legacy_sample_code: submitForm.legacy_sample_code.trim(),
      migration_ref: submitForm.migration_ref.trim() || undefined,
      channel: submitForm.channel || undefined,
      note: submitForm.note || undefined,
    })
    await load()
  } catch (error) {
    message.value = error instanceof Error ? error.message : '送检失败'
  } finally {
    busy.value = false
  }
}

async function doAccept() {
  busy.value = true
  message.value = ''
  try {
    acceptResult.value = await acceptSamplePackage({
      lab_no: acceptForm.lab_no.trim(),
      migration_ref: acceptForm.migration_ref.trim() || undefined,
      legacy_sample_code: acceptForm.legacy_sample_code.trim() || undefined,
      note: acceptForm.note || undefined,
    })
    await load()
  } catch (error) {
    message.value = error instanceof Error ? error.message : '受理登记失败'
  } finally {
    busy.value = false
  }
}

async function doReconcile() {
  busy.value = true
  message.value = ''
  try {
    reconcileResult.value = await reconcileSamplePackage({
      legacy_sample_code: reconcileForm.legacy_sample_code.trim() || undefined,
      lab_no: reconcileForm.lab_no.trim() || undefined,
      migration_ref: reconcileForm.migration_ref.trim() || undefined,
    })
  } catch (error) {
    message.value = error instanceof Error ? error.message : '校对失败'
  } finally {
    busy.value = false
  }
}

async function doTrace() {
  busy.value = true
  message.value = ''
  try {
    reconcileResult.value = await traceAcceptance({
      legacy_sample_code: reconcileForm.legacy_sample_code.trim() || undefined,
      lab_no: reconcileForm.lab_no.trim() || undefined,
    })
  } catch (error) {
    message.value = error instanceof Error ? error.message : '回溯失败'
  } finally {
    busy.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.panel { margin: 16px 0; padding: 16px; background: #f8f9fa; border-radius: 8px; border: 1px solid #e0e0e0; }
.panel h3 { margin: 0 0 12px; font-size: 15px; color: #333; }
.wrap { flex-wrap: wrap; }
.inline-form { display: flex; gap: 8px; }
.inline-form input { flex: 1; padding: 8px; border: 1px solid #ccc; border-radius: 6px; }
.grid-form { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 16px; }
.grid-form label { display: flex; flex-direction: column; gap: 4px; font-size: 13px; color: #555; }
.grid-form label.full { grid-column: 1 / -1; }
.grid-form input, .grid-form select { padding: 8px; border: 1px solid #ccc; border-radius: 6px; }
.data-table.compact { margin-top: 12px; font-size: 12px; }
.result { margin-top: 12px; padding: 12px; background: #1e1e1e; color: #d4d4d4; border-radius: 6px; font-size: 12px; overflow-x: auto; }
</style>
