# V3 开发计划 — 产品化底座（v1.0 定稿）

**Stage 1 一键诊断报告 + 面向车队监控/AI 诊断的可扩展底座**

| 字段 | 值 |
|---|---|
| **架构文档** | `docs/v3_design_doc.md`（v1.29） |
| **架构图** | `docs/diagrams/stf_v3_final_architecture.excalidraw`（图文强制同步；预览由 `diagrams/render_excalidraw.py` 生成） |
| **决策存档** | `.lavish/v3_dev_plan_decisions.html`（D1–D9，2026-09-08，本地不提交） |
| **Ticket 前缀** | `PROD-XX` |
| **版本** | v1.44（2026-12-02 两次告警后：隧道记录与卡死重启、告警逐次结果） |
| **作者** | Xiangzhu Yan |
| **最后更新** | 2026-11-22 |

## 0. 本计划的定位

V3 是最终产品形态，V1/V2 是学习版并将废弃。本计划要交付两样东西：

1. **Stage 1 闭环**：注册 → 加车 → 上传 → 一键诊断报告 → 历史，真实 pilot 用户可用。
2. **底座**：Stage 1 之后的每一项功能（报告内追问、车队病历接入、Dashboard、主动触发、相似案例）都只需"加模块 / 加表"，不需要回头改所有权、身份标识或拆分单体。§4 列出这些后续功能作为底座的验证用例。

判断"底座撑不撑得住"的方法：把 §4 的每个后续功能走一遍架构，凡是要改所有权语义、改车辆身份标识、拆单体的，就是地基裂缝，必须在 PROD-01 修掉；凡是加表、加模块的，地基成立。

### 0.1 决策板结果（2026-09-08，D1–D9，详见设计文档 v1.2）

| # | 决策 | 结果 |
|---|---|---|
| D1 | 一台车归谁管 | **挂 workshop**：`workshops` + `memberships`，成员看本 workshop 全部车；车主不建模 |
| D2 | 怎么认出一台车 | **VIN = 身份**（必填、workshop 内唯一）；**车牌 = 可选标签**（只显示、可改、无约束）；品牌型号必填 |
| D3 | 代码放哪 | **同仓新目录** `stf_v3/` + `obd-ui-v3/`；前端已按原定目录实现，本地启动脚本也在前端目录；硬约束 A 可迁出 / B 不绑死（见 §2.3） |
| D4 | 登录注册 | **fastapi-users** + 邀请码 |
| D5 | 任务队列 | **procrastinate**（Postgres 上的任务队列，零新组件），模块 `jobs` |
| D6 | 前端开工时机 | issue #270 前端和上线配置已合入，维护者于 2026-11-09 部署上线；第一轮公网桌面验收见 issue #279，真实设备、手机与弱网验收仍未完成 |
| D7 | 本地模型来源 | **唯一一个 vLLM**，V1/V2/V3 共用；换模型统一换、两套 golden 各跑一遍 |
| D8 | Jetson 数据归属 | **要求级**：每笔上传 100% 绑定唯一车档；转存不丢归属；诊断时品牌型号找手册、VIN 找历史。实现细节由 PROD-01 定 |
| D9 | 不做清单 | **接受**，且每项须留档"回头条件"（§4） |

已由 AI 自行决定的小项（可推翻）：数据库用同一 Postgres 实例新建 database `stf_v3`；eval runner 与工具同策略复制进 V3；成员角色初版只有 `manager` / `technician`；Jetson 过渡期同时推 V2 与 V3（配置级改动，V1/V2 退役删一行）。

## 1. 范围边界

### 1.1 In Scope（Stage 1）

- 独立新库 `stf_v3`（PostgreSQL + pgvector）+ Alembic 初始迁移（含 procrastinate 任务表）
- FastAPI 后端，**模块化单体**：`auth / workshops / vehicles / ingest / diagnosis / knowledge / jobs`，每个模块拥有自己的表、路由、服务接口；模块间只经服务接口调用
- fastapi-users + 邀请码注册 + JWT；workshop 成员隔离，鉴权唯一入口 `can_access_vehicle()`
- 车档：VIN 身份、车牌标签、品牌型号必填
- 上传薄层：Jetson 原生 TSV + Yamaha 双通道 CSV，sha256 去重，其余 422；只入库不诊断；**每笔绑定车档**
- 知识库：`manuals` 元数据 + Markdown/图片文件从 V2 一次性拷贝；**无 pgvector、无 rag_chunks、无向量化**（2026-09-11 决定）；手册转换走 `jobs`（宿主机 GPU worker 消费，替代共享卷文件协议）
- Agent 核心：Pydantic AI 运行时，V2 工具组复制进 V3，子代理 = agent-as-tool，vLLM/qwen 适配层，云端接口仅供对比
- 诊断编排：诊断作为 job 独立于 HTTP 连接运行；SSE 订阅进度；messages / audit_events / reports 回写；断线回放
- **OpenAPI 契约**：M1 起每个里程碑交付（自动生成 + 人工注释），供任何一方做前端
- Golden 评测门槛移植到 V3（manual lane 0.831 / OBD 0.938 基线）
- 与 V1/V2 在 PolyU 服务器并存部署（独立 Compose 文件、独立端口、nginx 前缀），共用 Postgres 实例 / vLLM / nginx
- Pilot 运维底线：备份与恢复演练、audit 保留策略（jobs 定时）、结构化日志、运维手册、队列运维演练

### 1.2 Out of Scope

见设计文档 §1.11 非目标清单（A3）。每项的回头条件在本计划 §4。`obd-ui-v3/` 的 Stage 1 前端和同源 BFF 已于 2026-11-09 上线；PROD-12～14 的第二轮及实机验收仍待完成。

## 2. 里程碑与关键路径

### 2.1 里程碑总览

| 里程碑 | 目标 | Ticket | 粗估 | 状态 |
|---|---|---|---|---|
| **M0 地基决策 + 代码设计** | 设计文档变成可直接编码的蓝图 | PROD-01 | 2–3 天 | ✅ 完成（2026-09-11） |
| **M1 行走骨架** | 空壳系统在服务器上跑起来，OpenAPI 契约 v1 | PROD-02 ~ 04 | 4–5 天 | |
| **M2 数据入口** | 数据能进来、知识库能用、队列上线 | PROD-05 ~ 07 | 3–4 天 | |
| **M3 Agent 核心** | 诊断脑子在新运行时里不掉分 | PROD-08 ~ 10 | 6–8 天 | |
| **M4 S1 诊断闭环** | 一键报告在后端跑通，Swagger 可走完全流程 | PROD-11 | 3–4 天 | |
| **M5 前端 Stage 1** | 用户能在手机上用 | PROD-12 ~ 14 | 6–8 天 | **2026-11-09 PolyU 上线并完成公网桌面第一轮验收；手机、弱网与真实设备验收待完成** |
| **M6 Pilot 上线** | 真实用户开始用 | PROD-15A 运维底线 · PROD-15B Pilot 上线 | 15A 2–3 天 · 15B 1–2 天 | 15A 不依赖前端，可立即开工；15B 依赖 M5 + 15A |

粗估为 AI 主力开发 + 用户评审的工作日，不含等待评审与服务器排队。

### 2.2 关键路径

```
M0 PROD-01 (代码设计蓝图)
    │
    ▼
M1 PROD-02 (新库 + 初始迁移)
    │
    ▼
M1 PROD-03 (后端骨架 + Auth + workshop/车辆)  ── 交付 OpenAPI 契约 v1
    │
    ├────────────────────┬────────────────────┐
    ▼                    ▼                    ▼
M1 PROD-04           M2 PROD-05           M2 PROD-06
(并存部署 + CI       (上传薄层 + 车档绑定)  (知识库拷贝 + jobs 队列
 + 可迁出/不绑死检查)     │                    + GPU worker)
    │                    ▼                    │
    │                M2 PROD-07 (Jetson 接入)  │
    │                    │                    │
    └──────────┬─────────┴────────────────────┘
               ▼
M3 PROD-08 (Pydantic AI 运行时 + 工具组)
    │
    ├────────────────────┐
    ▼                    ▼
M3 PROD-09           M3 PROD-10
(模型适配 + 云端)    (Golden 评测移植)
    │                    │
    └──────────┬─────────┘
               ▼
M4 PROD-11 (诊断 job + SSE + 回写 + 回放)  ── OpenAPI 契约 v2 (Stage 1 全部端点)
    │
    ├────────────────────────────┐
    ▼                            ▼
M5 PROD-12 ~ 14              M6 PROD-15A (运维底线：备份 / 归档 /
(前端代码部分实现；               日志落盘 / 试点前必做项，不依赖前端)
 PolyU/实机验收待续)
    │                            │
    └─────────────┬──────────────┘
                  ▼
M6 PROD-15B (Pilot 上线：第一批真实用户)
```

### 2.3 Definition of Done（每张 ticket 通用）

一张 ticket 只有满足以下全部条件才算 DONE：

- 代码合并，测试通过（离线单测用 Pydantic AI TestModel，不打真实 LLM）
- **Golden 评测不掉分**（PROD-10 之后对每次改动生效）
- `docs/v3_design_doc.md` + 本计划 + 架构图在**同一提交**内同步（预览 SVG 用 `render_excalidraw.py` 重新生成）
- 隐私边界保持：工具只返回文本摘要，不返回原始传感器数组
- **数据归属不变量（D8）**：任何一笔入库的原始数据都能查到所属车档；不允许 `V-UNKNOWN`
- **可迁出 / 不绑死（D3）**：`stf_v3/`、`obd-ui-v3/` 不 import 老代码；前端契约测试读本目录 OpenAPI 字节快照，CI 核对仓库规范文件；两条自动化检查（拷到空目录测试全绿；删掉 `diagnostic_api/ obd_agent/ obd-ui/` 后 V3 照常构建）通过
- OpenAPI 契约与代码一致（CI 生成并 diff）
- 走 CLAUDE.md 验证闭环：PR → 维护者安排分支部署与切换 → 线上 E2E（后端 ticket 用 Swagger / curl，前端 ticket 用浏览器）→ 用户拍板合并；配置 PR 的 CI 通过不等于已上线
- **测试补齐（§2.4）**：新功能同时扩展 `scripts/smoke_e2e.py`；接口级集成测试覆盖新端点；部署前后跑 `scripts/isolation_check.sh snapshot / compare`
- **PR 附"挑战清单"**：3–5 条"你可以试什么、预期看到什么"，供用户在 Swagger / curl 上挑战
- V1/V2 在服务器上继续正常运行（并存不互扰）

### 2.4 测试策略（2026-09-11 对齐；所有测试都要补齐）

八类测试，前四类跑在代码上，后四类跑在部署上。明确不做：压测、混沌、覆盖率 KPI。

| 类别 | 回答什么 | 在哪跑 | V3 落点 |
|---|---|---|---|
| 单元 | 这段逻辑本身对不对 | CI，每 PR，秒级 | `stf_v3/tests/test_unit_*.py` |
| 集成 | 和真实 Postgres / 队列一起对不对 | CI 临时 Postgres（PROD-04）或服务器一次性库 | `tests/test_migrations.py`、`tests/test_api_*.py`（ASGI 客户端 + 真库） |
| 前端离线与浏览器 | 同源 BFF、移动流程、Windows 启动器是否符合契约 | CI，每前端 PR；模拟 V3，不能代替公网验收 | `obd-ui-v3/` 的类型、lint、单元/契约、Playwright、启动器和镜像构建 |
| 契约 | 接口形状、表结构、模块边界有没有悄悄变 | CI，秒级 | `scripts/export_openapi.py --check`、前端 OpenAPI 快照逐字节比对、`alembic check`、import-linter |
| 入口配置 | V3 前端、旧站回滚及可信真实 IP 是否按设计 | CI 配置检查 + 维护者部署后实测 | Compose 展开、Nginx 语法及可信/不可信来源转发；PolyU 日志卷写入、网页和 API 健康检查 |
| Golden 评测 | 换提示词 / 模型后诊断质量有没有掉 | 服务器 GPU，只在动 Agent 时 | PROD-10 移植 |
| 端到端冒烟 | 真实用户流程在线上能否走完 | 分支部署后 | `scripts/smoke_e2e.py`（每张 ticket 追加步骤） |
| 部署核验 | 部署完的东西是不是预期的那份 | 每次部署后 | `scripts/check_schema.py`；PROD-04 补 `deploy_check.sh`（容器新鲜度、head、worker、health） |
| 隔离回归 | V1/V2 有没有被 V3 碰坏 | 每次部署前后 | `scripts/isolation_check.sh snapshot` / `compare` |
| 运维演练 | 备份能恢复吗、队列卡了能救吗 | 每个里程碑一次，人工按手册 | PROD-06、PROD-15A |

CI 两层（PROD-04）：GitHub 上跑单元 + 契约 + 集成；服务器上跑冒烟 + 部署核验 + 隔离回归，结果以一张表进 PR。

### 2.5 开工前审核流程（2026-09-14 定，自 PROD-06 起每张 ticket 适用）

每张 ticket 在写任何代码之前走**三轮 Lavish 审核**，每轮由用户拍板后才进下一轮；三轮追加在同一份页面（`.lavish/prodNN_plan_review.html`，本地不提交），决策来源集中一处。可调用的技能 `.claude/skills/ticket-kickoff/SKILL.md` 是本节的执行模板。

| 轮次 | 内容 | 用户做什么 |
|---|---|---|
| **一 · 高层介绍** | 现状（含服务器实况）、打算做的事、验收目标、需求层决策、"我自己定的"。通俗语言，正文**不出现代码路径 / 类名 / 目录名**；页尾一个折叠的"涉及文件"清单（每文件一行说明用途）是唯一例外。每件事**不附**测试方法 | 拍方向与需求层决策 |
| **二 · 失效模式（盲审）** | 一个**看不到代码**的子代理，只凭第一轮文字 + 验收目标 + 环境事实 + 分类清单（数据丢失 / 归属越权 / 部分失败 / 并发重复 / 外部依赖 / 升级回滚 / 可观测 / 运维 / 密钥隐私 / 时间费用 / V1V2 互扰）列出失效模式；AI 另补一份"来自代码细读"的清单，分开标注。每条编号 `FM-n`，附**推荐**（处理 / 推迟 / 接受） | 只改不同意的条目，其余默认按推荐 |
| **三 · 测试方案** | 每条"处理"的 FM 至少一条测试（单元 / 集成 / 契约 / 端到端冒烟 / 部署核验 / 隔离回归 / 运维演练 / golden），编号 `T-n` 标明覆盖哪些 FM、怎么做、预期看到什么、在哪跑；"推迟"的 FM 写回头条件进 §4 | 通过后才开工 |

交付核对板（§2.3 DoD）在原有"通俗说明 → 代码锚点 → 测试结果"之外加一列 **FM → T → 结果**，让每条风险都能追到盖住它的测试。代码锚点只出现在核对板，不出现在计划页。

**为什么**：PROD-06 第一版计划页里近半句子指向类或目录，影响判断方向；按功能清单推导的测试会漏掉"两件事一起坏"的场景；盲审避免被已知实现绑住思路。

## 3. Tickets

### 3.1 M0 — 地基决策 + 代码设计

#### PROD-01 — 代码设计蓝图

Owner: AI Application Engineer
Depends on: 本计划 v1.0（已定稿）
Status: **✅ DONE**（决策 2026-09-08；蓝图 v1.0 经 Lavish 评审通过 2026-09-11，
`docs/plans/2026-09-08-v3-code-design.md`。评审确认两处产品默认：技师可做全部日常
操作、manager 独占删车/发码/设备/手册；登录用用户名、忘记密码由 manager 重发码）

**目标**：把设计文档 v1.2 变成可以直接编码的蓝图，并把 D8 等"要求级"决策落成具体机制。

**实现方法**：

1. 产出代码设计文档 `docs/plans/2026-09-XX-v3-code-design.md`：
   - 目录布局：`stf_v3/`（`app/{auth,workshops,vehicles,ingest,diagnosis,knowledge,jobs}`、`alembic/`、`tests/`、`evals/`、`Dockerfile`、`pyproject.toml`）与 `obd-ui-v3/`；`infra/docker-compose.v3.yml`
   - 模块图：各模块的表、路由前缀、服务接口签名、允许的依赖方向（`diagnosis → knowledge / vehicles / ingest / jobs`，反向禁止）
   - API 契约 v1（OpenAPI 草案）：Stage 1 全部端点 + SSE 事件类型清单（与 audit_events.event_type 同名）
   - DDL：初始迁移全部表与约束（含 D1/D2 修订：workshops、memberships、vehicles.vin/plate）
   - **D8 机制**：设备如何表明"我是哪台车"（选定方案 + 理由，写给自己看，不再上决策板）、日志内 VIN 与车档核对规则、过渡期双推
   - jobs 设计：任务清单（手册入库 / 诊断 / 定时）、队列划分（GPU 队列并发 1）、重试与超时策略、宿主机 worker 连库方式
   - 可迁出 / 不绑死两条自动化检查脚本的设计
2. "底座验证"表：对 §4 每一项写一行"将来动哪张表 / 哪个模块"，证明不动地基。

**交付物**：

