# 考古发掘资料管理系统

考古学家、发掘技师和文物修复师共同管理考古发掘探方，记录出土遗物遗存，鉴定修复后按发掘规程编制报告归档。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 遗址登记 | `site_register` | 遗址档案 | 遗址编号、遗址名称、所属年代 |
| 探方布设 | `trench_layout` | 探方档案 | 探方编号、所属遗址、边长尺寸 |
| 地层记录 | `stratum_record` | 地层档案 | 所属探方、层位编号、土层描述 |
| 遗物登记 | `artifact_register` | 遗物档案 | 遗物编号、出土地点、出土层位 |
| 遗迹记录 | `feature_record` | 遗迹档案 | 遗迹编号、所属探方、遗迹类型 |
| 摄影记录 | `photography_log` | 照片档案 | 拍摄对象、拍摄类型、拍摄角度 |
| 绘图档案 | `drawing_archive` | 绘图记录 | 绘图编号、绘图对象、绘图类型 |
| 土样采集 | `soil_sample_tag` | 土样档案 | 样品编号、取样探方、取样层位 |
| 测年鉴定 | `dating_test` | 测年记录 | 送检样品、测年方法、测年结果 |
| 文物修复 | `restoration_record` | 修复档案 | 修复对象、病害类型、修复方法 |
| 保存环境 | `conservation_env` | 环境记录 | 保存空间、温度读数、湿度读数 |
| 陶器类型学 | `ceramic_typology` | 类型记录 | 器物编号、器型类型、纹饰描述 |
| 发掘日志 | `daily_journal` | 日志档案 | 发掘日期、所属探方、工作内容 |
| 测绘记录 | `survey_mapping` | 测绘数据 | 测绘对象、测绘方法、控制点数量 |
| 田野报告 | `field_report` | 报告档案 | 报告编号、所属遗址、报告章节 |
| 学术论文 | `academic_paper` | 论文档案 | 论文标题、研究遗址、作者团队 |
| 合作团队 | `cooperation_team` | 团队档案 | 团队名称、所属机构、参与人员 |
| 公众传播 | `public_outreach` | 传播资料 | 资料名称、传播主题、目标受众 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 样包关系迁移（土样/测年存量 → 记录级样包）

迁移能力独立于通用模块数据：旧土样、测年记录仍保存在 `modules` 表且**只读不改**，
迁移另用记录级表（`sample_packages`、`dating_submissions`、`lab_acceptances`、
`migration_ledger`、`migration_meta`），见 `backend/app/migration_store.py`。

### 关键规则

- **旧档保留**：生效前的样品记录 `id`、旧查询字段（`样品编号`/`送检样品`）原样保留，
  迁移前后 `modules` 表 JSON 逐字节一致；旧编号查询始终可用。
- **对照凭据**：每条旧土样换写为一个记录级样包，签发稳定凭据 `migration_ref`
  （`MAP-SAMP-<旧id>`），新样包号 `PKG-<旧id>`。
- **版本状态机**：`legacy → enabling → enabled`，可 `pause`（暂停，恢复原格式服务）、
  `rollback`（回切），每次切换写入 `migration_ledger` 留痕；`activate` 记录生效时间。
- **两处测年接口凭凭据关联**：
  - 保管员送检 `POST /api/sample-package-migration/submissions`；
  - 实验室受理 `POST /api/sample-package-migration/acceptances`（先签实物，再关联凭据）。
- **不重复送检**：同一实际样包已有在途送检、或已被实验室签收的，再次送检被拦截；
  同一送检号超时补报幂等，不产生新的在途送检。
- **未知回执不算通过**：凭据无法对应旧档的受理只登记为「待核」，绝不算检测通过，
  且不影响其旧编号查询。
- **签收校对**：`POST /api/sample-package-migration/reconcile` 核出新旧格式同一签收，
  并在 `next_step` 指明下一步该凭哪份回执（`LAB-xxxx`/送检号）办理确认。
- **暂停/回切可回溯**：`POST /api/sample-package-migration/trace-acceptance`
  在暂停或回切后仍能找回原签收情况。

### 典型流程（旧版页面 SAMP-999 / 实验室 LAB-999）

1. 保管员在旧版土样页面递交 `SAMP-999`（迁移未启用，送检暂无凭据，登记席只看到超时）；
2. 实验室先签实物 `LAB-999`（凭据可对照样包，但不自动关联无凭据的旧送检）；
3. 启用迁移换写样包关系，保管员从旧版页面按**同一送检号**补报并带上 `migration_ref`；
4. `reconcile` 核出 `LAB-999` 与送检号 `SAMP-999` 同一签收，`next_step` 指引凭 `LAB-999` 确认年代。

前端入口：导航「样包关系迁移」（`/sample_package_migration`）。

### 测试

```bash
make test-migration
# 或
cd backend && .venv/bin/python -I tests/e2e_sample_package_migration.py
```