- `docs/plans/2026-09-XX-v3-code-design.md`（经 Lavish 评审）
- 本计划 v1.1（PROD-02 ~ 04 细化到 ticket 级）

**验收标准**：

- 代码设计文档经用户 Lavish 评审通过
- §4 每一项在"底座验证"表中都只涉及"加表 / 加模块 / 加列"，无一项需要改所有权或身份标识
- 模块依赖方向无环
- D8 的三条要求各自对应到具体的表 / 字段 / 校验

---

### 3.2 M1 — 行走骨架

#### PROD-02 — 新库与初始 Alembic 迁移

Status: **✅ DONE**（2026-09-11，分支 `prod-02-db-migration`；服务器上 `stf_v3` 库已建并升级到 `a1b2c3d4e5f6`，四项校验全过，V1/V2 基线不变；详见 PR）
**目标**：`stf_v3` 数据库建立，全部 Stage 1 表一次迁移到位；`stf_v3/` 包骨架成形（src 布局，自带依赖 / Dockerfile / Alembic / 测试）。
**方法**：同一 Postgres 实例新建 database（`scripts/create_database.sh`，两个角色：owner `stf_v3`、runtime `stf_v3_app`）；按蓝图 §4 手写初始迁移（12 张业务表，**无 pgvector / rag_chunks**）+ procrastinate 自带 schema + 运行角色授权（audit_events 只给 INSERT/SELECT）；`alembic check` 保证模型与迁移一致；校验脚本 `scripts/check_schema.py` 四项检查；import-linter 合同。
**验收**：空库 `upgrade head` 一次通过；`alembic check` 无漂移；`downgrade base` 后表全部消失、再 `upgrade` 成功；表与列与模型逐一对应；插入无车档的 `obd_logs` 被数据库拒绝；`stf_v3_app` 对 `audit_events` UPDATE/DELETE 被拒；单 head；V1/V2 健康检查与迁移版本不变。

#### PROD-03 — 后端骨架、Auth、workshop 与车辆模块

Status: **✅ DONE**（2026-09-11，分支 `prod-03-backend-skeleton`；服务器：19 个 pytest 全过、冒烟 23 步全过、隔离回归通过；详见 PR）
**目标**：模块化单体骨架成形，用户能注册、登录、在 workshop 里建车档、发设备凭证；OpenAPI 契约 v1 落盘。
**方法**：FastAPI 应用按模块分包（src 布局）；`auth`（fastapi-users JWT，用户名登录，自写邀请码注册：锁码 → 建用户 → 入组 → 核销同一事务）；`workshops`（成员、角色、邀请码；因分层需要其端点由 auth 路由提供）；`vehicles`（车档 CRUD、VIN 不可改、软删除、设备凭证只存哈希、`can_access_vehicle()` 唯一鉴权入口，无权一律 404）；structlog JSON；`/health` 含队列积压；`scripts/export_openapi.py` → `docs/api/v3_openapi.json`（12 个路径）；`scripts/create_workshop.py`；`scripts/smoke_e2e.py`；`scripts/isolation_check.sh`。
**验收（已达成）**：邀请码 → 注册 → 登录 → 建车 → 列车 → 改车牌 → 发码 → 技师注册 → 设备凭证 → 吊销 → 软删全链路（冒烟 23 步）；非成员访问返回 404、角色不足 403；全后端只有一处权限判断入口；无效 / 重复邀请码 422；VIN 重复 409、格式错误 422；OpenAPI 可用。

#### PROD-04 — 并存部署、CI 与迁移性检查

Status: **✅ DONE**（2026-09-13，分支 `prod-04-deploy-ci`；计划页 `.lavish/prod04_plan_review.html` D1 = 对外可达、D2 = GitHub Actions）
**做了**：`stf-v3-api` + `stf-v3-worker` 常驻（独立 Compose 项目 `-p stf_v3`，镜像带 git commit 标签；worker 跑空的 procrastinate 应用 + 每分钟心跳）；nginx 新增 `upstream api_v3` + `/v3/auth/`（复用 auth 限流）+ `/v3/`（SSE 参数），V1/V2 块未动；`/v3/health` 别名（含 commit）；`.github/workflows/v3.yml` 四个 job（unit+contract、integration 临时 Postgres 15、portable、unbound 每晚）；`scripts/deploy_check.sh`（5 项）、`check_portable.sh`、`check_unbound.sh`；冒烟改走 `/v3/health` 并在 8003 + 一次性库上跑；CLAUDE.md 新增 V3 部署段；服务器 `infra/.env` 补三项密钥（不入库）。
**服务器结果**：deploy_check 5/5 PASS；失败演练：commit 不匹配 FAIL（推脚本未重建时自然出现）、worker 停止 FAIL（心跳 + 容器状态）；`/v3/health`、`/v3/docs` 服务器内与公网（stf-diagnosis.dev）均 200，V1 `/health` 与旧前端 200；API 重启 3 s 恢复；冒烟 23/23 PASS（8003 + stf_v3_test），正式库 smoke 残留 0；只读探测 openapi 200 / 错密码 400 / 无 token 401；日志无密钥；隔离回归 PASS。
**抓到的问题（已修）**：① podman-compose 默认项目名 = 目录名 `infra`，V3 被放进 V1/V2 同一个 pod，`down` 试图拆共享 pod → 一律 `-p stf_v3`；② nginx.conf 是单文件 bind 挂载，`git pull` 换 inode 后容器内仍是旧文件，`nginx -s reload` 无效 → 改配置必须重建 nginx 容器；③ deploy_check 容器年龄计算丢时区 → 修。

**issue #270 前端 PR #277 补充（代码与 CI，未部署）**：Windows 本地联调的
setup、事件循环 selector 与启动入口放在 `obd-ui-v3/scripts/`，测试在
前端目录；V3 后端核心入口未为本机启动而改动。V3 CI 新增 Node 24
前端 job，检查 Windows 启动器、类型、lint、单元/契约、浏览器流程及
容器镜像构建；上游 Python/Jetson job 保留。PolyU Compose/Nginx
入口切换不属于该 PR，不把它记为已部署。

**issue #270 上线配置 PR ③（待维护者部署）**：独立 V3 Compose 新增
`stf-v3-frontend` 与日志具名卷；PolyU host network 下前端只在本机
3002 服务、调用本机 8002 API。Nginx 根路径及 `/api/auth/` 指向前端，
V1/V2 与 `/v3/` 路由不动；认证入口沿用限流，仅从本机 cloudflared
连接信任 `CF-Connecting-IP` 并将解析后的客户端地址作为 `X-Real-IP`
传给 BFF。旧网页保留回滚，但不在常规 PolyU 启动列表里。前端契约测试
改读 `obd-ui-v3/` 内的 OpenAPI 字节快照，CI 与仓库级规范文件逐字节
核对，临时独立目录测试验证该契约测试可迁出。新增 Compose/Nginx
配置与代理行为测试；部署、服务器日志卷 UID 1001 写权限、公网链路
和回滚演练由维护者执行，CI 不能代替这些实测。

**PR #278 维护者复核后补充（未部署）**：V3 全项目 `down` 后重启 API、
worker、frontend 三个服务；部署核验新增第 11 项，检查前端容器 30 分钟
内创建、3002 健康接口及镜像提交标签。正式前端切换前核对线上 OpenAPI
是否含 `/v3/manuals/{manual_id}/sections`；旧后端缺失时先按 `main` 部署
后端，再继续前端切换。V1/V2 例行部署不再构建或启动旧网页；旧镜像仍保留
用于回滚。以上为代码与操作说明，服务器验收仍由维护者执行。

**目标**：V3 后端在 PolyU 服务器上与 V1/V2 并存运行；每个 PR 自动跑测试和两条迁移性检查。
**方法**：`infra/docker-compose.v3.yml`（`stf-v3-api`、`stf-v3-worker`、`stf-v3-frontend`，独立端口）+ nginx 路由前缀；共用 Postgres 实例与 vLLM（配置连接）；GitHub Actions：pytest（离线）+ OpenAPI diff + 可迁出检查（拷贝两目录到空目录跑测试）+ 不绑死检查（临时检出删除老目录后构建）；部署步骤追加到 CLAUDE.md。
**验收**：服务器上 V1/V2/V3 健康检查同时通过；Cloudflare 隧道能访问 V3 `/health`；CI 四项在 PR 上绿灯。

### 3.3 M2 — 数据入口

#### PROD-05 — 上传薄层与文件存储 — **DONE（2026-09-13，PR #243）**

**目标**：日志文件能上传入库并绑定车档，不触发诊断。
**方法**：`ingest` 模块：上传端点挂在车辆之下；格式嗅探（仅 tsv / yamaha，其余 422）、sha256、`(vehicle_id, sha256)` 唯一、原始字节落文件存储、`obd_logs` 记录；日志内读到 VIN 时与车档核对，**不一致直接拒收 422 `vin_mismatch`、不落盘不入库**（决策 D2，2026-09-13：原"照常入库 + 告警"改为拒收，错车数据永远进不了库；错误信息指出文件 VIN 对应同车队哪台车）。
**验收**：两种格式上传成功并可下载原字节；第三种格式 422；同文件二次上传返回已存在；上传后 `diagnosis_conversations` 无新增行；每条 `obd_logs` 都能 join 到车档；VIN 不一致的日志被拒且有 `ingest.vin_mismatch` 告警日志。
**开工前决策（Lavish `.lavish/prod05_plan_review.html`，2026-09-13）**：D1 本轮不碰真 Jetson（curl 模拟设备验收；Jetson 双推待 PROD-06 后单开小 ticket）；D2 VIN 不一致拒收；D3 备份按原计划等 PROD-15（此前 V3 只装测试数据）。
**实现**：`stf_v3/src/stf_v3/ingest/{parsers/,schemas,storage,service,router}.py`；5 个端点（成员上传 / 设备上传 `X-Device-Token` / 列表 / 元数据 / 原字节下载）；解析器从 V2 复制（`jetson_tsv.py`、`yamaha_csv.py`，去 VIN 假名化，只嗅探前 64 行；Yamaha 判定收紧为首行 `# Yamaha Dual`）；存储 `<卷>/<vehicle_id>/<log_id>.<ext>`，具名卷 `stf_v3_obd_logs`（api + worker 挂载）；单文件上限 50 MB（413）；只收 multipart；删车不删文件；**无新迁移**。蓝图 O2 已解：Yamaha 起止时间取 `# Start:` / `# End:` 行。
**测试**：`test_unit_ingest.py` 12 个函数 16 用例（嗅探 / 解析器 / 存储 / 反例）、`test_api_ingest.py` 11 个（两格式、422、重复、413、非成员 404、D2 拒收两入口、设备 token 三种 401、下载比对、删车 404、归属不变量）；夹具 `tests/fixtures/`（假 VIN，≤ 40 行）；`smoke_e2e.py` 23 → 32 步；`deploy_check.sh` 第 6 项（存储卷可写）；`isolation_check.sh` 快照加 V1 日志卷文件数；OpenAPI 13 → 17 路径。
**修订（2026-11-10，issue #257）**：真车 Honda Jazz 首次 V3 上传后发现网页“行程”时间晚 8 小时——解析器沿用 V2 把记录仪的本地钟点当 UTC。改为按香港时间（UTC+8）解读（`parsers/base.py` `LOGGER_TZ`），`obd_logs.recorded_start/end` 读出时以香港时间表示（`LoggerWallClock`：钟点与日志行一致，诊断上下文里的时间段与工具读到的行对得上）；迁移 `e5a9c3f1d8b4` 把存量记录提前 8 小时。诊断工具读日志行的 `loader.py` 未改（评测受管路径，行内钟点本就自洽）。测试：`test_unit_ingest.py` +2（香港时间解读、列类型读出）、`test_api_ingest.py` 改为断言 `+08:00`、`test_migrations.py` +1（存量平移与回退）。

#### PROD-06 — 知识库拷贝与 jobs 队列 — **DONE（2026-09-14，PR #245）**

**目标**：V2 的手册知识库在 V3 可用；procrastinate 队列上线，手册入库改由队列异步执行；完成一次队列运维演练。
**方法**：一次性脚本拷贝 `manuals` 元数据行 + 每本手册的**整个目录**（Markdown、图片、原始 PDF、HARNESS-30 索引 sidecar）到 `stf_v3`（**不拷 rag_chunks，不做向量化**）；`jobs` 模块（procrastinate app、队列划分、重试策略、stalled 回收）；`stf-v3-worker` 容器；宿主机 GPU worker 直连库消费 `gpu` 队列（并发 1），V2 文件协议退役；手册入库包成 job，进度写库供 UI 查询。
**开工前三轮审核（§2.5 首次执行，`.lavish/prod06_plan_review.html`，2026-09-14）**：D1 **新手册入库一步到位**——MinerU 转换 → 建目录树与索引 → 章节摘要 → 八道质量门 → 全过才"已入库"，**marker 在 V3 不再使用**（用户否决两段式："没有几分钟内可读的 SLA，中间会读到粗版资料"）；宿主机 worker 不走蓝图 R2 的薄脚本退路，而是用用户级 `uv` 装 V3 专属 Python 3.11 环境直接跑 V3 代码（用户："不要为注定退役的东西写适配层"）；盲审子代理 27 条 + 代码细读 10 条失效模式，全部按推荐处置（处理 30 / 推迟 3 / 接受 4）；19 条测试 T-1 ~ T-19 每条对应 FM。
**验收**：V3 库中 manuals 行数与 V2 一致（2），两本均以索引轨被 V3 读取器加载（目录树、章节、图片、搜索）；提交一份新手册 → job 完成 → 列表 / 目录树 / 搜索命中；损坏 PDF → 重试到上限后失败且原因可见；**运维演练四项各做一遍并写进运维手册**（`docs/v3_ops_runbook.md`）：查积压与卡点、看死信及原因、手动重试失败任务、worker 重启后进行中的任务被正确回收（`jobs.recover_stalled` 每 2 分钟回收 stalled 任务）。
**实现**：`stf_v3/src/stf_v3/knowledge/{schemas,service,router,tasks,ingest}.py` + `knowledge/pipeline/`（从 V2 `manual_pipeline` 复制，加按手册隔离的摘要缓存）+ `knowledge/{manual_fs,manual_index}.py`（复制）；6 个端点（列表 / 详情 / 目录树 / 搜索 / 上传投任务 / 删除，公共库：成员可读、manager 可写、搬来的 seed 手册接口不可删）；任务 `knowledge.ingest_manual`（gpu 队列，永久性错误不重试，瞬时错误最多 3 次，MinerU 产物与摘要缓存持久化可续跑）、`knowledge.gpu_heartbeat`、`jobs.recover_stalled`；`stf_v3/gpu_worker/{install.sh,stf-v3-gpu-worker.service}`（uv → Python 3.11 → `venv-stf-v3` → `stf_v3[gpu]`；MinerU 为外部 CLI `STF_V3_MINERU_BIN`；11 项自检）；`scripts/copy_manuals_from_v2.py`（JSON 导出输入，逐文件 sha256 校验，V2 密码不经过 V3）；`scripts/queue_ops.sh`（status / failed / retry / cancel / drill）；具名卷 `stf_v3_manuals`；`/v3/health` 增加 gpu_worker、分队列积压、磁盘余量；`deploy_check.sh` 第 7 项（宿主机 worker 存活且提交号一致）、第 8 项（磁盘 ≥ 30 GB）；隔离快照加 V1 手册卷文件数与 V2 marker-worker 状态；**无新迁移**。
**测试**：`test_unit_knowledge.py` 13、`test_api_manuals.py` 8；契约新增"接口层不许导入流水线"（import-linter）+ 运行时 sys.modules 检查；`smoke_e2e.py` 32 → 39 步；OpenAPI 17 → 21 路径；服务器实测见 PR #245 验证表（Corolla 277 页整条链耗时与费用、损坏 PDF 失败路径、运维四项 + kill -9 回收）。
**issue #270 后端来源接口（本地实现，未上线）**：新增成员可读的
`GET /v3/manuals/{manual_id}/sections` 与
`GET /v3/manuals/{manual_id}/assets/{asset_path}`，只读取已入库手册的
转换版 Markdown 章节及该手册目录下受限图片；索引与正文须同属该手册，
歧义章节拒绝猜测，图片限制类型、大小和路径。对应离线单元测试和 OpenAPI
已更新；真实手册卷、数据库权限与 PolyU 服务器链路仍待验收，原 PROD-06
已完成的入库/队列验收状态不因此改变。
**issue #279 第一轮验收修复**：旧流程入库的 TRICITY155 正文名为
`tricity155.md`，原来源接口只接受 `<manual_id>.md`，导致章节及图片均返回
`409 manual_not_readable`。来源接口现在对同目录索引核对手册编号、正文路径和
`content_sha256` 后读取索引声明的正文；无索引时维持编号文件名约束。坏索引、
缺失或哈希不符均拒绝读取；手册文件和评测基线不变。离线回归测试覆盖章节、
图片及拒绝路径，线上 TRICITY 报告待维护者合并部署后复测。
**PR #280 评审性能修复**：索引校验的通过或 `409 manual_not_readable` 结果
按索引与正文各自的路径、`st_mtime_ns`、`st_size` 缓存；文件元数据不变时，
连续读取章节和图片不再重复解析索引及计算正文 SHA-256，任一文件变化则
重新校验。首次读取或文件变化时仍需同步校验；线上长章节性能及 TRICITY
来源仍待维护者合并部署后复测。
**issue #292 表格内图片（2026-11-17）**：MinerU 把表格里的图写成表格 HTML
中的 `<img src="images/<文件名>">`。`pipeline/compose.py` 原样写入表格 HTML，
却只复制独立图片，所以表格里引用的图从未进入手册的 `images/`（TRICITY155
缺 147 张；Corolla 的表格里没有图）。现在写入表格时一并复制，只接受
`images/` 下的单层文件名；源文件缺失时记入构建报告 `table_images.missing`，
不阻断入库。存量 TRICITY155 已用当初的转换输出补齐 147 张：该输出与线上
正文逐字节相同，只新增图片文件，正文和索引不变；线上图片查找 147/147
可读。测试：`test_unit_pipeline_compose.py` 2 项。
**手册图表说明文字（2026-11-17）**：MinerU 把表格和图片的说明、脚注给成
`{'type': 'text', 'content': …}` 这样的结构列表，`pipeline/stream.py` 直接用
`str()` 拼接，程序格式原样写进了正文（TRICITY155 102 处 / 91 行，Corolla 900 处
/ 855 行），读者和诊断 AI 都会读到。现在取出其中的文字，说明内的换行改为空格，
单个字符串的说明也不再被拆成单字。存量两本手册已就地修正：只替换这些说明行，
行数和各节 `md_lines` 不变，同步更新索引 `content_sha256`；原文件备份在服务器
`~/stf_v3_manual_fixes/20261117_caption_text/`。等价性用当初的 MinerU 输出验证：
Corolla 用修复后代码重建的正文与就地修正结果逐字节相同；TRICITY155 对旧代码
重建结果做同样替换，也与修复后重建逐字节相同。线上两本共 1760 节全部可读，
无残留。测试：`test_unit_pipeline_stream.py` 2 项。

**抢救表格与 PyMuPDF 版本（2026-11-17）**：MinerU 漏掉的表格由 PyMuPDF
`find_tables` + `to_markdown()` 抢救。宿主机 GPU worker 装的 1.24.14 会把连字符写成
`&amp;#45;`、丢掉单元格内换行、把部分单元格拆成单个字母；7 月生成线上手册用的是
1.28.0。用当初的 MinerU 输出重建：1.24.14 下 TRICITY155 有 335 行不同（补回文字也
多 55 行），1.28.0 下两本手册都与 7 月原版逐字节相同。`[gpu]` 依赖改为
`pymupdf==1.28.0`；`gpu_worker/install.sh --check` 新增版本核对（与 pyproject 不一致即
FAIL），部署时须重跑 `install.sh`（不带 `--check`）升级环境；同时关掉 1.28 打到标准
输出的版面分析推荐提示。API / 评测镜像不装 `[gpu]`，评测不受影响。测试：
`test_unit_pipeline_authority.py`（无 PyMuPDF 时跳过，在宿主机环境验证：1.28.0 通过、
1.24.14 失败）。现有两本手册不需要改动。

#### PROD-07 — Jetson 上传器接入 — **DONE（2026-09-17，PR #246；真机补录待协作者）**

**目标**：行程结束自动上传到 V3，且每笔数据绑定唯一车档（D8）。
**方法**：按 PROD-01 选定的机制改 `jetson_uploader`；过渡期同时推 V2（原参数）与 V3；失败重试。
**验收**：真机一次行程结束后 `obd_logs` 出现新行且归属正确车档；断网重连后补传成功；V2 侧照常收到同一行程。

**开工前三轮审核（§2.5，`.lavish/prod07_plan_review.html`，2026-09-17）**：
- D1 第一个真实车队 = "PolyU STF 实验车队"；项目负责人注册 manager，Perry 一枚技师邀请码。
- D2 完成边界 = 脚本 + 补传 + 装机手册 + 建档发 token + **服务器等价验证**全过；真机一趟作为**验收补录**，不阻塞 PROD-08（截止 2026-10-01，见 §4）。
- 第二轮 36 条失效模式全按推荐（处理 27 / 推迟 2 / 接受 7）；两处修正第一轮：401（token 吊销）留在待传目录而非拒收目录；V3 后端加拒收结构化日志（不改接口）。
- 第三轮 15 条测试 T-1 ~ T-15 全部实施，"处理"条目无一遗漏。
- **D3（开工后发现，2026-09-17）**：旧系统卷里真实设备的 68 份日志中 23 份是 "OBD Maximum Data Log"（Perry 的记录脚本自己的 CSV），只有 2 份原生 TSV（测试上传）；V3 会拒收真机格式。决定 **A：V3 针对性加 `maxlog` 解析器**（嗅探 banner、`# vehicle_id:` / Mode 09 VIN、`# Start Time:` / `# Log End Time:` 时间窗，原始字节照存），`obd_logs.format` CHECK 加 `maxlog`（迁移 `b2c3d4e5f6a7`）。这是 §4"通用日志格式转换层"回头条件的第一次触发。

**实现**：
- `obd_agent/jetson_uploader.py`：V2 那腿逐字节不变（11 个旧测试原样通过）；V3 那腿只在设备上有 env 文件（`STF_V3_BASE_URL` / `STF_V3_DEVICE_TOKEN` / `STF_V3_VEHICLE_ID`，token 永不作命令行参数）时启用；先推 V2 再推 V3；V3 连接错误 / 5xx 重试 5 / 15 / 45 s 后进待传目录（临时名 + 原子改名，原始文件不动，上限 200 文件 / 500 MB）；`--drain` 逐文件补传、遇网络错误即停、退避 10 → 60 min；413 / 422 进拒收目录 + `.error.txt`；401 留在待传并停止；回应车档编号与配置不符即报错；文件锁；滚动运行日志；`--self-check`；退出码 0 / 1 / 2；写超时按文件大小放宽（≤ 10 min）。零新依赖，Python 3.8 语法（CI 双版本跑）。
- `stf_v3/ingest/service.py`：每次拒收（413 / 422）写 `ingest.rejected` 结构化事件（原因、设备、文件名、大小、首行）。
- `stf_v3/scripts/onboard_first_workshop.py`：建车队 / 邀请码 / 车档 / token；VIN 两次隐藏输入、库内读回核对、不打印；token 按车写成 600 权限的 env 文件。
- `docs/v3_device_install.md`：装机手册（13 节，CI 契约测试锁定必需小节）；`infra/README_OBD_AGENT_SETUP.md` 加 V3 一节。
- 冒烟追加 3 步（39 → 42）；CI 新增 `uploader` job（py3.8 + 3.11）。

**服务器等价验证（2026-09-17）**：见 PR #246 验证表：真实 Hiace 日志双推（V2 新会话 + V3 201 绑定 Hiace 车档、二传 200 已存在、无 VIN 日志 201）；V3 指向不通端口 → 待传目录 1、V2 照常；恢复后 `--drain` → 0；再 drain 不重复；补传期间 V2 调用 0 次；正式库建档：1 车队 / manager + 技师邀请码 / 2 车档 / 2 token。**真机补录**：待协作者装机后在此补一行。
**真机接入交接与上传器修复（2026-09-27）**：核对正式库：「PolyU STF 实验车队」实际只有 Hiace 车档 + 1 个 token（Corolla 未建，上行「2 车档 / 2 token」为误记），邀请码均未使用，V3 从未收到设备上传；学生最近在跑 Corolla、Honda Jazz。交接写成 issue #257（用户决定：学生凭 manager 邀请码自助建车档、发 token，VIN 不经过我们）。盲审代理按 issue 纸上演练发现脚本三处问题，修于 #258：① V3 配置文件读不了 / 非 UTF-8 / 待传目录建不了 / V3 这条路在设备上崩溃，原来会在 V2 之前抛异常连带 V2 失败——现一律记为 V3 `config_error`（退出码 2），V2 照常；② `--password` 帮助文字声称可走 stdin 实则不支持——新增 `--password-file` 与 `STF_V2_PASSWORD`，`--password` 用法不变；③ 422 拒收原因里的两个 VIN 原样进日志 / error.txt——脚本写出的一切 V3 原因把 VIN 打码为 `<VIN>`。

### 3.4 M3 — Agent 核心

#### PROD-08 — Pydantic AI 运行时与工具组 — **DONE（2026-09-17，PR #247）**

**目标**：V2 的诊断能力在 Pydantic AI 上复现。
**方法**：复制 V2 `harness_tools/` 进 `stf_v3`（不抽共享包）；OBD 原始读取 / 信号 / DTC / manual_fs 工具注册；Manual 子代理 = agent-as-tool；Context/Memory 策略（会话记忆、压缩触发、车辆信息注入：品牌型号 → 手册匹配，VIN → 历史）；TestModel 离线测试。
**验收**：每个工具有单测且输出为文本摘要；TestModel 下完整一轮诊断可跑通；子代理委托可在事件流中观察到；提示词中的车辆信息来自车档而非日志。

**开工前三轮审核（§2.5，`.lavish/prod08_plan_review.html`，2026-09-17）**：
- D1 服务器"真跑一次"用现有 Ollama qwen3.5 27B（接受 thinking 关不掉的慢与杂质，只求链路通；模型适配与 vLLM 切换仍是 PROD-09 / #237）。
- D2 报告默认语言 **繁体中文（zh-TW）**，请求可指定 en / zh-CN；PROD-10 评测固定 en 与 V2 同尺。
- 第一轮纠正一个事实：旧系统"读得懂" OBD Maximum 是因为上传时先转成 TSV；V3 存原始字节，**PROD-08 的读取器直读三种原始格式**（信号名按 V2 转换规则去单位后缀、跳过状态列，与 V2 golden 一致）。
- 第二轮 57 条失效模式（盲审 36 + 代码细读 21）全按推荐（处理 47 / 推迟 2 / 接受 8）；与盲审不同的一条：FM-26（读原始值窗口本质是原始数据）按 V2 已锁定决定（HARNESS-19）接受。第三轮 17 条测试 T-1 ~ T-17（CI 14 / 服务器 3），"处理"条目无一遗漏。
- 蓝图条件"V2 主循环仍在用 OBD 委托"成立 → **两个子代理都搬**（手册 + OBD），各以工具形式挂到主 Agent。

**实现**（Pydantic AI 2.44.0，`pydantic-ai-slim[openai]`；零 numpy / pandas）：
- `stf_v3/ingest/loader.py`：三种原始格式（Jetson TSV / Yamaha CSV / OBD Maximum CSV）读成同一内部形状；maxlog 元数据 DTC 行可读，Mode 43 / 47 / 4A 原始帧解码（`430100AF` → P00AF；空帧不列）；读文件前先核对日志行归属车档（FM-4）。
- `stf_v3/diagnosis/tools/`：6 个 OBD 工具 + 4 个手册工具（函数体照抄 V2，参数描述逐字进 docstring）+ 2 个委托工具；统一执行路径（同参重复调用记忆化、结果截断、轨迹、只记大小的日志）；手册编号 = 数据库编号（索引轨按此命中）；手册图片默认不进模型（开关 `STF_V3_MANUAL_IMAGES_ENABLED`）；列手册标出"是否与本车车档匹配"。
- `stf_v3/diagnosis/agent/`：依赖包（车辆信息来自车档；非本机模型时 VIN 用 `V-xxxxxxxx` 假名）、10 种事件（蓝图 §3.7 同名）+ 事件槽、上下文（中日韩字符按 1 token 估算；压缩为历史处理器——只改发给模型的内容、折叠后仍是合法历史）、记忆（消息列表 ⇄ JSON，二进制剥离）、手册子代理四道护栏（锁定手册 / 拦截外车手册 / 4 次读取后强制收尾 / 别名归一）、统一驱动器（`agent.iter` 逐节点出事件；墙钟 / 请求数 / 工具数 / 总 token 四道闸门 → 部分报告而非异常；取消回调）、主 Agent + 单次可迭代事件流、报告对象（正文 + 从工具轨迹确定性抽出的引用，正文里没读过的引用标 `NO_SOURCE`）、唯一模型来源（非本机地址须 `STF_V3_LLM_ALLOW_CLOUD`）、`bootstrap.py`（唯一的数据库访问：行 → 依赖包）。
- `stf_v3/scripts/diagnose_once.py`：服务器真跑脚本（端点预检 + 预热、总超时、事件逐条打印、报告 / 事件 / 消息落独立目录且文件名不含 VIN）。
- 设置：`STF_V3_LLM_BASE_URL / MODEL / API_KEY / ALLOW_CLOUD`、云端一组（默认关）、预算（`agent_*` / `subagent_*` / 截断 / 压缩阈值）、`default_locale`；compose 透传；import-linter"接口层不许导入流水线"契约把 diagnosis 纳入来源。**无新迁移、无新接口**（诊断接口在 PROD-11）。
**测试**：`test_unit_loader` 7、`test_unit_tools_obd` 20、`test_unit_tools_manual` 12、`test_unit_agent_contract` 5、`test_unit_context_memory` 5、`test_unit_manual_guards` 6、`test_unit_agent_offline` 20（TestModel 三格式整轮、剧本 FunctionModel 嵌套委托 / 共享用量 / 文字+工具调用继续 / 引用 NO_SOURCE / 思考不进正文、四道闸门、模型断连、小助手超预算、取消、空回复、车档身份与假名、日志无内容无 VIN、记忆化）、`test_db_diagnosis` 1（行 → 依赖包 → 整轮）。**服务器等价验证（2026-09-17，PR #247 验证表）**：镜像内 148 passed + lint-imports 3 kept；deploy_check 8/8、隔离 PASS；真跑两次（现有 Ollama qwen3.5，zh-TW）：健康 Hiace 行程 346 s / 8 请求 / 20 工具调用 / 104k token / 52 事件 / 报告 2034 字，P00AF 行程 309 s / 6 请求 / 12 工具调用 / 86k token / 34 事件 / 报告 2962 字（P00AF 解码为主故障）；运维演练四项（端口不通 / 模型名错 / 云端未允许 / 输出目录在卷内）均预检拒绝。发现并修正：空 Mode 43/47 帧不再列为故障码。两次真跑 qwen3.5 未选择委托（委托证据 = 离线剧本 T-9）。

**issue #288 补充（2026-11-16）**：线上 22 个手册引用有 5 个打不开。① 2 个标为「已核实」的引用其实没读到：AI 猜了一个不存在的章节编号，工具回「同名章节有 6 个，请选一个」（普通回复，不算出错），引用抽取却按「调用没出错」记为 `trace`。现在 `read_manual_section` 只有真读到章节时才在轨迹上记 `cite_ref`（唯一的 node id，无索引手册为 slug），报告只引用这些，章节接口按 node id 一定能打开；AI 自己的写法仍算同一次阅读，不会重复成 `NO_SOURCE`。② 3 个未核实引用的中文章节名被截断（`fuel-fault-`）：正文引用的匹配改为保留中文，反引号里整段保留，裸写时去掉句末标点、遇到「、下一个引用」即停。工具返回给模型的内容不变，诊断行为不变；改动在评测受管路径，门槛成绩单随 PR 提交。新测试 `test_unit_report_manual_refs`（同名章节的猜测编号不入 `trace`、按编号与按标题读取都以 node id 引用且章节接口能打开、无索引手册按 slug 引用一次、中文引用六例）。

#### PROD-09 — 模型适配层与云端接口 — **DONE（2026-09-19，PR #248）**

**目标**：唯一本地 vLLM + Qwen3.6-27B 为默认，云端只作对比。
**方法**：ModelProfile 收敛 qwen 工具调用怪癖与 thinking 抑制；OpenRouter 接口用配置开关；~~嵌入模型走同一 vLLM~~（D4 划掉：V3 无嵌入用途，见 §4）；模型地址只在配置里。
**验收**：同一 golden 用例本地与云端各跑通一次；切换只改配置不改代码；qwen 无 thinking 泄漏到报告。

**issue #279 补充（2026-11-15）**：线上报告第一行常是英文过场话（“Now I have all the information needed. Let me compile the diagnosis.” + `---`），之后才是报告标题。报告落文前在剥离思考块之后去掉第一个标题前的简短纯文字（≤ 300 字符；含列表、表格、引用、粗体、代码或没有标题时原样保留），部分报告的提示头在去掉之后才加；评测 lane 直接跑子代理、不经这一步，门槛成绩单照常补交。

**开工前三轮审核（§2.5，`.lavish/prod09_plan_review.html`，2026-09-18）**：
- D1 vLLM 用**独立部署文件**（基础设施层，compose 项目 `stf_llm`），V3 只通过配置指向；V1/V2 应用改造仍归 #237。
- D2 两卡各占 **80%**（bake-off 90%），给手册转换留约 9 GB；验收实测"vLLM 常驻 + 转最大一本手册 + 同时跑诊断"。
- D3 云端对照验收时 **deepseek-v3.2 与 claude-sonnet-4.6 都跑**，默认配置 deepseek。
- D4 "嵌入模型走同一 vLLM"**划掉**（V3 没有嵌入用途），写回头条件。D5 本 ticket **不开手册图片**（Qwen3.6-27B 有视觉架构但未验证），写回头条件。
- 用户补充：先关思考求速度，另立待办验证开/关思考对时间与分数的影响（FM-45，§4）。
- 第一轮纠正的事实：服务器两张卡当时都是空的（Ollama 里已无驻留模型，"先卸载"不需要）；vLLM 启动配方只在 /tmp。第二轮 45 条失效模式（盲审 28 + 代码细读 17）全按推荐（处理 33 / 推迟 3 / 接受 9）；改盲审推荐 4 条（FM-2 / 3 / 17 / 19 改为接受）。第三轮 16 条测试 T-1 ~ T-16（CI 9 / 服务器 7），"处理"条目无一遗漏。

**实现**：
- `infra/docker-compose.vllm.yml` + `infra/vllm_ctl.sh`（start / wait / status / stop / logs / install-unit，项目名写死 `stf_llm`）+ `infra/stf-llm.service`（用户级 systemd，重启后自起）：bake-off 配方照抄，只改显存 0.80；`HF_HUB_OFFLINE=1`；健康检查起始宽限 900 s（冷启动实测 599 s）；重启 `on-failure:10`。
- `diagnosis/agent/model.py`：三档适配（`qwen-vllm` / `qwen-ollama` / `generic`）按地址 + 模型名自动选或 `STF_V3_LLM_PROFILE` 显式指定；vLLM 档每请求带 `chat_template_kwargs.enable_thinking=false`（不用 Pydantic AI 的通用思考档位——它会翻成 OpenAI 的 `reasoning_effort`）；思考不回灌、工具不加严格模式沿用；`ModelSource`（本地/云端、主机、档）随模型对象走，写进 `session_start`、`done` 与报告；云端密钥回退到 `OPENROUTER_API_KEY`；预算与请求参数**按档给默认值**，显式设置覆盖。
- `report.py` / `main_agent.py`：报告落文前剥离**带标签**的思考块并计数（`filter_hits / filter_removed_chars`）、统计思考字数、工具调用 XML 残留 → 部分报告 + limitation。
- `scripts/diagnose_once.py`：`--cloud`、`--model-wait-s`（本机默认等 600 s，云端 0 且不预热）、落文件名 `_local` / `_cloud`、末行打印档与来源。
- `scripts/deploy_check.sh` 第 9 项：主模型地址必须本机、`/models` 含配置名、30 s 内真生成一句、vLLM 容器不在 V1/V3 的 pod；只能 `LLM_CHECK=skip` 显式跳过并打印理由；失败时打印 nvidia-smi 占用。
- 默认配置改指 vLLM（`settings.py`、`docker-compose.v3.yml`）；CI 路径加入 vLLM 部署文件与运维手册；`.env.example` 加 V3 段。**无新迁移、无新接口。**
**测试**：`test_unit_model_profile` 17（T-1 选档表 + 别名 / 大小写 / 未知名告警、T-2 三档实际请求体、T-3 残留过滤 + done 计数、T-4 工具调用残留、T-5 密钥回退 / 云端守卫 / 假名、T-6 预算随档）、`test_scripts_diagnose_once` 6（T-7）、`test_infra_vllm_compose` 2（T-8）、`test_docs_prod09` 2（T-16）；既有 `test_unit_agent_contract` 默认模型名随之更新。**服务器验证（2026-09-19，PR #248 验证表）**：镜像内 178 passed + lint-imports 3 kept；deploy_check **9/9**（第 9 项 generated="ready"，vLLM 在 pod_stf_llm）、`LLM_CHECK=skip` 打印 SKIP 行、隔离 PASS（vLLM 常驻）。T-10 从零冷启动 **599 s**（宽限改 900 s）。T-13 同一 Hiace 日志（P00AF）三路：本地 Qwen3.6/vLLM **97 s / 22 请求 / 34 工具 / 31.8 万 token**（主动委托了两个子代理）、云端 deepseek-v3.2 66 s / 19 / 18 / 15.3 万、云端 kimi-k2.5 45 s / 5 / 10 / 4.3 万（Anthropic / OpenAI / Google 模型从服务器 403 地区限制，运行时收成 error + 部分报告）；同一 golden 手册问题（cross-001）本地 18 s / deepseek 33 s / kimi 160 s 各跑通。T-14 vLLM 轮 reasoning 事件 0、thinking_chars 0、报告无标签；云端落文件原始 VIN 0 次、假名存在、密钥 0 次。T-11 vLLM 常驻 + MinerU 转 1736 页手册（2630 s 成功）+ 同时诊断 98 s 完成，GPU 1 峰值 44.2 / 46 GB（余量 1.9 GB，运维手册记“更大手册先停 vLLM”）。T-12 停 vLLM → 测试容器只改三个环境变量指向 Ollama qwen3.5 → 一轮完整（57 s / 2 请求 / 3 工具，档自动为 qwen-ollama、墙钟回到 1200 s、thinking_chars 1286 但报告无标签）→ `ollama stop` 卸载（ollama ps 空）→ vLLM 重启 528 s 就绪 → 再跑一轮完整（34 s / 8 请求 / 11 工具，qwen-vllm 档，thinking 0）；全程零代码改动（git status 无修改文件）。 T-9 反向：vLLM 停机时第 9 项 FAIL 并点名“configured model not served (served: <endpoint down>)”，附两卡占用摘要；真跑脚本对停机端点 30 s 等待上限内退出码 4（34 s），不挂起。 发现并修正：Qwen3.6 关思考后偶尔以规划文字收尾 → 子代理一次性补问（b556a3a）；首轮 31.8 万 token → vLLM 档 token 门 100 万。

#### PROD-10 — Golden 评测移植与门槛 — **DONE（2026-09-24，PR #249）**

**目标**：V3 的每次改动都能用与 V2 同一把尺子衡量；换模型时 V2/V3 各跑一遍（D7）。
**方法**：eval runner 复制进 `stf_v3/evals/`，适配 Pydantic AI 调用签名；golden 数据文件复制；一条命令跑 manual lane 30 + OBD 15。
**验收**：V3 首次基线 ≥ 0.831（manual）/ ≥ 0.938（OBD）；低于基线的 PR 不得合并；评测报告落 `docs/evals/`。

**开工前三轮审核（§2.5，`.lavish/prod10_plan_review.html`，2026-09-19 ~ 09-23）**：
- D1 "不掉分" = **均值 ≥ 基线 − 0.03，且基线 ≥ 0.6 的题不跌破 0.4**；未过可重跑一次，最新两份里有一份过即可（FM-3 细化）。
- D2 **只对"动了 Agent 脑子"的 PR 强制**（受门槛路径写在 `stf_v3/evals/thresholds.yaml`：诊断运行时与工具、手册索引读取、日志读取、评测器与数据、settings、依赖锁、vLLM 部署文件）；证据 = 本 PR 新增的成绩单；CI 自动拦；`eval-exempt` 标签由用户加才可免。
- D3 本 ticket **顺手跑一遍 45 题"开思考"对照**，小助手层面结案；主 Agent 部分留待办。
- D4 首次基线不达标：先分清评测对接差异还是运行时差异并修，**最多两天**，仍不达标带数字与原因回来定。
- 验收细化（FM-11）：两遍均值 ≥ 线，且每遍不低于线 − 0.03。
- 第二轮 59 条失效模式（盲审 39 + 代码细读 20）全按推荐（处理 49 / 推迟 2 / 接受 8）；我改盲审推荐 6 条，其中 FM-14 改机制——评测在**一次性评测容器**里跑（同一镜像、手册卷只读、宿主目录做输出），不在 API 容器里 exec。第三轮 23 条测试 T-1 ~ T-23（纯 CI 12 / 涉及服务器 11），"处理"条目无一遗漏。
- 第一轮纠正的事实：V3 手册库的手册编号与 V2 **逐字相同**（PROD-06 连编号一起搬），PROD-08 FM-56 的"编号映射"不需要做映射，只加保险；OBD 路试日志是 74 KB 的 `yamaha_dual_road_test_20260508.csv`。

**实现**：
- `stf_v3/src/stf_v3/evals/`：`schemas / metrics / metrics_obd / judge_prompts / judge` **从 V2 逐字复制**（只改 import 路径与判卷密钥来源：V3 的 OpenRouter 密钥），连同 V2 的 205 条单元测试一起复制过来照样通过；`lanes`（V2 的"结果 → 打分文本"拼法逐字复制 + V3 执行层：每题新建独立运行依赖，车辆固定 Yamaha TRICITY155 + 测试假 VIN，OBD 读日志副本，走生产子代理与生产配置）；`orchestrator`（V2 流水线 + 单题硬上限 2 × 子代理墙钟 + 60 s、判卷失败延迟重判、逐题回调）；`scorecard`（与 V2 同格式 + 模式 / 完整性 / 有效性 / 白名单配置快照 / 密钥脱敏 / 精简版 / 原子写与逐题增量写）；`gate`（门槛、验收、基线、预算校准的纯函数，只依赖 PyYAML）；`summary`（Markdown 摘要：按 lane、题型、维度、耗时与预算截断、依赖图六题单列、逐题与 V2 参考的差值）；`runner` + `cli`（`python -m stf_v3.evals run / regrade / summary / calibrate / accept`）。
- 评测数据 `stf_v3/evals/`：两份锁定题目集（V2 `locked/mws150a_indexed.jsonl` 30 题、`locked/yamaha_road_test.jsonl` 15 题）+ 路试日志副本，均为已提交字节的原样副本；`MANIFEST.json` 记 sha256、V2 来源与复制日期，每次开跑先校验，`.gitattributes` 标 `-text` 防换行转换。
- `stf_v3/scripts/run_golden_eval.sh`：服务器一条命令——检查工作树干净且镜像提交号 = HEAD、一次只跑一轮（锁）、两卡显存与 Ollama 未驻留、vLLM 空闲并记抢占计数、V3 与 V2 手册副本哈希一致；然后起一次性容器（环境变量取自运行中的 API 容器、只传名字不传值，不传登录密钥、不碰 `STF_V3_LLM_ALLOW_CLOUD`），`tail -f run.log` 看进度，断开 SSH 或重新部署 V3 不影响它。
- `stf_v3/scripts/check_eval_gate.py` + CI job `eval-gate`（检出 PR head、完整历史）：没动受管路径 → 跳过；首次建立 / 基线重置 / 常规三种判定；成绩单必须"新鲜"（评测提交在分支历史里且之后没再动受管路径）；同一 PR 既动代码又动基线 → 红。
- 生产代码只加两处：子代理结果带 `nudged`（补问是否触发，供统计）；`STF_V3_LLM_THINKING`（默认关，只有开思考对照轮打开）。`tiktoken==0.14.0` 显式钉版并在镜像里预下载 `cl100k_base`（打分器按 token 计啰嗦度，不能静默退回"字数 ÷ 4"）。import-linter 新增"生产代码不许 import 评测包"。**无新迁移、无新接口。**

**测试**：`test_evals_v2_*`（V2 的打分 / 判卷 / 数据结构 / 流水线 / OBD 拼法测试 221 条原样复制）、`test_evals_equivalence`（T-1：从 V2 存档成绩单取 5 道手册题 + 3 道 OBD 题，V3 拼法逐字节复现存档输出，确定性维度与 V2 今日打分器逐位相同）、`test_evals_data`（T-2 / T-12）、`test_evals_gate_rules`（T-3 / T-9）、`test_evals_gate_script`（T-4，临时 git 仓库 10 种情形）、`test_evals_pipeline`（T-5 / T-6 / T-7 / T-10，真子代理 + 脚本化假模型整轮跑）、`test_evals_cli`（T-8 / T-11）、`test_docs_prod10`（T-13）。

**发现并修正（PROD-09 遗留）**：`infra/docker-compose.v3.yml` 的 `${STF_V3_OPENROUTER_API_KEY:-${OPENROUTER_API_KEY:-}}` 嵌套默认值被 podman-compose 1.5 读成"密钥 + `}`"，自 09-19 部署起 V3 容器里的 OpenRouter 密钥一直无效（401；宿主机 GPU worker 直接读 `infra/.env`，章节摘要不受影响）。判卷自检（T-17）发现；改为单层默认，新增测试禁止嵌套默认值。

**判卷漂移（T-17 发现）**：OpenRouter 上的 glm-5.1（现由 AtlasCloud 提供）会先做隐藏推理再作答；V2 照抄的判卷输出上限 2048 token 在长中文题上被推理耗尽，回复为空（finish=length，image-005 实需 3448）。V3 在命令行把上限提到 8192（`judge.py` 保持逐字复制），并把判卷模型 / 温度 / 上限记进每份成绩单；上限只决定判卷能否答完，原本 2048 内答完的分数不变。

**预算校准（T-18，两次）**：第一次（修复前，45 题、预算 ×2、六路并发）单题耗时 95 分位 98 秒、请求数 95 分位 13（最多 18，原上限 12 不够）。修掉下面三处运行时差异后小助手读到完整目录与章节，耗时与 token 翻倍，第二次校准（0 题截断、vLLM 0 次抢占）：耗时 95 分位 198 秒（最长 299）、请求数 95 分位 13（最多 17）、单题 token 95 分位 25.5 万。按 95 分位 × 1.5：vLLM 档子代理墙钟 180 → **300 秒**、请求上限 12 → **20 次**。一次完整诊断（主 Agent + 两个小助手）按此仍在主 Agent 的 100 万 token 门内。

**D4 归因与修正（V3 运行时与 V2 的三处差异）**：第一次校准手册 lane 只有 0.764——30 题中 20 题答案没有引用，但读的章节是对的。逐次记录模型请求后找到三处 V3 独有的问题：
1. **强制收尾那一轮答案丢失**：搜索工具全部收走后 Qwen3.6 仍想调工具，调用被写成文字（有时整份答案写成工具调用格式），vLLM 不解析、答案丢失。现在那一轮只给一个 `final_answer` 工具（摘要 + 引用对象），交卷后不再给任何工具；平时不给它——试过让它一直可用，模型读一两段就交卷，手册掉到 0.609。
2. **字符串引用被丢弃**：模型常把引用写成 `"<章节>: <原文>"`，照抄 V2 的解析器只收对象。现在接受，但只接受能对上读过章节的（`"Section '<标题>': …"` 这类对不上的自由文字丢弃，否则算错引用）。
3. **小助手的工具返回被截断**：V3 把主 Agent"每个工具返回 2000 token"的上限套到了小助手身上，MWS-150-A 的目录（约 4200 字）被截掉中间，模型看不到"火星塞的檢查"等章节而乱猜 / 答"找不到"；V2 的小助手从不截断。现在 2000 只用于主 Agent 直接调用，小助手只保留 16 000 token 的防失控上限（`STF_V3_SUBAGENT_TOOL_RESULT_MAX_TOKENS`）。
这同时了结 PROD-09 §5 暂缓的"结构化输出"（回头条件"PROD-10 基线后若引用抽取失误明显"已触发）：结构化只用在强制收尾那一轮。

**开工后决策（§9，2026-09-24）**：D5 **OBD 验收线以 V3 实测为准**——两遍 0.897 / 0.872，均值 0.885，验收线取 0.884；开发计划原写的 0.938 是 7 月旧模型 qwen3.5 在 V2 上的数字，OBD 提示词与工具与 V2 一致，差距集中在"日志无证据时新模型正确拒答却附引用"与两道综合题的结论；拒答方式的提示词适配另开小 PR（见 §4）。D6 **容差按 lane 分**：手册 0.03，OBD 0.06（15 题，同一代码三遍 0.897 / 0.872 / 0.844）。受管路径细化为影响分数的模块（`gate.py` / `summary.py` / `scorecard.py` 只判定或报告，不在其内）。

**服务器验证（2026-09-23 ~ 24，PR #249 验证表）**：按用户定的"评测时才开 vLLM、跑完就停"，vLLM 冷启动 570 秒，评测完已停机、显存回到空闲。
- **首次基线（T-19）**：手册 0.862 / 0.894（均值 **0.878**，线 0.831，通过）、OBD 0.897 / 0.872（均值 **0.885**，线 0.884，通过）；45/45 有效、0 评测超时、0 判卷失败；每轮约 15.5 分钟；手册按题型：查数值 0.827、查步骤 0.973、跨章节 0.881、依赖图 0.921、对抗 0.788。两份完整成绩单与摘要在 `docs/evals/`，门槛写入 `stf_v3/evals/thresholds.yaml`。
- **开思考对照（T-20，预算 ×2）**：手册 0.853、OBD 0.902，一轮 1525 秒（关思考约 930 秒）；分数无明显提升，**两个小助手维持关思考**。
- **云端对照（T-21，deepseek-v3.2，请求上限对齐 20）**：手册 **0.885**（与本地持平）；OBD 0.689 且 4 题因 deepseek 反复写错 `get_signal_stats` 的 `include` 参数而出错，本轮无效、只作参照（§4）；落文件只有假 VIN 的假名、无密钥。
- **门槛演示（T-22）**：临时分支故意改坏手册提示词、单独构建演示镜像跑一轮 → CI 门槛脚本判红（手册 0.837 < 0.878 − 0.03，procedural-004 从 0.994 跌到 0.215）；OBD 代码没改也判红（0.844），据此定 D6。演示分支、演示镜像已删，主分支零残留。
- **判卷自检（T-17）**：V3 复制的判卷器重判 V2 存档的 30 题 bake-off 成绩单，程序计算的 8 个维度差值 0，判卷均分 0.831 → 0.823，总分 0.884 → 0.885，0 判卷失败。
- **一条命令的前置检查（T-14）**：工作树有改动 / 镜像提交号不符 / 已有评测在跑 / vLLM 停着 / 模型名写错 → 各自拒跑（退出码 4，模型名写错 17 秒内）；V3 与 V2 两库的手册正文与索引 6 个文件逐字节一致。
- **不写坏东西（T-15）**：一整轮前后 V3 业务表行数完全一致（只有队列表随 worker 定时任务变化）；评测容器里手册卷只读、写入被拒；容器里没有登录密钥与"允许走云端"开关。
- **运维演练（T-16）**：第二遍跑到第 15 题时按手册重新部署 V3（api / worker 停了再起），评测容器不受影响、45 题跑完；重新部署后部署核验 9/9。
- **分词器（T-11）**：断网容器里 `cl100k_base` 照常加载（已烘进镜像）。
- **隔离与部署核验**：每次分支部署后部署核验 9/9、V1/V2 隔离比对 PASS。
- **费用**：本轮 9 次评测（含两次校准、开思考、云端、演示、判卷自检）判卷 + 云端合计约 3.1 美元。

### 3.5 M4 — S1 诊断闭环

#### PROD-11 — 诊断 job、SSE 与回写、回放 — **已完成（2026-09-27，PR #252；学生 Swagger 走查 T-25 待外部）**

**目标**：一键报告在后端端到端跑通，独立于连接运行，可断线回放；没看过代码的人能按 OpenAPI 用 Swagger 跑完一次诊断。
**方法**：`diagnosis` 模块：`POST /vehicles/{id}/diagnose` 在同一事务里创建会话 + 投 job → worker 运行 Agent → 事件写 audit_events、消息写 messages → 完成写 reports、会话 status=done；`GET /conversations/{id}/events` 支持 SSE 订阅与按 seq 回放；错误以 `error` 事件收尾；OpenAPI 契约 v2（Stage 1 全部端点）。
**前提（2026-09-24 用户决定）**：vLLM 按需拉起、不常驻（§4"vLLM 常驻与共享服务器"）——开工第一轮须先定诊断请求在 vLLM 停机时如何获得模型（排队 + 按需拉起，或同模型 API 后备），以及冷启动约 10 分钟期间用户看到什么。
**开工前三轮审核（2026-09-24 ~ 25，`.lavish/prod11_plan_review.html`）**：D1 = A（vLLM 停机时自动按需拉起：两张卡都空才起、被占就等不抢，空闲 30 分钟自动停，只停自己拉起的）；D2 = A（过程里推送第 11 种事件 `waiting` 说明在等什么，每分钟一条，自点击起最多 60 分钟，超时"模型暂不可用"）；D3 = A（真库另建与真车队隔离的测试车队，由负责前端的学生照 Swagger 走一遍，测试车队留给前端对接）；D4 = A（同一辆车同时只有一个未结束的诊断，重复点击返回原会话）。第二轮 54 条失效模式（盲审 45 + 代码细读 9）全按推荐：处理 47、推迟 2（FM-42 / FM-43，见 §4）、接受 5；第三轮 27 条测试（CI 21 条脚本化假模型、服务器 6 条）。
**服务器核验发现（2026-09-26，均已在本分支修复并回归测试）**：① 队列 worker 只导入自己任务的模块，收尾事务找不到用户 / 车间表（NoReferencedTableError），会话卡在"进行中" 6 小时——worker 启动时导入全部表，另加全新进程回归测试；② vLLM 的 conmon 落在 GPU worker 服务的 cgroup 里，部署后重启 worker 会连带杀掉 vLLM——拉起改走 `systemd-run --user --scope`；③ 有人约每小时从 talon 账号 `podman stop stf-vllm`（来源不明，用户也不知道），控制器每次又拉起——自己拉起的 vLLM 被外部停掉时标失败 + 冷却 15 分钟，等待中的诊断以新错误码 `model_stopped` 结束；④ 控制器按单个进程判断占用，别人 9 个 0.6–0.9 GB 的小进程被当成"空闲"，15:24 把 vLLM 压在别人的任务上——改为每张卡合计；⑤ 一键诊断真实路试日志三次里两次撞 100 万总 token 上限，"部分报告"只剩一句没说完的话（同款 Qwen 经 OpenRouter 复现，用户批准 C 方案）——用户选 A：闸门后加一轮不带工具的收尾报告、vLLM 档总 token 上限调到 200 万、局限一栏写成报告语言的句子（放宽上限的一次实测：11 分钟自行完成，87 万 token，报告 4317 字、19 处引用）；⑥ PROD-10 评测留下的锁文件（评测脚本按设计不删）让控制器以为评测一直在跑，vLLM 空闲 37 分钟仍不停——改为锁里写的评测容器仍在运行才算锁住（与评测脚本同一规则）。
**验收**：设计文档数据模型"图 3 走查"每一步落表正确；SSE 事件名与 audit_events.event_type 完全一致；中途断开后按 seq 回放得到完整过程；API 进程重启后进行中的诊断由 worker 继续或标记 error，不出现永远 running 的会话；**一名未读代码的评审者仅凭 Swagger + OpenAPI 注释完成注册 → 建车 → 上传 → 诊断 → 读报告**。

### 3.6 M5 — 前端 Stage 1（已上线；验收进行中）

issue #270 前端在 `obd-ui-v3/` 实现，浏览器经 Next.js 同源 BFF 访问
V3，不调用 `vehicle_data_twin`。PR #277 已合入代码与离线验证；
PR #278 提供 PolyU 部署和网关入口切换配置，维护者已于 2026-11-09 执行。
第一轮公网桌面验收见 issue #279；第二轮中维护者可自测的部分已于 2026-11-11～12 完成（见 #279 评论），需真手机和车载 Jetson 的项目转 issue #285；以下 ticket 的第二轮及实机验收完成前均不标为 DONE。

**issue #285 补充（2026-11-15）**：`vllm_ctl.sh stop`（手动或按需控制器）在 `down` 删除容器前，先把退出码、是否 OOM、重启次数、当时显卡占用和末 3000 行日志存到 `~/stf_v3_logs/vllm/`（仅本人可读，留最新 20 份），以便事后查明“启动中途退出”的原因（运维手册 §4.7）；保存失败不影响停机。

#### PROD-12 — 前端骨架、登录与车辆页
**目标**：用户在浏览器里完成注册、登录、建车档。**验收**：线上浏览器 E2E：注册 → 登录 → 建车 → 车辆页；移动与桌面布局均可用。
**已实现（前端 PR #277）**：Next.js 15 响应式页面与同源 BFF，邀请码
注册、登录/登出、workshop 列表、车辆搜索/分页与建档、车档及日志/诊断
历史页。会话保存在 HttpOnly Cookie；BFF 每次向 V3 复核身份、写入
请求校验 Origin、对业务字段白名单输出且私有响应不缓存。登录表单
仅修剪用户名，密码原样发送；凭据错误、限流、Origin 不符和上游故障
分别处理。BFF API 访问记录写 stdout 与按 UTC 日轮转的文件，记录
请求 ID、用户/车辆 ID 与状态，不记录令牌、密码、VIN 或正文；上线
持久卷由 PR #278 配置；服务器 30 天保留验证仍待后续确认。
**第一轮验收（2026-11-09，issue #279）**：PolyU 与公网桌面浏览器上的邀请码
注册、登录、工作坊列表及建车通过。浏览器自动填充后登录按钮不可点已列入
本轮修复。**第二轮（2026-11-11～12）**：车辆搜索、翻页边界、登出、输错
密码提示通过；登录限流原由 Nginx 回默认 503、页面误报服务故障，已改为
429。**未验收**：公网手机完整链路（转 issue #285）及真实 pilot 用户。
状态为**已上线，部分验收**。

#### PROD-13 — 上传、流式一键报告与报告视图
**目标**：车辆页上传日志、点一键诊断，以简明/技术两种方式看诊断
**过程**，查看单一视图的最终报告。**验收**：线上 E2E 一次完整诊断
在手机上完成；刷新后过程视图从回放接口恢复；报告引用可点击到手册出处。
**已实现（前端 PR #277）**：网页经同源 BFF 手动上传最多 50 MB 的
日志，显示进度、等待、取消及失败重试；上传只入库，不自动诊断。
manager 可列出、发放与吊销每车设备凭证，明文仅在发放时显示一次。
车辆页按所选日志显式启动诊断，先回放持久化事件再接 SSE，以 `seq`
续传去重，过程可切换简明进度与技术细节，最终报告保持单一视图。
报告引用只有工具轨迹证实的 `trace` 可打开已入库手册的转换版
Markdown 章节及图片；`NO_SOURCE` 标为未核实且不可点击。手册章节/
图片只读后端接口已由 PR #276 合入。模拟 V3 浏览器测试覆盖本地链路。
**issue #279 后端来源修复**：TRICITY155 等有有效同目录索引但正文文件名
不是手册编号的旧手册，章节和图片来源接口可按索引校验后读取；线上报告引用
仍待维护者部署本修复后复测。
**第一轮验收（2026-11-09，issue #279）**：公网桌面浏览器小文件上传、一键
诊断、等待提示、刷新恢复、报告展示和 Corolla 手册引用通过；TRICITY155
引用返回 409，后端修复见独立 PR，待维护者部署后复测。本轮修复简明进度冗余、
模型前缀及手册小图拉伸。**未验收**：真实 Jetson 行程与补传、弱网上传、
公网手机完整链路及部分报告显示。状态为**已上线，部分验收**。
**第二轮部分验收（2026-11-11，issue #279）**：维护者在正式网址的桌面
Chrome 确认部分报告提示及时间上限原因可见，并指出左侧「即時進度」仍写
「已完成 / 診斷已完成」，终态下未配对的查询仍写「正在進行」。本分支将
部分报告的左侧状态和摘要与报告一致，诊断结束后把未返回结果的查询
标为「已中止」并保留完成、失败次数；运行中与技术细节不变。模拟浏览器
回归覆盖 19 次调用、18 次结果及运行中状态；正式网址改动待合并部署后复测。
手机、弱网与真实 Jetson 验收继续待办，TRICITY 引用待后端合并部署后复测。
**PR #281 评审后续（2026-11-16，待合并部署）**：依据评审评论，简明进度将
`delegate_to_manual_agent` 归入「查找維修手冊」，将 `submit_report` 单列为
「整理報告」，并使进行中、成功和失败文案与分类一致；与主线第二轮验收的
终态「已中止」规则合并，技术细节事件与配对规则不变。经现有安全校验的手册
图片恢复原生懒加载和异步解码，保留天然尺寸与容器最大宽度。线上长章节图片
加载及正式网址仍待维护者合并部署后复测。

**手册原文页 HTML 表格（2026-11-16，[issue #292](https://github.com/qmohsu/stf_ai_diagnosis_platform_v1/issues/292)）**：
手册章节按白名单显示表格、合并单元格与格内图片。格内图片与 Markdown 图片共用手册资源路径校验，
通过后按需加载并异步解码，校验失败时显示缺图提示。脚本、样式、内嵌页面、链接标签、
事件属性与 HTML 注释均由渲染层过滤。360 px 视口内，宽表格可在自身区域横向滚动。
诊断报告继续跳过原始 HTML。本地 `npm run verify` 通过（10 个测试文件、60 项测试，生产构建通过）。
360 px 专项回归 2 项均通过；`npm run test:e2e` 在 360、390 和 1280 px 三种视口共通过 51 项。正式网址待合并部署后复测。

#### PROD-14 — PWA 与移动打磨
**目标**：可安装到手机主屏，弱网可用。**验收**：Android Chrome / iOS Safari 可安装；Lighthouse PWA 项通过；弱网下上传有进度与失败提示。
**已实现（前端 PR #277）**：manifest、图标、Service Worker 静态
离线壳、响应式页面及模拟慢请求的上传进度/取消/重试。认证、车档、
诊断、报告与手册 API 不进入离线缓存；离线不回显私有数据。
**未验收**：Android Chrome/iOS Safari 实机安装、Lighthouse PWA
门槛、真实弱网与手机尺寸布局。公网桌面第一轮验收见 issue #279；状态为
**已上线，实机验收未完成**。

### 3.7 M6 — Pilot 上线

PROD-15 于 2026-09-27 按用户决定拆为两张：**15A 运维底线**（纯后端，不依赖前端，可立即开工）与 **15B Pilot 上线**（依赖 M5 前端与 15A）。原 PROD-15 的方法与验收全部保留，按是否需要前端分到两张里。

#### PROD-15A — 运维底线（后端，不依赖前端） — **已完成（2026-09-28，PR #261 + #262 + #263；门槛评测按用户决定豁免，#264 跟进）**

**目标**：系统能备份、能恢复、能追溯、能排障；§4 里「试点前必做」的后端项一并收掉。前端一到，试点只剩发账号、看用户用。
**方法**：
- V3 库（`stf_v3`）定时备份 + 一次恢复演练（恢复到测试库并核对）；备份位置、频率、保留期在开工三轮审核里定。
- `audit_events` 保留策略作为 `jobs` 定时任务（如 90 天归档）；手册转换留下的孤儿工作目录清理。
- 结构化日志落盘并滚动（API、容器 worker、宿主机 GPU worker），容器重建后仍在。
- 收掉 §4 三行：V3 运行时账号连接数上限 + 压测（PROD-11 FM-43）；评测容器改用只读数据库角色（PROD-10 FM-16）；存储卷使用率巡检（PROD-07 FM-13）。
- 运维手册补齐：备份 / 恢复、回滚、队列操作、常见故障。

**验收**：备份恢复演练在测试库成功（行数与抽样核对一致）；归档任务在测试库按期执行；容器重建后日志仍可查；连接数上限生效，压测时 V1/V2 照常；一次评测全程只用只读账号；运维手册经一次按手册操作验证。

**开工前三轮审核（2026-09-27，`.lavish/prod15a_plan_review.html`）**：D1–D6 全部 = A——V3 与 V1/V2 两个库都备；本机一份 + 加密副本放实验室共享网络盘（用户离线保存口令）；每天一次，留 14 份每日 + 8 周每周；数据库 + 原始日志 + 手册库都备；审计事件在库里留 180 天，更早的导出存档；日志留 30 天。第二轮 63 条失效模式（盲审 61 + 代码细读 2）：处理 56、推迟 1（FM-37，见 §4）、接受 6；由此改动计划：归档删除移到宿主机维护服务、用管理员账号、只在当天备份成功后执行且上线先只记录；恢复演练与连接压测放进一次性独立数据库容器；手册库每天全量；备份用专用只读无口令账号；健康检查显示最近一次成功备份；诊断详情加「过程已归档」标记（接口新增字段）；拆两个 PR（① 备份与恢复 ② 其余）。第三轮 30 条测试（15 条 CI）。粗估上调为 3–4 天。
**第 0 步：共用数据库加固（2026-09-27，用户批准）**：开工时发现 V1/V2 与 V3 共用的 Postgres 对本机 TCP 连接免密（镜像默认 `trust`，服务器 16 个本地账号都能以超级用户连入），且在全部网卡上监听 5432（主机网络 + `listen_addresses='*'`）。① 本机 TCP 改为必须密码（`scram-sha-256`，只重载不停机，原规则留备份）；② 只在本机监听（`ALTER SYSTEM`，数据库重启约 5 秒）；③ 轮换本对话中泄露的 V3 两个数据库账号口令（含 `infra/.env` 里建库脚本用的两项）。改后 V3 部署检查全过、V1/V2 隔离比对 PASS；运维手册 §7.1。顺带把 `predeploy_check.sh`、`queue_ops.sh` 改为经环境变量传口令（原来带口令的地址出现在命令参数里，`ps` 可见）。
**T-29 盘点（开工第一步）**：本账号无 crontab、除容器健康检查外无定时器；每小时停 `stf-vllm` 的最可疑来源是 Gemma 竞赛项目里的 AI agent 按其评测规则（「确认 `podman ps` 里没有 `stf-vllm`」）停容器，已告知用户。
**PR ①（备份与恢复）**：宿主机定时服务 `stf-v3-backup.timer`（03:30 香港时间，错过补跑，失败 30 分钟后重试一次）+ `stf_v3/scripts/backup.py`（快照内计数与抽样 → 同快照导出 → 账号定义 → 存储卷 → 加密与解密核对 → 共享盘校验复制 → 按成功份数保留 → 状态文件）；专用只读备份账号 `stf_v3_backup`（`ops_roles.sql` / `db_roles.sh`，可重复执行）；`/v3/health` 新增 `backup`；部署检查第 10 项（最近一次成功备份 > 36 h 判失败）；部署前检查在备份运行时拒绝；恢复演练 `backup.py drill`（一次性无网络容器、逐表比对、`restore_finalize.sql` 收尾、按车找回演示）与 `restore-vehicle`（只写诊断内容、不写归属）；运维手册 §7。**恢复钥匙托管（用户决定，FM-51 改做法）**：用户明确「自己保管的钥匙一定会丢」，不采用离线口令或个人 SSH 私钥；钥匙文件从服务器直接拷到用户桌面（不显示内容），由用户放进自己的 Google Drive，演练加 `--passphrase-file` 用它从共享盘副本恢复（T-9）。**T-9 抓到的真问题（2026-09-28）**：第二份备份里 V1/V2 库的导出被截短（15 MB 对 20 MB），原因是服务器上的 podman 3.4 会随机截短经 `podman exec` 流出的大段数据，而只读目录的核对照样通过（正是 FM-1）；改为容器内写文件 + `podman cp` 两边核对校验值 + 导出从头到尾读一遍，所有恢复路径同样处理，补回归测试；坏备份改名隔离。另：服务的「4 小时内最多 2 次启动」也计入手动启动，手动补跑前先 `reset-failed`（手册已写）。**合并后清理时发现（2026-09-28）**：数据库镜像给演练容器自带一个匿名数据卷，删容器时没带 `-v`，每次演练都留下一个装着两个库完整明文副本的卷（共 7 个，已删）；改为删容器连同数据卷（开始前的预清理和结束后的清理都是），补回归测试。
**PR ②（其余，2026-09-28）**：
- **归档与清理**（T-14–T-18）：每天备份成功后，宿主机维护用数据库**属主**账号把 180 天前已结束诊断的过程记录导出到 `~/stf_v3_backups/archive/`（重读核对行数与校验值），在一个事务里删掉恰好这些行并标 `events_archived_at`（新迁移 `d7f3b9a2c5e1`）；行数不符整体回滚、存档撤掉；30 天前已成功 / 已取消的队列任务删除（失败的保留）；上线先只记数，`maintenance.apply` 文件出现才真删；当天没有成功备份就跳过。运行账号对过程记录仍只能追加。诊断详情与列表新增 `events_archived` / `events_archived_at`（接口契约新增字段），已归档的回放 / 直播回 410 `events_archived`。GPU 工人每天 04:40 清理失败 7 天的手册工作目录（与手册转换共用锁、删前重读状态、只删工作根目录下 UUID 命名的真目录）。
- **日志落盘**（T-19–T-21）：业务日志与框架日志走同一出口，同时写标准输出和每个进程自己的文件（API、容器工人 → 卷 `stf_v3_logs`；GPU 工人 → `~/stf_v3_logs`），UTC 零点滚动压缩、留 30 天、每进程上限 2 GB、文件 600；工人改由 `stf_v3.jobs.worker_main` 启动（先配日志，再交给原样的 procrastinate 命令行）。写文件之前抽查了一整天日志：口令 / 令牌 / 邀请码零命中。
- **连接上限**（T-22 / T-23）：`stf_v3_app` 上限 50（各池最大值之和 43 + 余量 7；池溢出收紧为 5，手册入库连接 1 条）；`/v3/health` 新增 `db_connections`；演练脚本 `conn_limit_drill.sh`（一次性容器 + `--live` 生产单次核验）。
- **评测只读账号**（T-24 / T-25）：`stf_v3_eval` 只能读手册目录、事务只读、上限 10；评测容器只拿它的连接信息，启动前核对身份不符即拒跑。
- **存储巡检**（T-26）：部署检查末尾报各卷 / 日志 / 备份 / 存档大小，卷被重建或目录权限不对只警告。
- **VIN 扫描**（T-27）：新 CI 任务 `vin-scan`（不限路径）。扫描时发现公开仓库里有 Hiace 实验车的**真实 VIN**（2026-06-20 起，3 个文件）以及 issue / 评论里两个真实 VIN（#135、#136、#167）：文件改为假 VIN；issue 正文和评论已隐去，评论删了重发以去掉编辑历史；#167 正文编辑历史里的原始版本 GitHub 不允许删，按用户决定保留；git 历史按用户决定不改写。
- **每周核对**（T-28）：`stf-v3-backup-verify.timer` 每周日 05:00 解密共享盘最新一份、逐文件核对清单校验值，结果进健康检查。
- 运维手册 v0.14：§1.5 连接上限、§5.2 评测只读账号、§7.5 归档与清理、§7.6 每周核对、§7.7 VIN 扫描、§8 日志、§9 常见故障速查。
- **门槛评测（T-25）**：评测全程用只读账号跑通（云端预检 + 两轮本地门槛）。两轮本地门槛手册 lane 未过（第一轮一题模型侧出错、整轮无效；第二轮均分 0.835 < 0.848，三题跌破 0.4；运行期间别的程序占 0 号卡算力达 95%），OBD 0.941 通过。同一显卡窗口里 main 与本分支交替各跑两轮那三道题的对照实验：两边都随机掉分（main 的 lookup-006 0.351、本分支 cross-004 模型侧出错），数据库无权限错误或连接被拒，结论为共享显卡下的逐轮波动、非本 PR 引起；用户决定加 `eval-exempt`（2026-09-28），两份成绩单如实入库，波动与「模型侧错误不进评测日志」另开 #264 跟进。

**后续：协作者只读访问与部署变动监控（#272，2026-10-30，用户决定）**：前端协作者的服务器账号经家目录 ACL 只读访问部署检出（只读不改；改后端代码、部署或接口须经用户同意）。开放前把一份对所有人可读的旧密钥备份、含实验车真实 VIN 的旧诊断输出改为只有本账号可读。新增宿主机定时服务 `stf-v3-deploy-watch.timer`（每 5 分钟，`stf_v3/scripts/deploy_watch.py` 的安装副本）：记录检出、`stf-*` 容器、宿主机工人、正在服务的接口文档摘要与迁移版本的变化，部署后 `ack`；状态 `~/stf_v3_status/` 协作者可读。10 条离线测试；服务器上实测放入 / 删除一个文件两次都被记下。运维手册 §10。

**后续：2026-11-21 停机与防复发（2026-11-22，用户决定「现在修」）**：共用服务器内存吃紧，`systemd-oomd` 杀掉了本账号下的全部容器、当晚的备份和宿主机工人；容器不会自动重启，也没有告警，网站停了约 22 小时后由人工恢复，数据没有丢。三处修复：① `jobs.recover_stalled` 遇到「排队锁已被等待中的同类任务占用」时，把卡住的任务结束为 `aborted`（此前每 2 分钟报错一次，按需模型控制器永久卡住，新诊断会一直等模型）；各任务单独处理，失败的那一轮照常报错。② 宿主机定时服务 `stf-v3-selfheal.timer` 每 2 分钟把异常退出满 3 分钟的 6 个核心容器按顺序 `podman start`：退出码 0 视为人为停掉、不动；内存仍紧张时等待；每个容器每小时最多 3 次；连带拉起的 `stf-ollama` 若此前是人为停掉的就立刻再停，避免占满显卡。③ GitHub `uptime` 工作流每 15 分钟从服务器之外探测正式网址，问题连续 4 次都在就开一个 `site-alert` issue（指派维护者，GitHub 发邮件），情况变化时更新，恢复后自动关闭。测试：`test_db_diagnosis_job.py` 新增 2 项（其中一项在真实队列表上复现事故状态）、`test_selfheal.py` 13 项、`test_uptime_probe.py` 10 项。运维手册 §12。本次不做：把容器改为 systemd 托管、备份被打断后自动补跑、服务器整机重启后的自动启动。

**后续：2026-12-02 两次「网站无法访问」告警（#300、#301，2026-12-03）**：公网两次各约半小时打不开登录页，自动恢复没有动作——容器全程健康，网关没收到那些请求，`cloudflared` 没有任何日志，只能判断请求丢在外网到服务器这一段。补两处记录，下次能分清是哪一段：① `selfheal.py` 每轮记一行隧道状态到 `~/stf_v3_status/tunnel.jsonl`（服务状态、连接数、请求 / 出错增量、本机网关、从服务器访问正式网址的结果），正式网址连续 3 轮不通而本机网关正常时重启 `cloudflared`（每小时最多一次，暂停时不动）；② `uptime_probe.py` 的告警写出逐次结果和失败方式，登录页不通而健康检查时通时，直接提示看隧道记录。验收：`test_selfheal.py`、`test_uptime_probe.py` 通过；服务器装上分支版后 `install_selfheal.sh --check` 全过、`tunnel.jsonl` 每 2 分钟一行。部署：只需在服务器重跑 `bash stf_v3/ops/install_selfheal.sh`，不重建容器。

#### PROD-15B — Pilot 上线（依赖 M5 前端 + 15A）

**目标**：第一批真实用户开始使用。
**方法**：
- Cloudflare 路由定版（前端与 API 的对外地址）。
- 发放邀请码、建成员，含第二位 manager（§4 PROD-07 FM-6）。
- 试点期模型可用性：按需拉起 vLLM 的等待对真实用户是否可接受，是否转为常驻（§4「vLLM 常驻与共享服务器」回头条件「开始稳定对外提供服务」到期复查）。**2026-11-15 复查（用户）：维持按需**——issue #285 A4 实测：共享 GPU 被别人占用 48 分钟，模型随后在启动中途退出，一次诊断等满 60 分钟后失败；目前真实用户几乎还没用诊断，真实车队开始常用诊断时再议。
- 约定测试车队与真实车队的使用边界（§4 PROD-11 FM-42）。

**验收**：第一批 pilot 用户各在手机上完成一次真实诊断；试点期间至少一次运维操作按手册完成。

## 4. 暂缓事项与回头条件（D9 要求：留档，到时能直接执行或直接判定不做）

每个里程碑结束时复查本表；触发条件出现 → 开 PROD ticket；确认不需要 → 状态改为"放弃"并写理由。

| 事项 | 触发条件（什么时候回头） | 预期动作 | 是否动地基 | 状态 |
|---|---|---|---|---|
| S2 报告内追问 | Stage 1 pilot 跑通、用户提出追问需求 | `messages` 追加、前端追问框 | 否 | 暂缓 |
| 车队历史模块（vehicle_data_twin） | 真实维修历史接入 V3 的需求确认、字段与 PII 规则定稿 | 先在 V3 后端建按车档授权的 `history` 接口，再由前端接入；Agent 工具另行实现 | 否 | 暂缓；issue #270 前端不直连 twin |
| 车队 Dashboard | 第一个 workshop 有 ≥ 10 台车在用 | `dashboard` 模块只读聚合，按 workshop 汇总 | 否 | 暂缓 |
| S3 车辆级自由对话 | S2 稳定后 | 输入护栏 + 会话复用 | 否 | 暂缓 |
| S4 系统主动触发 | 上传频率稳定、有明确触发规则 | `vehicle_events` 表 + `jobs` 事件类型（上传完成 → 规则 → 诊断） | 否 | 暂缓 |
| 相似案例 | 会话数 ≥ 100 | `case_vectors` 表 + `find_similar_cases` 工具 | 否 | 暂缓 |
| 向量检索 / RAG（pgvector + rag_chunks） | 出现"手册全文字符串搜索不够用"的真实用例，或相似案例开工 | 一条迁移加 `vector` 扩展 + 表；入库流水线加切块向量化步骤 | 否 | 暂缓（2026-09-11 从 Stage 1 移除） |
| VIN 模糊化 | 正式对外 / 出现非内部用户 | 展示层脱敏 + 导出脱敏 | 否 | 暂缓（对外前必做） |
| 第二个 workshop / 多租户 | 第二个车队确认接入 | `workshops` 加一行 | 否 | 暂缓 |
| 细粒度权限 | 出现"某台车只给某人看"的真实需求 | 权限表 + 改 `can_access_vehicle()` 一处 | 否 | 暂缓 |
| 实时遥测 / 时序库 | 产品需要"车在跑时看" | 独立评估，可能是新模块 + 时序存储 | 待评估 | 暂缓 |
| 通用日志格式层 | 第三种日志格式出现 | 针对该格式加解析器，不建通用层 | 否 | 暂缓（2026-09-17 首次触发：真机 "OBD Maximum" 格式按此加了 `maxlog` 解析器，PROD-07 D3；通用层仍不建） |
| 按车队设定日志时区 | 出现不在香港的车队 | `workshops` 加时区字段，解析器按车档所属车队取时区（现为固定 UTC+8，issue #257） | 否 | 暂缓 |
| 微服务 / K8s | 单机资源或团队规模撑不住 | 按模块边界拆 | 否（模块化单体即为此准备） | 暂缓 |
| 配额 / 限流 | 出现滥用或资源争抢 | 网关层限流 | 否 | 暂缓 |
| 模型微调 | golden 分数在提示词/工具优化后仍达不到目标 | 走 V1 §11 路线 | 否 | 暂缓 |
| V1/V2 数据迁移 | 明确需要老数据在 V3 可见 | 一次性导入脚本 | 否 | 暂缓（默认放弃） |
| 队列库升级（PROD-06 FM-17） | 升级 procrastinate 时 | 容器与宿主机 worker 同步升级到同一版本并跑它的库迁移；`install.sh` 版本校验改 pin | 否 | 暂缓（两边锁死 3.9.0） |
| 手册摘要出境开关（PROD-06 FM-22） | 正式对外 / 出现非内部用户前（与 VIN 模糊化同批） | 设置项切换章节摘要到本地 vLLM，或关闭摘要 | 否 | 暂缓（对外前必做） |
| CJK 手册质量门调参（PROD-06 FM-36） | 某本 CJK 手册反复过不了 I1–I8 | 单开小 ticket 调 MinerU / 门阈值，不改门 | 否 | 暂缓 |
| 第二位 manager（PROD-07 FM-6） | pilot 上线前 | 同一车队再发一枚 manager 邀请码给第二个人（`create_workshop.py --manager-codes 1`） | 否 | 已排入 PROD-15B |
| 存储卷使用率巡检（PROD-07 FM-13） | 接入第三台车，或任一 V3 卷使用率过半 | 把 `stf_v3_obd_logs` / `stf_v3_manuals` 使用率加进日常巡检或 `deploy_check.sh` 报数 | 否 | 已完成（PROD-15A PR ②，2026-09-28） |
| **真机补录（PROD-07 FM-25）** | **截止 2026-10-01**（PR 开出日 2026-09-17 + 14 天） | 协作者按 issue #257（2026-09-27 交接，优先于安装手册第 0、2 节）装机并跑一趟；我们在 PROD-07 条目补"真机验收通过"。到期未跑 → PROD-07 标"部分验收"并在下次汇报提出，不阻塞 PROD-08 | 否 | 等待外部 |
| 并发诊断排队（PROD-08 FM-11） | PROD-11 建诊断队列时 | 诊断 job 并发设为 1（单模型串行），每次模型调用耗时已在事件里；出现真实并发需求再评估模型服务并发 | 否 | 已处理（PROD-11：诊断任务共用锁 `diagnosis-model`，容器 worker 一次只跑一个，其余排队；CI 测试锁住） |
| golden 手册编号映射（PROD-08 FM-56） | PROD-10 开工时 | 核实：V3 库的手册编号与 V2 逐字相同（PROD-06 连编号一起搬），无需映射；评测开跑前核对 golden 引用的编号都在库里，缺失时映射到唯一匹配车型的手册并记入成绩单，否则拒跑 | 否 | 已处理（2026-09-23，PROD-10） |
| Ollama 常驻显存（PROD-08） | PROD-09 起 vLLM 前 | 服务器 Ollama `keep_alive=-1`，qwen3.5 常驻 57 GB；起 vLLM 前先卸载（`ollama stop` 或停容器） | 是 | 已处理（2026-09-19：vLLM 常驻是新常态；回退 Ollama 的互斥步骤见运维手册 §4.4） |
| 预算校准（PROD-09 FM-25） | PROD-10 有打分器与多用例后 | vLLM 档默认值只按 PROD-09 的三轮真跑定（带安全余量）；PROD-10 跑完 45 条 golden 后按 P95 耗时 / 请求数重定 | 否 | 已处理（2026-09-24：两次 golden 校准，小助手墙钟 300 秒、请求 20 次；主 Agent 无整诊断 golden，预算维持） |
| V1/V2 与 vLLM 抢显存（PROD-09 FM-27） | 若 V1/V2 容器重新启用 | 两者不能同时驻留模型：V1/V2 的 Ollama 模型与 vLLM 互斥（运维手册 §4.4）；应用改造归 #237 | 否 | 暂缓（V1/V2 将退役） |
| 开/关思考的影响（PROD-09 FM-45） | 小助手：PROD-10 已做；主 Agent：有整条诊断流的 golden 后 | 小助手层面 45 题对照：开思考 0.853 / 0.902、关思考 0.878 / 0.885，一轮慢约 60%，维持关思考；主 Agent 与完整诊断的对照等整诊断 golden | 否 | 部分处理（小助手结案，主 Agent 暂缓） |
| 嵌入模型（PROD-09 D4） | V3 引入向量检索时 | 在同一 vLLM 上加嵌入模型（或 Ollama `nomic-embed-text`）；本 ticket 划掉"嵌入模型走同一 vLLM" | 否 | 暂缓 |
| 手册图片（PROD-09 D5） | PROD-10 基线后若"依赖图"的题明显失分 | Qwen3.6-27B 有视觉架构；打开 `STF_V3_MANUAL_IMAGES_ENABLED` 前先验证 vLLM 带图参数与显存预留 | 否 | 暂缓（2026-09-24 基线：依赖图六题 0.921，手册 lane 第二高，未触发） |
| 评测进程持有生产凭据（PROD-10 FM-16） | 出现真实用户流量前 | 评测容器改用只读数据库角色、不注入与评测无关的变量（PROD-10 已做到：一次性容器、手册卷只读、不传登录密钥、行数前后一致） | 否 | 已完成（PROD-15A PR ②，2026-09-28） |
| 评测与手册转换抢第二张卡（PROD-10 FM-38） | 多人使用或手册上传 > 每周一次 | 评测前置检查 GPU 队列空闲并在评测期间暂停手册入库；此前运维手册写明"评测期间不上传手册" | 否 | 暂缓 |
| OBD 拒答方式适配（PROD-10 D5） | PROD-10 合并后 | 根因：V2 提示词里"总结里提到的 DTC 都要引用"与"无证据拒答不附引用"两条规则在拒答时互相矛盾，Qwen3.6 选了前者（把看过的转速和两个解不开的雅马哈 DTC 当引用）；另一题（adversarial-002）一直分析含义不明的原始氧传感器信号直到用满请求。提示词改为：拒答规则明确优先、给出拒答样例、发现阶段后先判定能不能答（拒答最多再调一次统计）、问到具体 DTC 时引用它。单开小 PR，用新门槛衡量（预计收回 adversarial 题约 0.3） | 否 | 已处理（2026-09-24，PR #250）：本地门槛评测手册 0.857 / OBD **0.945**（基线 0.885）通过；拒答题不再附信号引用（adversarial-001 0.58 → 0.94、-002 0.62 / 0.73 → 0.94、-003 → 0.99）。残留：本地仍在两道拒答题上附两个雅马哈故障码（各约 −0.06；同模型 API 预检里没有），不再单独处理，出现在真实诊断报告里再看。同模型 API 预检与本地门槛评测交叉对照：OBD 均分 0.948 / 0.945，逐题平均差 0.025（本地同代码两遍为 0.046），相关 0.86；引用习惯与请求数有稳定差异（本地附雅马哈故障码、请求更多）——API 预检可作改提示词时的快速预估，合并仍以本地为准 |
| vLLM 常驻与共享服务器（PROD-10） | 开始稳定对外提供服务；或服务器硬件升级（见下方"服务器升级"一行） | **已决策（2026-09-24，用户）：按需拉起，不常驻。** **2026-11-15 复查（用户）：维持按需，真实车队开始常用诊断时再议**（issue #285 A4：共享 GPU 下一次诊断等满 60 分钟后失败）。 评测 / 验证 / 诊断需要时，先确认两张卡空闲（**2026-09-27 用户放宽：别人每张卡合计 < 6 GB 即可**——Martin 的 AI 代理整晚一批接一批地跑 1–9 GB 的小任务，"两卡全空"会让诊断与评测长时间等待；vLLM 占 36.9 GB，对方留约 3 GB 余量）再 `vllm_ctl.sh start` + `wait`（冷启动约 10–12 分钟），用完 `vllm_ctl.sh stop`；不装开机自启单元。vLLM 停着时部署核验第 9 项按原因跳过（`LLM_CHECK=skip`），这是常态而非故障。PROD-11 开工时须回答"vLLM 停机时诊断请求怎么拿到模型"（排队 + 按需拉起，或同模型 API 后备 `qwen-openrouter`，后者涉及数据出境与费用） | 否 | 已决策 |
| 学生 Swagger 走查（PROD-11 T-25） | 负责前端的学生有空时 | 测试车队 + 邀请码已在服务器备好（600 权限文件，不进仓库）；学生只凭 Swagger 走 注册 → 建车 → 上传 → 诊断 → 读报告，记录卡住的地方改说明；走通后在 PROD-11 条目补"评审者验收通过" | 否 | 等待外部 |
| golden 塌方线过敏（PROD-11） | 下次改受管路径的 PR 之前 | 已由 #253 处理（2026-09-27，三轮审核通过）：塌方线跨次判定——同一道题在本 PR 两份可比成绩单里都跌破 0.4、或一份里 3 道跌破才失败，只有一份且有题跌破为「待确认」（红）；PROD-11 两份成绩单在新规则下不加豁免即通过；每份成绩单旁附显卡争用记录（`<base>.contention.json`，只存数字），门槛只警告不改判定 | 否 | 已处理 |
| 门槛代码本身未受保护（#253 FM-6） | 仓库有第二位提交者，或门槛判定代码被非本人的 PR 修改时 | 把门槛判定模块与 CI 门槛脚本纳入「须用户加标签」的保护，与门槛数值文件同级 | 否 | 暂缓 |
| 评测期间自家流量未归类（#253 FM-9） | 争用记录出现抢占、却显示没有其他负载时 | 在评测程序里区分评测请求与其他请求（受管路径，届时一并跑评测）；目前靠运维手册「评测期间不并跑、不排诊断」 | 否 | 暂缓 |
| 挑着交评测结果（#253 FM-22） | 仓库有第二位提交者，或发现某 PR 的成绩单运行编号不连续时 | 启动脚本给每次运行编连续序号并写进争用记录，门槛发现断号或重号时警告 | 否 | 暂缓 |
| 控制器把本账号的其他 vLLM 当成自己的（#253 服务器发现） | 同账号的其他项目再在这两张卡上跑 vLLM 时 | 已由 #255 处理（2026-09-27，三轮审核通过）：按账号 + 所在容器 / 服务认 GPU 进程，只有 `stf-vllm` 容器里的算 V3 的 vLLM；本账号在 V3 容器与宿主机 GPU worker 之外的进程算「本账号其他项目」，与其他团队一样占用、诊断排队（对外文案「服务器上的另一项内部任务正在使用显卡」）；#253 的争用采样同样改为按容器名认 | 否 | 已处理 |
| 检查与拉起之间的空档（#255 FM-12） | 出现一次「另一项目两轮之间的空档里 V3 拉起失败」时 | 改为「连续 2–3 轮都空才拉起」（控制器阈值规则，届时一并评估） | 否 | 暂缓 |
| OBD 请求上限尾部（PROD-10） | PROD-11 真实诊断里出现"用满 20 次请求" | adversarial-002 两遍基线都用满 20 次请求（一直在找不存在的证据）；届时评估提高上限或在提示词里给"找不到就停"的步数。D5 小 PR 已在提示词里加"发现阶段后先判定、拒答最多再调一次统计"，看它的门槛评测里 adversarial-002 是否还用满 | 否 | 暂缓（本地门槛评测：adversarial-002 请求 20 → 10，但 adversarial-001 用了 19 次，尾部仍在；按原触发条件在 PROD-11 真实诊断里看） |
| 云端对照 OBD 工具参数（PROD-10） | 需要云端 OBD 对照时 | deepseek-v3.2 反复写错 `get_signal_stats` 的 `include` 参数格式，4 题出错；放宽参数格式或在描述里给例子 | 否 | 暂缓 |
| 硬件升级时系统盘被换（PROD-15A FM-37） | 服务器升级排期确定时 | 升级前一周按运维手册 §7.3 用离线口令从共享盘加密副本完整恢复一次到一次性容器；把重新开启 linger、安装备份定时器（`install_backup.sh`）、确认共享盘路径写进升级步骤 | 否 | 暂缓 |
| 服务器升级到 4 × RTX PRO 6000（2026-09-24 获悉，约两个月内） | 升级排期确定时 | ① 与管理员谈卡的分配；硬件升级是"vLLM 常驻"决策的回头条件之一，届时重新评估常驻；② 升级前确认软件栈支持 Blackwell：驱动与 CUDA 12.8 以上、vLLM 镜像、宿主机 MinerU 的 PyTorch、V1/V2 的 Ollama、Podman 的 GPU 插件，预留 V3 停机窗口；③ 同一模型先在新卡上跑一轮 golden（vLLM 部署文件在门槛管理路径里，改它的 PR 会被强制评测），27B 可改为一卡一份以提高并发；④ 换更大的模型走基线重置 PR，先逐个候选跑 golden，再按新模型重校子代理预算 | 否 | 暂缓 |
| 测试车队刷诊断挤占真用户（PROD-11 FM-42） | 测试车队的诊断量影响到真车排队，或 vLLM 因联调长时间不停 | 先在联调说明里约定用法；真出现时加一个全局排队上限（例如测试车队同时最多 1 个排队），或给测试车队单独的空闲停机时间 | 否 | 暂缓 |
| V3 拖累共享 Postgres 连接数（PROD-11 FM-43） | V1/V2 容器重新启用，或出现数据库连接数告警 | 给 V3 的运行时账号设连接上限（`ALTER ROLE stf_v3_app CONNECTION LIMIT …`）并压测：直播每次轮询已是借连接即还（FM-36） | 否 | 已完成（PROD-15A PR ②，2026-09-28） |
| twin 自由文本 PII 边界 | 未来 V3 `history` 接入真实车队病历文本前 | 盘点描述、备注等自由文本并确定删除、脱敏或允许透传规则，再加测试 | 否 | 暂缓；当前前端无 twin 调用 |
| 前端组件选型 | PR #277 评审时 | 维护者接受直接使用 Radix + Tailwind；设计文档保留与既定 shadcn/ui 选型的差异记录 | 否 | 已决定（2026-11-07） |
| 前端完整 Stage 1 | 2026-11-09 已上线，第一轮验收见 issue #279 | 继续在手机、真实手册卷、弱网及 Jetson 行程中逐项验收 PROD-12～14；最终报告保持单一视图 | 否 | 公网桌面第一轮通过；第二轮与实机验收未完成 |

## 5. 待决策

全部 9 项已拍板（2026-09-08），结果见 §0.1；存档 `.lavish/v3_dev_plan_decisions.html`。

issue #270 前端与部署配置已合入，维护者于 2026-11-09 完成部署和切换；第一轮验收见 issue #279。PROD-12～14 的第二轮、手机、弱网及真实设备验收仍待完成。
既定 shadcn/ui 选型与代码使用 Radix/Tailwind 的差异保留记录，维护者已接受当前实现。

## 6. 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v1.44 | 2026-12-03 | 2026-12-02 两次「网站无法访问」告警（#300、#301；容器健康，请求丢在外网到服务器这一段，没有记录可查）后，记在 PROD-15A「后续」：自动恢复脚本每轮记录隧道状态并在隧道卡死时重启；外部告警补逐次结果和失败方式。运维手册 §12.2.1。 |
| v1.43 | 2026-11-22 | 2026-11-21 停机（共用服务器内存吃紧，容器被系统杀掉后约 22 小时没人知道）后的防复发，记在 PROD-15A「后续」：`jobs.recover_stalled` 排队锁冲突修复、宿主机自动拉起定时服务 `stf-v3-selfheal.timer`、GitHub `uptime` 外部探测与告警 issue。运维手册 v0.21（§12）、设计文档 v1.30（§1.7）、CLAUDE.md 同步。运维工具，架构未变，**图无需改动**。 |
| v1.42 | 2026-11-17 | PROD-06 宿主机转换环境 PyMuPDF 1.24.14 → 1.28.0（旧版抢救表格乱码），`install.sh --check` 核对版本，部署须重跑 `install.sh`。架构未变，**图无需改动**。 |
| v1.41 | 2026-11-17 | PROD-06 入库流水线：图表说明 / 脚注取文字，不再把 MinerU 的结构写进正文；存量 TRICITY155、Corolla 两本手册就地修正（行号与索引结构不变，只更新正文哈希）。架构未变，**图无需改动**。 |
| v1.40 | 2026-11-17 | issue #292 后续：PROD-06 入库流水线复制表格 HTML 里引用的图片（此前从未复制，TRICITY155 缺 147 张，已用当初的转换输出补齐，正文与索引不变），构建报告记录复制数与缺失清单。架构未变，**图无需改动**。 |
| v1.39 | 2026-11-16 | PROD-13 修复手册原文页遗漏 HTML 表格的问题，补充合并单元格、格内图片、安全过滤、移动端局部滚动与诊断报告回归。架构未变，图无需改动。见 [issue #292](https://github.com/qmohsu/stf_ai_diagnosis_platform_v1/issues/292)。 |
| v1.38 | 2026-11-16 | issue #288：PROD-08 记报告手册引用的两处修正——只有 `read_manual_section` 真读到章节才记为 `trace`，并以唯一 node id 引用（同名章节时 AI 猜的编号不再冒充已核实，网页章节接口一定能打开）；正文里的引用保留中文章节名，不再截成 `fuel-fault-`。工具返回内容不变；评测门槛成绩单随 PR 提交。架构文档 v1.29；架构未变，**图无需改动**。 |
| v1.37 | 2026-11-16 | [PR #281 评审评论](https://github.com/qmohsu/stf_ai_diagnosis_platform_v1/pull/281#issuecomment-6747883085) 后续：PROD-13 记录 `delegate_to_manual_agent`、`submit_report` 简明分类和状态描述修正，以及经安全校验的手册图片恢复懒加载、异步解码；合并主线的部分报告与终态未配对查询「已中止」规则，保留原生尺寸与技术细节视图。待合并部署及线上复测。无架构变化，图无需改动。 |
| v1.36 | 2026-11-15 | 仓库示例 VIN 统一换成新的合成值（序号 000000，校验位有效）：测试、夹具、脚本、文档与评测常量 `FAKE_VIN` 同步，CI `vin-scan` 白名单只认新值；行为不变。评测门槛成绩单随 PR 提交；架构未变，**图无需改动**。 |
| v1.35 | 2026-11-15 | issue #279：PROD-09 记报告落文去掉第一个标题前的英文过场话（短纯文字才去，部分报告提示头在后）；评测门槛成绩单随 PR 提交。架构文档 v1.28；架构未变，**图无需改动**。 |
| v1.34 | 2026-11-15 | issue #285 A4（共享 GPU 下诊断等满 60 分钟后失败，模型启动中途退出却查不到原因）：PROD-11 记 `vllm_ctl.sh stop`（手动或按需控制器）在 `down` 删除容器前，先把退出码、是否 OOM、重启次数、当时显卡占用和末 3000 行日志存到 `~/stf_v3_logs/vllm/`（仅本人可读，留最新 20 份）；M6 与 §4「vLLM 常驻与共享服务器」记用户 2026-11-15 复查结论：维持按需。运维手册 v0.19。只改运维脚本，架构未变，**图无需改动**。 |
| v1.33 | 2026-11-12 | issue #279 第二轮验收：PROD-12 记录第二轮结果；Nginx `auth` 限流改回 429（原默认 503 让登录页误报服务故障），网关冒烟测试加连发检查；需真手机和车载 Jetson 的人工项转 issue #285。架构文档同步至 v1.27。 |
| v1.32 | 2026-11-11 | 根据 [issue #279 第二轮验收评论](https://github.com/qmohsu/stf_ai_diagnosis_platform_v1/issues/279#issuecomment-6776146609)，PROD-13 补部分报告左侧状态与摘要、终态未配对查询的「已中止」文案及浏览器回归；保留运行中进度与技术细节。改动待维护者合并部署后在正式网址复测；无架构变化，图无需改动。 |
| v1.31 | 2026-11-11 | issue #279 后端小 PR：PROD-06/13 记录旧 TRICITY155 索引声明的非编号正文可通过编号、同目录路径与 SHA-256 校验供章节和图片读取；缺失或损坏继续返回 409。[PR #280 评审意见](https://github.com/qmohsu/stf_ai_diagnosis_platform_v1/pull/280#issuecomment-6747889917) 后续将校验结果按索引和正文的路径、纳秒修改时间与大小缓存，变化时重检；补离线回归测试，不改手册、索引解析器和评测基线。无架构变化，图无需改动；线上性能与 TRICITY 复测待维护者部署。 |
| v1.30 | 2026-11-10 | issue #257：PROD-05 修订记录仪时间口径（按香港时间解读、读出以香港时间表示、迁移 `e5a9c3f1d8b4` 修正存量）；§4 加“按车队设定日志时区”暂缓项。设计文档 v1.26。无架构变化，图无需改动 |
| v1.29 | 2026-11-10 | issue #279 前端及文档 PR：D6、M5、PROD-12～14、§4/§5 如实记录 2026-11-09 已由维护者部署上线及第一轮公网桌面验收；列明 TRICITY155 后端修复待部署复测，以及第二轮、手机、弱网和 Jetson 未验收项。前端修复图片拉伸、自动填充登录、简明进度和模型前缀；运维手册 v0.18 修订 Nginx 安全重建命令。无架构变化，图无需改动。 |
| v1.28 | 2026-11-09 | PR #278 维护者意见：PROD-04 补前端部署核验第 11 项和 V3 三服务重启顺序，§11.1 先核对线上手册章节接口并按需部署已合入后端；旧网页不再由 V1/V2 例行部署启动。设计文档 v1.25、运维手册 v0.17；架构未变，图仅同步版本标题；未在 PolyU 执行 |
| v1.27 | 2026-11-09 | issue #270 上线配置 PR：PROD-04 与 PROD-12～14 补独立前端 Compose、可信隧道真实 IP、Nginx 根路径、持久日志卷和可迁出的 OpenAPI 契约快照；§4/§5 记维护者接受 Radix + Tailwind，部署、公网与实机验收仍待维护者。设计文档 v1.24、运维手册 v0.16 和网关关系**图已同步** |
| v0.1 | 2026-09-07 | 初稿：7 个里程碑、15 张 PROD ticket（PROD-01 到验收级，其余到目标/方法/验收层）、非目标清单草案、9 项待决策 |
| v1.26 | 2026-11-07 | issue #270 前端 PR：D3/D6、PROD-04、PROD-12～14 记录 `obd-ui-v3/` 同源 BFF、Windows 启动器、前端 CI、JSON 访问记录及模拟链路；§4/§5 明确 twin/组件选型与真实设备、手机、公网验收边界。设计文档 v1.23（§1.4.1 等）、设备手册 §2、前端→V3 调用关系**图已同步**；Compose/Nginx 上线切换未包含本次 PR |
| v1.25 | 2026-11-06 | issue #270 后端小 PR：PROD-06 补记已入库手册章节/图片来源接口的本地实现与待验收边界；PROD-13 明确只有后端来源能力已接入，前端跳转和真实手册/公网验证仍未完成。设计文档 v1.22（§1.8）、OpenAPI 同步；未改变服务或调用架构，**图无需改动** |
| v1.24 | 2026-10-30 | **#272（用户决定）**：前端协作者只读访问部署检出（家目录 ACL；开放前收紧旧密钥备份与含真实 VIN 的输出）；新增部署变动监控 `stf-v3-deploy-watch.timer`（每 5 分钟记录检出 / 容器 / 宿主机工人 / 接口文档 / 迁移版本的变化，部署后确认）。PROD-15A 条目补「后续」一段；运维手册 v0.15（§10）、设计文档 v1.21、CLAUDE.md 同步。运维工具，架构不变，**图无需改动** |
| v1.23 | 2026-09-28 | **PROD-15A 完成**（PR #261 备份与恢复、#262 演练数据卷、#263 其余；main 已部署，部署检查全过、隔离 PASS）。#263 的门槛评测手册 lane 未过，同窗口 main 对照证明为共享显卡下的波动、非该 PR 引起，用户决定 `eval-exempt`；跟进 #264。之后的例行事项：首批非零计数出现时核对后再打开 `maintenance.apply`（队列约 10 月 12 日、归档约 2027 年 3 月），完整恢复演练每季度一次。仅文档，架构不变，**图无需改动** |
| v1.22 | 2026-09-28 | **PROD-15A PR ②**：归档与清理（180 天过程记录 → 存档 + `events_archived` 接口字段、30 天队列流水、7 天手册工作目录；先只记数）、日志落盘（每进程文件、30 天）、连接上限 50 + 演练、评测只读账号、存储巡检、每周核对、VIN 扫描（发现并清理公开仓库与 issue 里的真实 VIN）。§4 三行（FM-13 / FM-16 / FM-43）改为已完成。运维手册 v0.14、设计文档 v1.20、CLAUDE.md 同步；新增日志卷与每周核对，**图已同步** |
| v1.21 | 2026-09-28 | **PROD-15A PR ① 后续（小 bug 直接修）**：恢复演练每次留下一个装着两个库明文副本的匿名数据卷（删容器没带 `-v`，共 7 个，已从服务器删除）；演练开始前与结束后都连同数据卷一起删，补回归测试。运维手册 v0.13 同步；无架构变化，图不变 |
| v1.20 | 2026-09-27 | **PROD-15A 开工**：三轮审核（D1–D6 = A；63 条失效模式：处理 56 / 推迟 1 / 接受 6；30 条测试；两个 PR）写入 PROD-15A 条目；第 0 步共用数据库加固（本机 TCP 需密码、只在本机监听、轮换泄露的 V3 口令）；T-29 盘点结论；PR ① 备份与恢复落地。§4 新增 FM-37（硬件升级前异地恢复）一行。设计文档 v1.19（§1.7 备份与数据库访问）、运维手册 v0.12（§7）、CLAUDE.md 同步；新增宿主机备份服务，**图已同步** |
| v1.19 | 2026-09-27 | **PROD-15 拆分（用户决定）**：拆为 **15A 运维底线**（备份 + 恢复演练、审计归档与孤儿目录清理、日志落盘、连接数上限、评测只读账号、存储卷巡检、运维手册补齐；不依赖前端，可立即开工）与 **15B Pilot 上线**（路由定版、发邀请码与第二位 manager、试点期 vLLM 可用性复查、测试车队边界；依赖 M5 + 15A）。原方法与验收全部保留、按是否需要前端分配。§2.1 里程碑表、§2.2 关键路径、§2.4 运维演练行、§4 四行（FM-6 → 15B；FM-13 / FM-16 / FM-43 → 15A）同步。设计文档 v1.18、运维手册 v0.11 改引用；无架构变化，**图无需改动** |
| v1.18 | 2026-09-27 | **#258（PROD-07 后续，小 bug 直接修）**：上传器 V3 本地出错（配置文件读不了、非 UTF-8、待传目录建不了、补传中崩溃）不再连带 V2，记为 V3 `config_error`；V2 密码新增 `--password-file` / `STF_V2_PASSWORD`；V3 拒收原因里的 VIN 打码。PROD-07 条目补正式库核对（实际 1 车档 / 1 token）与 #257 学生自助接入交接；§4 真机补录一行指向 #257。安装手册、`infra/README_OBD_AGENT_SETUP.md` 同步；无架构变化，**图无需改动** |
| v1.17 | 2026-09-27 | **#255（PROD-11 后续）**：三轮审核通过（D1–D4 = A；32 条失效模式：处理 24 / 推迟 1 / 接受 7；12 条测试）。控制器按账号 + 容器 / 服务认 GPU 进程，本账号其他项目算占用；等待原因细分（其他团队 / 服务器上的另一项内部任务 / 转换手册 / 旧版本模型 / 本系统其他任务）、未知原因用通用句；健康检查 `blocked_by`；状态变化日志 `llm.blocked`；#253 争用采样同规则。§4 该行改为已处理，新增 FM-12 暂缓一行。golden 门槛按 D4 豁免（评测不经过控制器） |
| v1.16 | 2026-09-27 | **#253（PROD-10 后续）**：三轮审核通过（D1–D3 = A；35 条失效模式：处理 28 / 推迟 3 / 接受 4；13 条测试）。塌方线改为跨次判定、单份 ≥ 3 道判失败、只有一份为「待确认」；显卡争用记录（宿主机采样服务跟随评测容器，只存数字）与门槛警告、PR 检查摘要。§4「golden 塌方线过敏」改为已处理，新增 FM-6 / FM-9 / FM-22 三行暂缓与「控制器把本账号的其他 vLLM 当成自己的」一行 |
| v1.15 | 2026-09-27 | **PROD-11 完成**（PR #252，交付核对板通过；golden 门槛两次均值过线、塌方线各有 1–2 题随机跌破，用户加 `eval-exempt` 合并）。服务器核验发现并修复 6 个问题（worker 表注册、vLLM 独立 scope、外部停机、按卡合计、撞上限后的收尾报告 + 200 万 token、评测锁残留）；用户决定 vLLM 在别人每卡 < 6 GB 时即可拉起。§4 新增"学生 Swagger 走查"（等待外部）与"golden 塌方线过敏"（暂缓）两行 |
| v1.14 | 2026-09-25 | PROD-11 开工：三轮审核（D1–D4 = A；54 条失效模式；27 条测试）写入 PROD-11 条目；§4"并发诊断排队"改为已处理（诊断任务共用锁）；新增 FM-42（测试车队刷诊断）、FM-43（共享 Postgres 连接数）两行回头条件。2026-09-26 补服务器核验五项发现与修复（PROD-11 条目） |
| v1.13 | 2026-09-24 | **vLLM 按需拉起、不常驻**（用户决定）：§4"vLLM 常驻与共享服务器"由待决策改为已决策，回头条件为开始稳定对外服务或硬件升级；"服务器升级"一行注明它是常驻决策的回头条件；PROD-11 条目加前提（开工先定 vLLM 停机时诊断请求如何获得模型）。运维手册 v0.7（§4 按需为常态、不装开机自启单元、重启顺序不再先起 vLLM）、设计文档 v1.14、CLAUDE.md、`vllm_ctl.sh` 注释同步；部署策略变化，架构不变，**图无需改动** |
| v1.12 | 2026-09-24 | PROD-10 后续小 PR（D5，PR #250）：OBD 小助手提示词适配新模型的拒答方式——拒答规则明确优先于"总结里的 DTC 都要引用"、给出拒答样例、发现阶段后先判定能否回答（拒答最多再调一次统计）、问到具体 DTC 时引用它；新增单元测试 6 条；门槛评测结果见 §4 该行。§4 新增"服务器升级到 4 × RTX PRO 6000"回头条件，"OBD 请求上限尾部"记提示词侧处理。修正 CLAUDE.md 与 V3 部署文件注释里的迁移命令：迁移服务带 `migrate` profile，原写法在 podman-compose 1.5 下只打警告不执行（缺 `--profile migrate`）。运维手册 v0.6（基线重置示例的 OBD 验收线改为 0.884）。显卡被占时的同模型 API 预检：模型适配档新增 `qwen-openrouter`（同一 Qwen3.6-27B 经 OpenRouter，用 OpenRouter 的 `reasoning.enabled=false` 关思考、可固定托管方、预算同本地），评测命令行加 `--cloud-model` / `--cloud-provider`；预检成绩单记为云端、不计入门槛（设计文档 v1.13，图无需改动）。本地门槛评测（提交 2fd63fb）：手册 0.857、OBD 0.945，过线；手册两题波动（cross-005、image-004，手册代码未动） |
| v1.11 | 2026-09-24 | PROD-10 DONE（PR #249，交付核对板通过；服务器磁盘清理旧镜像后可用 122 GB）：golden 评测移植进 `stf_v3/evals/`（V2 打分器 / 判卷 / 拼法逐字复制 + V3 执行层）、题目与日志副本带哈希清单、一次性评测容器脚本、CI `eval-gate`；V3 首次基线手册 0.878 / OBD 0.885。修掉 V3 小助手三处与 V2 的差异（强制收尾答案丢失 → 只在那一轮给 `final_answer`；字符串引用被丢；工具返回被截断），预算重校为墙钟 300 秒 / 请求 20 次；顺手修 PROD-09 的密钥嵌套默认值与判卷输出上限。三轮审核：D1–D4 + FM-3 / FM-11 细化；59 条 FM；23 条测试；开工后 D5（OBD 线用 V3 实测）/ D6（容差按 lane：0.03 / 0.06）。§4：FM-56 编号映射、FM-25 预算校准结案，FM-45 小助手结案，手册图片填入 0.921；新增 OBD 拒答适配、vLLM 常驻与共享服务器、OBD 请求上限尾部、云端 OBD 参数、FM-16、FM-38。设计文档 v1.12（§1.7 评测门槛落地、§1.4 vLLM 按需；图无需改动） |
| v1.10 | 2026-09-19 | PROD-09 DONE（vLLM 正式化：独立部署文件 + 控制脚本 + systemd 单元，显存 0.80；三档模型适配 `qwen-vllm / qwen-ollama / generic`，思考关 + 残留过滤 + 工具调用残留检查；云端对照口 `--cloud`（密钥回退 OPENROUTER_API_KEY）；预算按档默认；部署核验第 9 项；默认配置改指 vLLM）。三轮审核：D1–D5 + 思考待办；45 条 FM 全按推荐（改盲审 4 条为接受）；16 条测试。§4 新增 FM-25 / FM-27 / FM-45 / D4 / D5 五条回头条件，Ollama 常驻项关闭。设计文档同步至 v1.11（§1.4 LLM 供给落地；架构图已含 vLLM，无需改动） |
| v1.9 | 2026-09-17 | PROD-08 DONE（Pydantic AI 2.44 运行时：三格式直读器、12 个工具、两个子代理以工具形式挂载、10 种事件、四道预算闸门 → 部分报告、压缩 / 记忆、手册子代理护栏、报告引用抽取、唯一模型来源 + 云端守卫、`diagnose_once.py` 真跑脚本；无新迁移、无新接口）。三轮审核：D1 冒烟用现有 Ollama、D2 默认繁体中文；57 条 FM 全按推荐（FM-26 按 V2 锁定决定接受）。§4 新增 FM-11 并发排队、FM-56 golden 编号映射、Ollama 常驻显存。设计文档同步至 v1.10（§1.4 运行时口径落地；架构图已含 Pydantic AI 与子代理，无需改动） |
| v1.8 | 2026-09-17 | PROD-07 DONE（**D3：真机日志是 "OBD Maximum" 格式，V3 针对性加 `maxlog` 解析器 + 迁移 `b2c3d4e5f6a7`**；Jetson 上传器双推：V2 腿不变、V3 腿由设备 env 文件开关；重试 + 待传目录 + `--drain` 退避补传 + 拒收目录 + 401 留待传；`--self-check`；退出码 0/1/2；V3 拒收结构化日志；`onboard_first_workshop.py` 建档脚本；装机手册 `docs/v3_device_install.md`；CI `uploader` job py3.8/3.11；冒烟 42 步）。三轮审核：D1 车队 "PolyU STF 实验车队" / 负责人 manager / Perry 技师，D2 服务器等价验证即完成、真机作补录；36 条 FM 全按推荐。§4 新增 FM-6 第二 manager、FM-13 卷巡检、FM-25 真机补录截止 2026-10-01。设计文档同步至 v1.9（§1.8 设备上传口径补充；无架构变化，图无需改动） |
| v1.7 | 2026-09-14 | PROD-06 DONE（`knowledge` 模块：手册库接口、一步到位入库流水线、gpu 队列任务、宿主机 GPU worker、V2 知识库搬迁、队列运维演练四项 + stalled 回收）。三轮审核决策：入库一步到位、marker 退出 V3、宿主机 worker 用 uv 装 3.11 直接跑 V3 代码；§4 新增 3 条推迟项（FM-17 队列库升级、FM-22 摘要出境开关、FM-36 CJK 质量门）。设计文档同步至 v1.8（§1.4 队列口径、§1.8 知识库口径；无架构变化，图无需改动） |
| v1.6 | 2026-09-14 | 新增 §2.5 **开工前三轮审核流程**（高层介绍 → 盲审失效模式 → 按失效模式推导测试 → 才开工；计划页不引用代码路径；核对板加 FM → T → 结果追溯）；技能 `.claude/skills/ticket-kickoff/SKILL.md`。自 PROD-06 起适用。无架构变化，图无需改动 |
| v1.5 | 2026-09-13 | PROD-05 DONE（`ingest` 模块：成员 / 设备上传、格式嗅探、sha256 去重、文件存储卷、VIN 核对）。开工前决策 D1–D3：不碰真 Jetson、**VIN 不一致改为拒收**（验收条款随之改写）、备份等 PROD-15。§4 无新增暂缓项（Jetson 双推 = PROD-06 后小 ticket，见 PROD-05 决策）。设计文档同步至 v1.7（§1.8 `obd_logs` 口径改为拒收；无架构变化，图无需改动） |
| v1.4 | 2026-09-13 | PROD-04 DONE（V3 常驻 + 对外可达 + CI + 部署核验；三个部署坑记入 CLAUDE.md）。设计文档同步至 v1.6（nginx 路由属部署拓扑，图无需改动） |
| v1.3 | 2026-09-11 | PROD-03 DONE（FastAPI 骨架、fastapi-users + 邀请码、workshop / 车档 / 设备凭证 API、OpenAPI 契约 v1 `docs/api/v3_openapi.json`）；新增 §2.4 测试策略（八类测试、CI 两层）；DoD 加"测试补齐 + 挑战清单"；新增可复用脚本 `smoke_e2e.py`、`isolation_check.sh`、`export_openapi.py`、`create_workshop.py`。设计文档同步至 v1.5（无架构变化，图无需改动） |
| v1.2 | 2026-09-11 | PROD-02 开工（分支 `prod-02-db-migration`）：**Stage 1 去掉 pgvector / rag_chunks / 向量化**（§1.1、PROD-02、PROD-06 改写；§4 新增"向量检索 / RAG"暂缓项与回头条件）。设计文档同步至 v1.4，架构图已同步 |
| v1.1 | 2026-09-11 | PROD-01 DONE：代码设计蓝图 v1.0 评审通过；M0 状态更新；§2.1 M0 改为"已完成"。设计文档同步至 v1.3（机制层表 `vehicle_devices` 等），架构图已同步 |
| **v1.0** | 2026-09-08 | **定稿**：D1–D9 全部拍板并并入（§0.1）；所有权挂 workshop、VIN 身份 / 车牌标签、同仓新目录 + 可迁出/不绑死约束与自动化检查、fastapi-users、procrastinate `jobs`、前端暂缓（M5 待定 · 外部）、唯一 vLLM、数据归属不变量入 DoD；M1 起交付 OpenAPI 契约；PROD-06 增加队列运维演练；§4 改为"暂缓事项与回头条件"（逐项触发条件 / 动作 / 状态）。设计文档同步至 v1.2，架构图已同步 |
