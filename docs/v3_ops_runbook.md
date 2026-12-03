# V3 运维手册

| 文档控制 | |
|---|---|
| 版本 | v0.21（2026-11-21 停机后新增 §12：自动拉起、外部告警、手动恢复顺序） |
| 日期 | 2026-11-22 |
| 作者 | Xiangzhu Yan |
| 适用 | PolyU 服务器 `ssh polyu-gpu`，仓库 `~/stf_ai_diagnosis_platform_v1`，V3 容器 `stf-v3-api` / `stf-v3-worker` / `stf-v3-frontend`，宿主机服务 `stf-v3-gpu-worker`，模型服务容器 `stf-vllm`（compose 项目 `stf_llm`） |

后续章节按里程碑追加：后端部署 / 回滚（PROD-04 已在 CLAUDE.md "V3 Deployment"）、备份与恢复（§7，PROD-15A）、前端根路径切换与回滚（§11；2026-11-09 已由维护者执行，第一轮验收见 issue #279）。

## 1. 队列（procrastinate）

V3 的任务队列就是 `stf_v3` 库里的几张表（`procrastinate_jobs` / `procrastinate_events` / `procrastinate_workers`）。两类工人：

| 工人 | 在哪 | 监听队列 | 干什么 |
|---|---|---|---|
| `stf-v3-worker` 容器 | Podman，`-p stf_v3` | `default`（并发 2） | 心跳、stalled 回收（每 2 分钟）、演练任务；将来诊断 |
| `stf-v3-gpu-worker` | 宿主机 systemd 用户服务，`~/venv-stf-v3` | `gpu`（并发 1） | 手册入库（MinerU → 索引 → 摘要 → 质量门）、宿主机心跳 |

所有操作用一个脚本：

```bash
bash stf_v3/scripts/queue_ops.sh status            # 1 查积压与卡点
bash stf_v3/scripts/queue_ops.sh failed            # 2 看死信及原因
bash stf_v3/scripts/queue_ops.sh retry <job_id>    # 3 手动重试一条
bash stf_v3/scripts/queue_ops.sh cancel <job_id>   #   取消排队中 / 中止运行中
bash stf_v3/scripts/queue_ops.sh drill             # 4 重启回收演练
```

### 1.1 查积压与卡点

`status` 打印三张表：每个队列各状态的任务数；正在跑 / 等待中的任务（最老在前，附等待时长）；在 `doing` 超过 30 分钟且工人心跳已停的任务（回收候选）。健康接口 `GET /v3/health` 也给出 `queue_backlog_by_queue`——`gpu` 队列有积压而 `gpu_worker.alive=false`，就是宿主机工人没在跑。

预期输出（2026-09-14 实测）：

```
 queue_name |  status   | count
 default    | succeeded |  2217
 gpu        | todo      |     1
 gpu        | doing     |     1
 gpu        | succeeded |     7
```

`gpu / doing 1` = 一本手册正在入库，正常。

### 1.2 看死信及原因

`failed` 列出 `status='failed'` 的任务及其最后一个事件，再列出 `manuals` 表里 `status='failed'` 的手册与 `error_message`（流水线写的原因，例如 `disk preflight refused`、`index gates failed: I1-coverage`、`MinerU timed out`）。

哪些失败**不会**自动重试（永久性）：找不到 MinerU（任务跑错了工人）、缺云端密钥、磁盘余量不足、源 PDF 丢失、质量门不过、被取消。哪些会（最多 3 次，间隔 60 s → 120 s）：MinerU 崩溃 / 超时、云端摘要网络错误、其他异常。重试时 MinerU 的产物与已生成的摘要从工作目录续用，不重跑显卡、不重花钱。

### 1.3 手动重试

`retry <job_id>` 调用队列库的重试把任务放回 `todo`；对手册任务，重试前先看 `failed` 里的原因——永久性原因（比如质量门）重试也会再失败，应该修文件再重新上传。

### 1.4 重启后任务回收（演练）

`drill` 做的事：投一个 60 秒的演练任务到 `default` 队列 → 8 秒后 `podman restart stf-v3-worker`（任务被杀在 `doing`）→ 容器工人重启后，周期任务 `jobs.recover_stalled` 每 2 分钟把"工人心跳停止超过 120 秒"的 `doing` 任务放回 `todo` → 任务被重新领取并完成。

2026-09-14 实测：

```
 deferred           | 12:11:29
 started            | 12:11:29
 scheduled          | 12:14:00   ← recover_stalled 回收
 deferred_for_retry | 12:14:00
 started            | 12:14:05
 succeeded          | 12:15:05
DRILL PASS: job re-picked after restart (attempts = 2)
```

宿主机工人同理：`kill -9` 正在入库的手册任务 → 2 分钟内被回收 → 从工作目录续跑（MinerU 产物已在，跳过显卡阶段）。**正常部署请不要在手册 `converting` 时重启宿主机工人**（会触发一次不必要的回收重跑）。

**排队锁冲突（2026-11-21 事故）**：被杀在 `doing` 的任务如果带排队锁（目前只有按需模型控制器 `llm.reconcile`），而同一把锁的下一趟已经在 `todo` 里等着，它就放不回 `todo`。修复前，`jobs.recover_stalled` 每 2 分钟报一次唯一约束冲突，控制器永久卡住（`/v3/health` 的 `controller_seen_s` 一直增长，新诊断会一直等模型），只能人工结束那个任务。现在回收时把它结束为 `aborted`（等着的那一趟做的是同一件事），日志 `queue.stalled_job_superseded`；每个任务单独处理，某个任务回收失败不再连累其他任务和工人清理，失败的那一轮照常报错，日志 `queue.stalled_job_unrecovered`。

### 1.5 连接预算与上限（FM-25；PROD-15A FM-45）

Postgres `max_connections = 100`，V1/V2 与 V3 共用。2026-09-14 实测占用：系统 5、V1 库 1、V3 库 16。

**V3 运行账号 `stf_v3_app` 最多 50 条连接**（`stf_v3/scripts/sql/ops_roles.sql`，由 `db_roles.sh` 设置）：V3 泄漏或压力再大也挤不掉 V1/V2。算式 = 各连接池的最大值之和 + 余量：每个进程的数据库池 5 + 溢出 5（`STF_V3_DB_MAX_OVERFLOW`）+ 队列连接 4 = 14，API 和容器工人各 14，宿主机 GPU 工人再加手册入库的 1 条 = 15，合计 43，留 7 条给在容器里跑的运维脚本。`/v3/health` 的 `db_connections` 显示 V3 当前连接数 / 上限，以及整个实例的连接数 / `max_connections`。

- 新增工人、提高并发或改池大小时，按上面算式重算，并改 `ops_roles.sql` 里的数字后重跑 `bash stf_v3/scripts/db_roles.sh`。
- 演练（一次性容器，不碰生产）：`bash stf_v3/scripts/conn_limit_drill.sh`——模拟 V3 账号压到上限，多开一条被拒，模拟 V1/V2 的账号照常连、照常写。
- 生产上核一次（没有诊断在跑时）：`bash stf_v3/scripts/conn_limit_drill.sh --live`——对 `stf_v3_app` 多开一条，必须被拒（3 秒后自动全部关闭）。
- **回退**（上限误伤正常业务时）：`podman exec stf-postgres psql -U <超级用户> -d postgres -c "ALTER ROLE stf_v3_app CONNECTION LIMIT -1"`。

### 1.6 宿主机 GPU 工人

```bash
systemctl --user status stf-v3-gpu-worker            # 状态
journalctl --user -u stf-v3-gpu-worker -n 50         # 日志
systemctl --user restart stf-v3-gpu-worker           # 部署后必做（不要在 converting 时做）
bash stf_v3/gpu_worker/install.sh --check            # 12 项自检（版本、PyMuPDF 版本、MinerU、密钥、linger、卷读写）
bash stf_v3/gpu_worker/install.sh                    # 首次安装 / 升级环境（单元文件或 [gpu] 依赖版本变了都要跑；--check 会核对 PyMuPDF 版本）
```

它的存活与代码版本由 `/v3/health` 的 `gpu_worker` 字段和 `deploy_check.sh` 第 7 项判断（心跳文件 `.gpu_worker_status.json` 在手册卷根目录，入库期间由任务内的 ticker 线程每 30 秒刷新）。密钥单一来源：服务器 `infra/.env`（模式 600），systemd 单元通过 `EnvironmentFile` 读取，文件里没有任何字面量密钥。

### 1.7 磁盘（FM-13）

手册入库开始前检查手册卷所在盘余量，低于 `STF_V3_MANUAL_MIN_FREE_GB`（默认 30）直接标失败不开工；失败后工作目录清理；`deploy_check.sh` 第 8 项与 `/v3/health.disk_free_gb` 报水位。这块盘与 V1/V2 的 Postgres 共用——盘满会让旧系统一起停写。

**存储巡检**（PROD-15A，`stf_v3/scripts/storage_report.sh`，部署检查最后自动跑，只报数、只警告）：各 V3 卷、日志目录、备份目录、存档目录的大小；某个卷的**创建时间变了**（被清理后重建，旧数据已丢——从备份恢复）；目录权限不是 700。卷的创建时间记在 `~/.config/stf/volume_created.tsv`。转换失败的手册工作目录（`~/stf_v3_manual_builds/<手册编号>`）由 GPU 工人每天 04:40（香港时间）清理：只删「永久失败或已入库、7 天没动」和「手册已删、目录 7 天没动」的；排队、转换中、等重试、有待跑任务的一律不动；与手册转换共用锁 `gpu-ingest`，转换进行时不会跑。

## 2. 设备接入（Jetson 上传器，PROD-07）

设备侧手册：`docs/v3_device_install.md`（给装设备的人）。服务器侧我们能做的事：

### 2.1 建车队 / 车档 / 发 token（首次或加车）

```bash
cd ~/stf_ai_diagnosis_platform_v1/stf_v3
set -a && . ../infra/.env && set +a
STF_V3_DATABASE_URL="$STF_V3_APP_DATABASE_URL" ~/venv-stf-v3/bin/python scripts/onboard_first_workshop.py \
  --workshop "PolyU STF 实验车队" --manager-codes 1 --technician-codes 1 \
  --vehicle "Toyota|Hiace|<车牌>|Hiace" --vehicle "Toyota|Corolla||Corolla" \
  --env-out-dir ~/stf_v3_tokens
```

VIN 在隐藏提示里输两遍（`ssh -t` 才有 TTY），不打印、不进任何文件；每台车得到一个 600 权限的 env 文件（token 只在文件里），按车交付。重跑安全：车队按名字、车档按 VIN 复用，只新发邀请码和 token。加车也用它（`--manager-codes 0 --technician-codes 0`）。

### 2.2 看设备被拒收了什么（FM-19）

```bash
podman logs --since 7d stf-v3-api 2>&1 | grep '"ingest.rejected"' | tail -20
```

每条含 `reason`（`vin_mismatch` / `unsupported_format` / `file_too_large`）、`device_id`、`filename`、`size_bytes`、`first_line`。`first_line` 不是 `# OBD Maximum Data Log`（真机记录脚本的格式，PROD-07 D3）/ `OBD Data Log` / `# Yamaha Dual` 说明设备固件换了格式；`vin_mismatch` 多半是配置文件装错车。车档"最近活跃"在拒收时也会刷新（FM-29）——判断入库要看 `GET /v3/vehicles/{id}/logs`。

### 2.3 吊销 / 重发 token（换车、泄露）

manager 在 API 上 `DELETE /v3/devices/{id}`（立即失效；设备端会得到 401，文件留在待传目录），再 `POST /v3/vehicles/{id}/devices` 发新 token，把新 env 文件交给装设备的人。

### 2.4 真机补录（FM-25）

截止日在开发计划 §4；补录通过后在 PROD-07 条目加一行"真机验收通过 <日期>"。

## 3. 诊断运行时（PROD-08）

诊断接口要到 PROD-11 才有；现在服务器上"跑一次诊断"只有一条路：真跑脚本。

### 3.1 跑一次诊断（等价验证 / 换模型对照）

```
cd ~/stf_ai_diagnosis_platform_v1
podman exec stf-v3-api python scripts/diagnose_once.py \
  --vehicle-id <车档 UUID> --log-id <日志 UUID> --out-dir /tmp/runs [--locale zh-TW] [--wall-clock-s 1800] [--model-wait-s 600]
podman exec stf-v3-api python scripts/diagnose_once.py --vehicle-id … --log-id … --out-dir /tmp/runs --cloud   # 云端对照（§4.5）
podman cp stf-v3-api:/tmp/runs ~/prod09_runs/     # 报告 .report.md / .report.json / 事件 .events.jsonl / 消息 .messages.json
```

- 脚本先预检：模型端点 `GET /models` 必须列出配置的模型名——本机端点最多等 `--model-wait-s`（默认 600 s，vLLM 冷启动约 5 分钟）再放弃，云端只查一次、不预热；预检失败退出码 4，跑完退出码 0，被闸门截断或报告标为部分 2，模型错误 3，超过脚本总时限 5。落文件名以 `_local` / `_cloud` 结尾。
- 事件逐条打印：`tool_call / tool_result` 带工具名、耗时、结果长度；`(in <id>)` 表示子代理内部的事件；`reasoning` 是模型思考——vLLM 档（默认）关了思考，这类事件应为 0，末行 `thinking_chars=0`；只有回退到 Ollama 的 qwen3.5 才会有。`session_start` 与报告的 `model_source` 写明 `local|cloud 档名 @主机`。
- 输出目录永远不能是日志卷或手册卷（脚本会拒绝）；文件名只含时间与日志编号前 8 位，不含 VIN；报告正文可能含 VIN，**不要把报告文件拷出服务器贴进 PR / issue**。
- 耗时：vLLM + Qwen3.6-27B 一轮见 §4.6 的实测表；Ollama qwen3.5 回退档一轮 5–40 分钟。默认墙钟随档：vLLM 15 分钟、Ollama 20 分钟（`STF_V3_AGENT_WALL_CLOCK_S` 显式设置则以设置为准）。
- 总 token 上限：vLLM 档（及经 OpenRouter 的同款 Qwen）200 万（PROD-11 由 100 万调高：一键诊断真实路试日志实测 87–102 万，每次请求都重发上下文）。撞上墙钟或用量上限后，主 Agent 再得一轮**不带工具**的收尾（最多 7 分钟，`STF_V3_AGENT_WRAPUP_S`，0 = 关；显卡被别人抢算力时单路只有约 16 token/秒，一份四千字报告要 3–5 分钟），按已查到的证据写报告；报告仍标"部分"，局限一栏写明是哪道上限。

### 3.2 配置项（全在 `infra/.env`，前缀 `STF_V3_`）

| 变量 | 默认 | 说明 |
|---|---|---|
| `LLM_BASE_URL` / `LLM_MODEL` / `LLM_API_KEY` | `http://127.0.0.1:8010/v1` / `Qwen/Qwen3.6-27B-FP8` / `none` | 唯一模型来源（OpenAI 兼容口）= §4 的 vLLM；`LLM_MODEL` 必须与 vLLM 的 `--served-model-name` 逐字相同。回退 Ollama：`http://127.0.0.1:11434/v1` / `qwen3.5:27b-q8_0` / `ollama`（§4.4） |
| `LLM_PROFILE` | auto | 适配档：`auto` 按地址 + 模型名选（qwen + vLLM → `qwen-vllm`：每请求 `enable_thinking=false`、思考不回灌、工具不加严格模式；qwen + Ollama 端口或带 `:` 标签 → `qwen-ollama`；qwen + OpenRouter → `qwen-openrouter`：`reasoning.enabled=false`、预算同 `qwen-vllm`、可用 `CLOUD_LLM_PROVIDER` 固定托管方；其余云端 → `generic`）；也可显式指定其一 |
| `LLM_MAX_TOKENS` / `LLM_TEMPERATURE` / `LLM_REQUEST_TIMEOUT_S` | 档默认（8192 / 0.3 / vLLM 180 s · Ollama 300 s） | 单次请求参数；不设即取档默认 |
| `LLM_ALLOW_CLOUD` | false | 非本机地址一律拒绝启动，除非显式打开；打开后提示词里 VIN 自动换成 `V-xxxxxxxx` 假名 |
| `CLOUD_LLM_ENABLED/BASE_URL/MODEL/API_KEY` | 关 / OpenRouter / `deepseek/deepseek-v3.2` / 空 | 云端对照口，只由真跑脚本 `--cloud` 进入；`API_KEY` 为空时用手册摘要那把密钥（`STF_V3_OPENROUTER_API_KEY`，别名 `OPENROUTER_API_KEY`；§4.5） |
| `AGENT_WALL_CLOCK_S / AGENT_REQUEST_LIMIT / AGENT_TOOL_CALLS_LIMIT / AGENT_TOTAL_TOKENS_LIMIT` | 档默认：vLLM 900 / 60 / 100 / 1000000；Ollama 1200 / 80 / 120 / 600000；云端 900 / 80 / 120 / 600000 | 主 Agent 四道闸门；触发即以"部分报告"收尾；显式设置覆盖档默认 |
| `SUBAGENT_WALL_CLOCK_S / SUBAGENT_REQUEST_LIMIT` | 档默认：vLLM 180 / 12；Ollama、云端 240 / 12 | 子代理闸门；超预算返回带 `[delegation …]` 前缀的部分结果 |
| `TOOL_RESULT_MAX_TOKENS / COMPACT_THRESHOLD_TOKENS` | 2000 / 60000 | 单条工具结果截断；对话压缩阈值（中日韩字符按 1 token 估） |
| `MANUAL_IMAGES_ENABLED` | false | 手册图片是否进模型（本地模型确认支持图片前保持关） |
| `DEFAULT_LOCALE` | zh-TW | 未指定语言时的报告语言 |

### 3.3 出了问题看什么

- 容器日志里每个事件一行 `agent.event`（类型、序号、工具、耗时、长度，**不含正文与 VIN**），每次工具调用一行 `agent.tool`，每轮结束一行 `agent.run_done`（`stopped_reason`：complete / timeout / budget / cancelled / error）。
- `stopped_reason=error` 且 `error=` 以 `ModelHTTPError` / `ConnectError` 开头 → 模型服务问题：`bash infra/vllm_ctl.sh status`（§4.7）。
- 报告 `partial=true` 但 `stopped_reason=complete` → 报告落文前的残留检查命中：`limitations` 里有"tool-call markup reached the report unparsed"= vLLM 的工具调用解析器没认出模型输出（FM-41）；`filter_hits>0` = 剥掉了带标签的思考块（FM-1）。两者都说明档位或模型出了偏差，查 `session_start.profile`。
- 报告里出现 `NO_SOURCE` 的引用 = 正文提到但这一轮没读过的章节 / 没在日志里出现的故障码，是模型幻觉的标记，不是运行时错误。
- 同参数重复调用工具在事件里标 `repeated=true`（结果从记忆化缓存返回）；很多 repeated 通常意味着模型在打转，配合 `context_compact` 事件看上下文是否已压缩。

## 4. 模型服务（vLLM）

> **按需拉起，不常驻（2026-09-24 用户决定；开始稳定对外服务或硬件升级时再议，见开发计划 §4）。** 2026-09-23 vLLM 被停机、GPU 让给其他团队的训练（共享服务器）。现在的做法是评测 / 验证时才开（`vllm_ctl.sh start` + `wait`，冷启动约 10 分钟），用完 `vllm_ctl.sh stop`。vLLM 停着时部署核验第 9 项会 FAIL：部署时用 `LLM_CHECK=skip LLM_CHECK_REASON="vLLM 按需启动，当前停机" bash stf_v3/scripts/deploy_check.sh`。启动前先 `nvidia-smi` 确认两张卡空闲（共享服务器：其他团队的训练任务每卡约 21 GB，占着时 vLLM 起不来，也不要去抢）。不装开机自启单元。

V1/V2/V3 唯一的本地模型来源（设计文档 D7，PROD-09 D1）：`Qwen/Qwen3.6-27B-FP8` 由 vLLM 0.24 提供（按需拉起），两张卡并用，思考在服务端关闭。部署文件 `infra/docker-compose.vllm.yml`，**只通过** `infra/vllm_ctl.sh` 启停（项目名固定 `stf_llm` → 自己的 pod `pod_stf_llm`，不进 V1/V2 的 `pod_infra`、不进 V3 的 `pod_stf_v3`）。V3 只通过配置指向它（§3.2）。

### 4.1 启停与启动顺序

```
bash infra/vllm_ctl.sh start          # 起容器；冷启动约 10 分钟（2026-09-19 实测 599 s：权重来自本地卷 vllm_hf_cache，不联网）
bash infra/vllm_ctl.sh wait           # 轮询 /v1/models 直到列出模型（默认最多 1200 s），超时打印显卡占用 + 末 30 行日志
bash infra/vllm_ctl.sh status         # 容器状态 / 健康 / pod / 已服务模型 / 两卡显存
bash infra/vllm_ctl.sh stop           # 先存退出状态 + 日志到 ~/stf_v3_logs/vllm/，再停容器、释放两张卡
bash infra/vllm_ctl.sh logs 200
bash infra/vllm_ctl.sh install-unit   # 开机自启单元 stf-llm.service —— 按需策略下【不安装】；只有决定常驻时才用
```

**服务器重启后的启动顺序**（FM-21；按需策略）：① `systemctl --user restart stf-v3-gpu-worker`；② V3 容器 `podman-compose -p stf_v3 … up -d stf-v3-api stf-v3-worker stf-v3-frontend`；③ `LLM_CHECK=skip LLM_CHECK_REASON="vLLM 按需" bash stf_v3/scripts/deploy_check.sh`。vLLM **不随重启自起**：有诊断在等模型时由按需控制器自动拉起（§6.2），评测 / 验证时按上面的步骤手动拉起。V3 容器在 vLLM 停着时照常运行，诊断会在过程里显示"等待模型"。

**vLLM 不参与 V3 部署核验的"30 分钟内新建"检查**（FM-39）：V3 每次部署不需要重启 vLLM；核验第 9 项只看它在线、服务的是配置里的模型、能真的生成一句。

### 4.2 显存分配（D2）

两张 RTX 6000 Ada 各 46 GB；vLLM `--gpu-memory-utilization 0.80`（bake-off 用 0.90），每张卡留约 9 GB 给宿主机 GPU worker 的手册转换（MinerU，固定用第二张卡）。验收实测（T-11，2026-09-19）：vLLM 常驻（两卡各 36.8 GB）时用 GPU worker 同一个 MinerU 二进制在 GPU 1 转换库里最大的一本手册（34.6 MB，1736 页）并同时跑一次完整诊断：转换成功（2630 s），诊断 98 s 完成；GPU 1 峰值 **44.2 GB / 46 GB**（余量只剩 1.9 GB），GPU 0 不变。结论：D2 的 0.80 刚好够，**更大的手册可能装不下**——若某本手册转换在这个余量下失败（日志里 CUDA out of memory）：先 `vllm_ctl.sh stop` → 转完 → `start`（运维动作，不改配置），或把 `VLLM_GPU_MEMORY_UTILIZATION` 降到 0.75。

### 4.3 仓库配方 vs bake-off 配方（FM-10）

| 参数 | 2026-08-01 bake-off（PR #236） | 仓库 `docker-compose.vllm.yml` |
|---|---|---|
| 镜像 | vllm/vllm-openai:v0.24.0-ubuntu2404 | 同 |
| 模型 / 对外名 | Qwen/Qwen3.6-27B-FP8 | 同（`VLLM_MODEL` 可覆盖；必须与 `STF_V3_LLM_MODEL` 相同） |
| 张量并行 / 上下文 | 2 / 98304 | 同 |
| 显存占比 | 0.90 | **0.80**（D2） |
| 思考 | `--reasoning-parser qwen3` + 模板默认 `enable_thinking=false` | 同；V3 每次请求再显式带 `enable_thinking=false`（双保险） |
| 工具调用 | `--tool-call-parser qwen3_xml --enable-auto-tool-choice` | 同 |
| 前缀缓存 / 投机解码 | 开 / MTP 1 token | 同 |
| 权重来源 | HF 缓存卷 | 同 + `HF_HUB_OFFLINE=1`（不联网） |
| 端口 | 127.0.0.1:8010 | 同 |
| 健康检查 / 重启 | 无 | `/health`，起始宽限 900 s；`on-failure:10`（有上限，FM-37） |

### 4.4 回退到 Ollama（FM-9 / FM-38）与切回

回退只改配置、不改代码（qwen3.5 权重仍在 Ollama 卷里，`ollama list` 可见）：

```
bash infra/vllm_ctl.sh stop                         # 先释放显存：两者不能同时驻留（qwen3.5 常驻 57 GB）
# infra/.env 加三行：STF_V3_LLM_BASE_URL=http://127.0.0.1:11434/v1  STF_V3_LLM_MODEL=qwen3.5:27b-q8_0  STF_V3_LLM_API_KEY=ollama
cd infra && ~/.local/bin/podman-compose -p stf_v3 -f docker-compose.v3.yml -f docker-compose.v3.polyu.yml down && ~/.local/bin/podman-compose -p stf_v3 -f docker-compose.v3.yml -f docker-compose.v3.polyu.yml up -d stf-v3-api stf-v3-worker stf-v3-frontend && cd ..
bash stf_v3/scripts/deploy_check.sh --max-age-min 5  # 第 9 项会对 Ollama 做同样的三步检查；档自动变为 qwen-ollama（预算回到 20 分钟）
```

**切回 vLLM**：`podman exec stf-ollama ollama stop qwen3.5:27b-q8_0`（卸载常驻模型；`ollama ps` 应为空）→ 删掉 `.env` 里那三行 → `vllm_ctl.sh start && vllm_ctl.sh wait` → V3 容器 `down` + `up` → `deploy_check.sh`。

### 4.5 云端对照（D3）

云端**只作对比**，永远不是产品路径：部署核验第 9 项在 `STF_V3_LLM_BASE_URL` 不是本机时直接 FAIL（FM-33）。进入云端只有一条路：`diagnose_once.py --cloud`，用 `STF_V3_CLOUD_LLM_*`（默认 OpenRouter + `deepseek/deepseek-v3.2`；换 `anthropic/claude-sonnet-4.6` 只改 `STF_V3_CLOUD_LLM_MODEL`），密钥为空时复用手册摘要那把 `STF_V3_OPENROUTER_API_KEY`（别名 `OPENROUTER_API_KEY`）。

**允许出境的字段**（FM-13，人工审过一份云端消息文件后固定）：车辆品牌与型号、**VIN 假名 `V-xxxxxxxx`**、车牌与昵称（车档标签，非身份）、日志的时间范围与格式、工具返回的**文本摘要**（信号统计 / 窗口抽样 / 故障码 / 手册章节文本）、系统与用户提示词。**不出境**：原始 VIN、原始日志文件、手册图片、密钥（事件 / 报告 / 消息三个落文件里也没有密钥，事件里只有 `model_source` 标签）。云端两轮的落文件留在服务器 `~/prod09_runs`（含日志摘要），不进 PR。

### 4.6 实测（PROD-09 验收，2026-09-19）

同一份 Hiace 日志（带 P00AF，4680 行）+ 同一道 golden 手册问题，2026-09-19：

| 路径 | 诊断耗时 | 请求 | 工具调用 | token | 报告 | golden 问答 |
|---|---|---|---|---|---|---|
| 本地 Qwen3.6-27B-FP8 / vLLM（qwen-vllm 档） | 97 s | 22 | 34 | 31.8 万 | 2273 字，1 引用，reasoning 事件 0 | 18 s / 8 工具（首跑以规划文字收尾 → 已加补问） |
| 云端 deepseek-v3.2（默认对照） | 66 s | 19 | 18 | 15.3 万 | 1788 字，1 引用 | 33 s / 9 工具 / 2 引用 |
| 云端 kimi-k2.5（D3 第二模型，claude-sonnet 地区受限） | 45 s | 5 | 10 | 4.3 万（另有 6.8k 字思考，未回灌） | 2060 字，1 引用 | 160 s / 8 工具 / 1 引用 |
| PROD-08 对照：Ollama qwen3.5（思考关不掉） | 309 s | 6 | 12 | 8.6 万 | 2962 字 | — |

冷启动 599 s；T-11 显存：vLLM 两卡各 36.8 GB，MinerU 转 1736 页手册时 GPU 1 峰值 44.2 GB（余量 1.9 GB）。回退演练（T-12）：停 vLLM → 测试容器只改三个环境变量指向 Ollama qwen3.5 → 一轮完整（57 s / 2 请求 / 3 工具，档自动为 qwen-ollama、墙钟回到 1200 s、thinking_chars 1286 但报告无标签）→ `ollama stop` 卸载（ollama ps 空）→ vLLM 重启 528 s 就绪 → 再跑一轮完整（34 s / 8 请求 / 11 工具，qwen-vllm 档，thinking 0）；全程零代码改动（git status 无修改文件）。

### 4.7 出了问题看什么（FM-4 / FM-22 / FM-35 / FM-37）

- **起不来 / `wait` 超时**：`vllm_ctl.sh status` 看两卡占用——若某张卡已被占 > 8 GB（Ollama 常驻模型？别的租户？）vLLM 分不到 0.80 就退出并按 `on-failure:10` 重试；`nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv` 看谁占着；Ollama 的话 `podman exec stf-ollama ollama stop <模型>`。
- **健康是 healthy 但请求永不返回**（两卡通信死锁）：`deploy_check.sh` 第 9 项 30 s 内真生成一句，失败即报；`vllm_ctl.sh stop && start`。
- **404 model not found**：`STF_V3_LLM_MODEL` 与 vLLM `--served-model-name` 不一致；核验第 9 项会列出实际服务的名字。
- **报告里有思考文本 / 工具调用 XML**：`session_start.profile` 不是 `qwen-vllm`（模型名没对上 → 落到 generic）；显式设 `STF_V3_LLM_PROFILE=qwen-vllm`。
- **跳过第 9 项**（离线演练等）：`LLM_CHECK=skip LLM_CHECK_REASON="…" bash stf_v3/scripts/deploy_check.sh`——输出里会有一行 `SKIP  model service` 带理由，默认从不跳过（FM-20）。
- **启动中途退出**（控制器记 `vLLM exited while starting`，等待中的诊断最后报 `model_unavailable`）：`ls -t ~/stf_v3_logs/vllm/ | head -3` 看最新一份——开头是退出码、是否 OOM、重启次数和停机时的显卡占用，后面是末 3000 行容器日志。`down` 会删掉容器连同日志，所以 `stop`（手动或控制器）都先存一份（仅本人可读，留最新 20 份，issue #285）。
- 重启计数：`podman inspect -f '{{.RestartCount}}' stf-vllm`；日志 `vllm_ctl.sh logs 200`。

## 5. Golden 评测（PROD-10）

同一把尺子：30 道 MWS-150-A 手册题 + 15 道 Yamaha 路试日志题，打分器与判卷（OpenRouter `z-ai/glm-5.1`）从 V2 逐字复制。门槛与基线在 `stf_v3/evals/thresholds.yaml`，成绩单在 `docs/evals/`。

### 5.1 什么时候必须跑

- PR 动了**受管路径**（`thresholds.yaml` 的 `managed_paths`：诊断运行时与工具、手册索引读取、日志读取、评测器与数据、settings、依赖锁、vLLM 部署文件）→ CI `eval-gate` 要求本 PR 新增一份**新鲜**且过线的成绩单：评测提交号在分支历史里，且其后没再改受管路径。
- 门槛：**均值**——本 PR 这条 lane 最新两份里有一份 ≥ 基线 − 该 lane 的容差（手册 0.03，OBD 0.06——15 题波动大，同一代码三遍相差 0.053）且不缺题；**塌方线**（#253，2026-09-27 起）——基线 ≥ 0.6 的题，在本 PR 所有可比的成绩单里有**两份**都跌破 0.4，或**一份里有 3 道**跌破，才判失败；只交了一份且有题跌破时判「未通过：待确认」，再跑一次、那几道题不再跌破就过（偶然失手不再需要豁免）。门槛输出会列出每道失手题在其他成绩单里的分数。成绩单旁的争用记录只产生警告（别人 / 本账号 V3 之外的进程每卡 > 2 GB 或算力 > 20%、Ollama 驻留、vLLM 抢占），不改判定，警告也出现在 PR 的检查摘要里。
- 当前基线（2026-09-24，`thresholds.yaml`）：手册 0.878（验收线 0.831）、OBD 0.885（验收线 0.884：V3 首次实测，开发计划原写的 0.938 是旧模型 qwen3.5 在 V2 上的数字）。
- 只算：本地模型、思考关、用途 `gate` / `baseline`、完整、有效、同一判卷模型、生产预算（倍数 1）。云端 / 开思考 / 校准 / 演示成绩单永远不算。
- 看起来受管但其实无关的 PR：由**用户**加 `eval-exempt` 标签，CI 打印"已豁免"。

### 5.2 怎么跑

```
cd ~/stf_ai_diagnosis_platform_v1 && git checkout <branch> && git pull
nvidia-smi --query-gpu=index,memory.used --format=csv   # 别人每张卡 < 6 GB 才启动（共享服务器，2026-09-27 用户决定）
bash infra/vllm_ctl.sh start && bash infra/vllm_ctl.sh wait   # 冷启动约 10 分钟
cd infra && GIT_COMMIT=$(git rev-parse HEAD) ~/.local/bin/podman-compose -p stf_v3 -f docker-compose.v3.yml -f docker-compose.v3.polyu.yml build && cd ..
bash stf_v3/scripts/run_golden_eval.sh --purpose gate            # 两条 lane，六路并发
tail -f ~/stf_v3_evals/<容器名>/run.log                           # 断开 SSH 不影响
cat ~/stf_v3_evals/<容器名>/exit_code                             # 0 有效 · 2 跑完但无效 · 4 拒跑 · 6 看门狗
bash infra/vllm_ctl.sh stop                                       # 评测完停机，把 GPU 还给别人
```

**评测只用只读数据库账号**（PROD-15A FM-12 / FM-15）：评测容器只拿到 `stf_v3_eval` 的连接信息（只能读手册目录一张表、事务只读、最多 10 条连接），不拿运行账号或属主账号的。启动前脚本核对身份，不是 `stf_v3_eval on` 就拒跑，身份写进 `preflight.txt`。第一次使用前：`bash stf_v3/scripts/db_roles.sh --init-eval-password`（生成口令写进 `infra/.env` 的 `STF_V3_EVAL_DB_PASSWORD` / `STF_V3_EVAL_DATABASE_URL`，屏幕上只出现变量名）。以后评测若要读别的表，先改 `ops_roles.sql` 的授权——CI 用只读账号跑一遍评测的全部查询，缺权限会在 CI 先红。

**显卡被占时的同模型预检**（PROD-10 D5 后续）：`--cloud --cloud-model qwen/qwen3.6-27b --cloud-provider DeepInfra --purpose comparison --lanes obd`——同一 Qwen3.6-27B（FP8 托管）经 OpenRouter，关思考、预算同本地；只作参考，成绩单记为云端，**永不计入门槛**，合并仍须本地门槛评测。

常用参数：`--lanes manual|obd`、`--ids lookup-001,cross-003`（按题号结尾匹配；两条 lane 同名时两边都跑）、`--thinking on --budget-scale 2`（开思考对照）、`--cloud`（deepseek 对照，不做预热、VIN 用假名）、`--purpose calibration --budget-scale 2`（预算校准）、`--wait`（等跑完再返回）。输出目录：`<base>.json`（完整）、`.slim.json`（精简，门槛 PR 入库用）、`.md`（摘要）、`.progress.jsonl`、`run.log`、`preflight.txt`。

前置检查会拒跑（退出码 4）：工作树有未提交改动；镜像提交号 ≠ HEAD（先重建镜像）；已有一轮在跑；某张卡 > 43 GB（vLLM 36.9 GB + 别人 6 GB 以上；Ollama / MinerU / 其他租户占着）；Ollama 驻留了模型；vLLM 正在处理请求；V3 与 V2 的手册副本哈希不同（打印 DIFFERENT）；容器内分词器、模型端点或判卷模型不可用。

入库：把输出目录里的 `.json` 或 `.slim.json`、`.md`，以及 **`<同名>.contention.json`（显卡争用记录，#253：启动脚本另起一个宿主机采样服务跟着评测容器，结束时写出）** 一起拷到本地 `docs/evals/` 提交；缺记录时门槛会警告。**基线与对照轮入库完整版，门槛 PR 入库精简版**（完整版约 1 MB）。

### 5.3 多久、多少钱

45 题六路并发实测约 15.5 分钟（开思考、预算 ×2 约 25 分钟；云端 deepseek 约 9 分钟）；vLLM 冷启动另加约 10 分钟。判卷一轮约 45 次调用、几美分；2026-09-23 ~ 24 九次评测（含云端对照）判卷 + 云端合计约 3.1 美元。评测期间 vLLM 被占满，线上诊断会变慢。判卷模型 glm-5.1 会先推理再作答，命令行已把判卷输出上限设为 8192（照抄 V2 的 2048 会让长题判卷返回空）；分词器 `cl100k_base` 已烘进镜像，拿不到时评测拒跑。

### 5.4 分数掉了先看哪

1. 摘要"失败的题"：判卷失败 → `podman run … python -m stf_v3.evals regrade --scorecard <x.json>` 只重判失败题（不重跑模型）；`run_error` = 子代理报错（端点 / 工具异常），先查 vLLM。
2. "耗时与预算"：被预算截断的题数突增 → 预算或 vLLM 抢占（`preflight.txt` 的前后抢占计数）。
3. "逐题"差值表：集中在一类题（依赖图 / 跨章节）还是全面下降；与 V2 参考比。
4. 配置快照：判卷模型、vLLM 版本、手册库哈希与基线不同 → CI 打印 WARN，基线可能过时（走 5.6）。

### 5.5 评测期间不要做

不启动 V1/V2（Ollama 与 vLLM 抢显存）；不上传手册（MinerU 与六路并发抢第二张卡）；不重启 vLLM。重新部署 V3（api / worker 停了再起）没关系，评测容器不受影响。

### 5.6 基线重置

模型、判卷、vLLM 版本或手册库本身换了，分数整体平移：开一个**只改** `thresholds.yaml` + 新增两份基线成绩单的 PR（`python -m stf_v3.evals accept --scorecards a.json b.json --lines manual_agent=0.831,obd_agent=0.884 --write-thresholds stf_v3/evals/thresholds.yaml`），由用户加 `baseline-reset` 标签。同一 PR 里再动受管代码 CI 会红。

## 6. 诊断任务与按需模型（PROD-11）

### 6.1 一次诊断怎么走

`POST /v3/vehicles/{id}/diagnose`（body `{obd_log_id}`）立刻回 202 + 会话编号；同一辆车已有排队中 / 进行中的诊断时回 200 + 原会话（`existing: true`）。容器 worker（队列 `default,diagnosis`，并发 2）**一次只跑一个诊断**（诊断任务共用锁 `diagnosis-model`），其余排队。过程看 `GET /v3/conversations/{id}/events`（默认 JSON 回放；`Accept: text/event-stream` 直播），报告看 `GET /v3/conversations/{id}/report`。

模型不在线时任务先等：每分钟写一条 `waiting` 事件，`reason` 说明在等什么（下表），自点击起最多 60 分钟（`STF_V3_DIAGNOSIS_MODEL_WAIT_S`），诊断自己的 15 分钟时限从模型就绪才开始算。

| `waiting.reason` | 意思 | 先看哪 |
|---|---|---|
| `queued` | 前面还有诊断 | `GET /v3/health` → `diagnosis` |
| `model_starting` | 控制器已拉起 vLLM，冷启动中（约 10–12 分钟） | `bash infra/vllm_ctl.sh status` |
| `gpu_busy` | 卡被其他团队（其他用户）占着，不抢 | `nvidia-smi`；`/v3/health` → `model_service.blocked_reason` / `blocked_by` |
| `gpu_busy_internal` | 卡被**本账号的其他项目**占着（如 Gemma 竞赛自己的 vLLM、别的容器）——对外说「服务器上的另一项内部任务」 | `/v3/health` → `blocked_by` 含 `same_account`；`journalctl … \| grep llm.blocked` 看是哪个容器 / 会话 |
| `gpu_old_model` | V1/V2 的 Ollama 驻留着模型 | `podman exec stf-ollama ollama ps`，需要时 `podman stop stf-ollama` |
| `gpu_project_task` | V3 自己的其他任务占着卡（非手册转换） | `/v3/health` → `blocked_by` |
| `manual_converting` | 我们自己在转手册（MinerU 占第二张卡） | `/v3/manuals` 里 `converting` 的那本 |
| `model_cooldown` | 刚才拉起失败，冷却 15 分钟后重试 | `journalctl --user -u stf-v3-gpu-worker -n 100 \| grep llm.` |
| `controller_unresponsive` | 宿主机控制器 3 分钟没心跳 | `systemctl --user status stf-v3-gpu-worker` |

结束状态：`done`（`report.partial` 为真表示时限 / 用量上限 / 模型错误提前结束）、`cancelled`、`error`（`error_code`：`model_unavailable` 等满 60 分钟、`model_start_failed`、`model_stopped` 控制器拉起的 vLLM 被外部停掉、`diagnosis_interrupted` worker 中途没了、`vehicle_deleted`、`log_unavailable`、`queue_unavailable`、`run_failed` 零产出、`internal_error`）。诊断**不自动重跑**：让用户重新点。

### 6.2 按需模型控制器

跑在宿主机 GPU worker 的 `llm` 队列（该 worker 现在是 `-q gpu,llm --concurrency 2`；手册转换靠锁 `gpu-ingest` 仍一次一本）。每分钟一次，诊断等模型时再按需加一次。它只会执行 `infra/vllm_ctl.sh start|stop`：

- **拉起**：有未结束的诊断、vLLM 没在跑、不在冷却期、两张卡上没有别人的显存（其他用户的进程、查不到主人的进程、**本账号在 V3 容器 / 宿主机 GPU worker 之外的进程**（#255：如 Gemma 竞赛自己的 vLLM、别的项目的容器）、我们的 MinerU / Ollama 都算占用——按进程的**账号 + 所在容器 / 服务**认，只有 `stf-vllm` 容器里的才算 V3 的 vLLM，从不看命令行；按**每张卡合计**判断：除我们 vLLM 外的显存加起来 ≥ `STF_V3_LLM_GPU_FREE_MIB` = 6000 MiB 即算忙——别人多个小进程也算；2026-09-27 用户决定由 2 GB 放宽到 6 GB：vLLM 占 46 GB 里的 36.9 GB，给对方留约 3 GB 余量，两边同时跑都会变慢）。拉起时的显存快照写进 `model_service_state.gpu_snapshot` 和日志 `llm.start`。
- **不重复拉起**：加载中只等；超过 25 分钟没就绪或进程退出 → 标失败、停掉、冷却 15 分钟（`STF_V3_LLM_START_COOLDOWN_S`），等待中的诊断立即以 `model_start_failed` 结束。
- **被外部停掉不硬拉**：控制器拉起、已就绪的 vLLM 不是控制器停的却没了（有人手动 `stop`、崩溃）→ 标失败（`failure_reason` = stopped externally）+ 冷却 15 分钟，等待中的诊断以 `model_stopped` 结束，不会每分钟重新拉起跟人对着干。
- **独立 scope**：`start` 经 `systemd-run --user --scope` 执行，vLLM 的 conmon 落在自己的 `stf-llm-start-*.scope` 里，不在 GPU worker 服务的 cgroup 中——部署后重启宿主机 worker 不会连带杀掉 vLLM（`STF_V3_LLM_CTL_SCOPE=false` 关掉）。
- **自动停机**：只停**控制器自己拉起**的那次，且空闲满 30 分钟（`STF_V3_LLM_IDLE_STOP_S`）、没有未结束诊断、没有评测锁（`~/stf_v3_evals/.lock`，且锁里写的评测容器仍在运行才算——评测脚本从不删锁文件）、vLLM 没有进行中的请求。**手动 `vllm_ctl.sh start` 拉起的不会被自动停**——用完自己 `stop`。
- 状态：`GET /v3/health` → `model_service`（`state`、`blocked_reason`、`started_by_us`、`controller_seen_s`、`idle_s`）。空闲超过 30 分钟仍 `ready` 且 `started_by_us: true` → 查 `journalctl` 里的 `llm.ctl`。
- 临时关掉自动拉起：`infra/.env` 加 `STF_V3_LLM_AUTOSTART=false`，重启宿主机 worker（诊断照样等，靠人工拉起）。

### 6.3 部署前检查（FM-34）

每次 `down`/`up` V3 容器或重启宿主机 worker **之前**：

```
bash stf_v3/scripts/predeploy_check.sh          # 有未结束诊断或手册转换中 → 拒绝（退出码 3）
ALLOW_INTERRUPT=1 bash stf_v3/scripts/predeploy_check.sh   # 确认要打断：未结束的诊断会以 diagnosis_interrupted 结束
```

宿主机 worker 的单元文件本 ticket 改过（队列与并发），部署后跑 `bash stf_v3/gpu_worker/install.sh`（重写单元 + reload）再 `systemctl --user restart stf-v3-gpu-worker`；之后每次部署照旧只需 restart。

### 6.4 卡住的会话

- 每 2 分钟的清扫任务会关掉：排队超过 5 分钟却没有任务编号的（`queue_unavailable`）、任务已结束或消失但会话没结束的（`diagnosis_interrupted`）。worker 心跳超过 2 分钟的诊断任务不重排，直接标失败并关掉会话。
- 判断"死没死"只看任务是否仍被活着的 worker 持有，不看跑了多久：等模型 60 分钟 + 诊断 15 分钟的正常会话不会被误关。
- `GET /v3/health` → `diagnosis.oldest_unfinished_s` 超过 80 分钟就有问题：`bash stf_v3/scripts/queue_ops.sh status` 看诊断任务状态。

### 6.5 回滚（FM-30）

**通用步骤**（回到某个旧提交 `<旧提交>`，例如上一次的 main；2026-09-28 按此从 PROD-15A ② 回滚到 main 再前滚，走通）：

```
cd ~/stf_ai_diagnosis_platform_v1
bash stf_v3/scripts/predeploy_check.sh                                   # 没有未结束的诊断 / 转换 / 备份
git diff --name-only <旧提交> HEAD -- stf_v3/alembic/versions             # 旧提交之后新增了哪些迁移
git ls-tree --name-only <旧提交> stf_v3/alembic/versions/ | grep '[.]py$' | sort | tail -1   # 旧提交里最新的迁移文件 → 文件名里的 revision 就是目标
# 有新增迁移时：先读它 downgrade() 的说明（有的按设计有损），再用【当前】镜像降级（旧镜像不认识新迁移）：
~/.local/bin/podman-compose --profile migrate -p stf_v3 -f infra/docker-compose.v3.yml -f infra/docker-compose.v3.polyu.yml run --rm stf-v3-migrate alembic downgrade <目标 revision>
git checkout <旧提交>
# 然后按 CLAUDE.md「Main deployment」：带 GIT_COMMIT 构建 → down + up → 重跑 gpu_worker/install.sh 并重启宿主机工人
# （单元文件可能不同）→ 单元文件变了再跑 ops/install_backup.sh → deploy_check.sh → isolation_check.sh compare
```

前滚 = 正常部署（迁移 `upgrade head` 会把降掉的补回来）。回滚期间备份定时器照常运行，用的是检出的那份 `backup.py`。

**特例：回滚到 PROD-11 之前的版本**前：① `predeploy_check.sh` 确认没有未结束诊断（或让它们结束）；② 清掉诊断队列里没开始的任务：`bash stf_v3/scripts/queue_ops.sh cancel <job_id>`（逐个）；③ 老代码不认识 `diagnosis` / `llm` 队列与新表，降级迁移 `alembic downgrade b2c3d4e5f6a7` 会**删除消息表的所有行**（新旧形状不兼容，按设计有损）；④ 宿主机 worker 按旧单元重装（`install.sh`）。

### 6.6 测试车队（D3：前端联调与 Swagger 评审）

真库里另建一个与真车队隔离的车队，邀请码写进只有自己可读的文件、不进聊天记录：

```
podman exec stf-v3-api python scripts/create_workshop.py --name "测试车队（前端联调）"     --manager-codes 1 --technician-codes 1 > ~/stf_v3_test_workshop_codes.txt && chmod 600 ~/stf_v3_test_workshop_codes.txt
```

学生注册后核对他只看得到测试车队（VIN 只显示后 4 位）：`podman exec stf-v3-api python scripts/visible_vehicles.py --username <学生的用户名>`。测试车用假 VIN（如 `1HGCM82633A123456`），日志用仓库里的 Yamaha 路试日志 `stf_v3/evals/fixtures/yamaha_road_test.csv`。

## 7. 数据库访问与备份恢复（PROD-15A）

### 7.1 共用数据库的访问规则（2026-09-27 起）

V1/V2 和 V3 在同一个 Postgres 容器 `stf-postgres` 里（不同库、不同账号）。2026-09-27 起：

- **本机 TCP 连接一律要密码**（`127.0.0.1` / `::1` 由 `trust` 改为 `scram-sha-256`）；原规则备份在容器数据目录 `pg_hba.conf.bak-20260927`。所有应用本来就带密码连接，未受影响。
- **只在本机监听**（`ALTER SYSTEM SET listen_addresses = 'localhost'`，写在数据目录的 `postgresql.auto.conf`），校园网连不到 5432。
- 运维与脚本走**容器内部通道**：`podman exec stf-postgres psql -U <超级用户>`（容器内 unix socket 仍免密，只有本账号能 `podman exec`）。带密码的连接一律经环境变量（`podman exec -e PGPASSWORD …`），**不写在命令参数里**（`ps` 对服务器上所有人可见）——`predeploy_check.sh`、`queue_ops.sh` 已按此改。
- 回退（只在确有程序因此连不上时）：`podman exec -u postgres stf-postgres sh -c 'cp -p "$PGDATA/pg_hba.conf.bak-20260927" "$PGDATA/pg_hba.conf"'` 然后 `SELECT pg_reload_conf();`；监听改回 `ALTER SYSTEM RESET listen_addresses;` + `podman restart stf-postgres`。

### 7.2 每天自动备份

宿主机定时服务 `stf-v3-backup.timer`（每天 03:30 香港时间，错过的开机补跑；失败 30 分钟后自动重试一次），不经过 V3 任务队列。每次：

1. 等数据库就绪；本地剩余空间低于 50 GB 就不写、记失败；
2. 用只读备份账号 `stf_v3_backup`（无密码，只能经 `podman exec` 使用）对 `stf_v3` 和 `stf_diagnosis` 各开**一个**快照：在快照里记下每张表的行数和 10 行抽样摘要，再导出同一快照；
3. 导出账号定义（不含口令）；**然后**打包存储卷（V3 原始日志、V3 手册库、V1/V2 原始日志、V1/V2 手册库、V1 录音）和 `infra/.env`；
4. 整包用 gpg AES256 加密（口令文件 `~/.config/stf/backup_passphrase`，600），解密核对与原包一致才算成功；
5. 本机 `~/stf_v3_backups/daily/`（700）一份；实验室共享盘 `/localnvme/stf_v3_backups/`（先确认是网络盘）一份，校验后再改名；缺的日子下次补传；
6. 保留：最近 14 份成功的 + 再往前每周一份共 8 周；最新一份成功备份永不删除；
7. 状态写到 `~/stf_v3_backups/status.json`，并写一份到 `stf_v3_backup_state` 卷给 `/v3/health` 的 `backup` 读；
8. **备份成功之后**才做维护（§7.5）：归档 180 天前已结束诊断的过程记录、清理 30 天前的队列流水。维护出错不影响备份本身的结果。

```
bash stf_v3/ops/install_backup.sh              # 首次安装 / 单元文件改动后：账号 + 目录 + 口令文件 + 定时器
bash stf_v3/ops/install_backup.sh --check      # 只检查
python3 stf_v3/scripts/backup.py status        # 最近一次结果（不含任何口令）
systemctl --user reset-failed stf-v3-backup.service && systemctl --user start stf-v3-backup.service   # 立刻跑一次；先 reset-failed：手动启动也计入「4 小时内最多 2 次」的重试限额，超了会被静默拒绝（部署前检查会拒绝在它运行时部署）
journalctl --user -u stf-v3-backup -n 30       # 这次跑的输出
```

**恢复钥匙托管（用户决定 2026-09-27）**：不靠任何人记住或自己保管口令（「自己存的一定会丢」）。钥匙文件 `STF_V3_备份恢复钥匙_backup-recovery-key_<日期>.txt` 由我们从服务器直接拷到用户电脑桌面、从不显示内容，用户放进自己的 **Google Drive**；文件第一行是钥匙，下面是用途与用法说明（gpg 只读第一行）。服务器系统盘坏了时靠「共享盘加密副本 + Google Drive 里这份钥匙文件」恢复；在 Google Drive 搜「STF 备份恢复钥匙」或「backup recovery key」。该文件只有项目负责人的 Google 账号能打开（钥匙从此与这个账号绑定，不靠任何人保管）；它的链接记在服务器 `~/stf_v3_backups/RECOVERY_KEY_LOCATION.txt`（600）和项目记忆里，**不写进公开仓库**。**以后若换钥匙**，新钥匙文件照同样方式托管，旧文件保留（旧备份只能用旧钥匙打开）。

**数据不走 `podman exec` 的输出流**（2026-09-28 实测：服务器上的 podman 3.4 会随机把经 exec 流出的大段数据截短——一份导出从 20 MB 变成 15 MB，而只读目录的核对照样通过）：导出、账号定义、恢复时的数据一律先在容器里写成文件，用 `podman cp` 进出并两边核对校验值；导出文件从头到尾读一遍（`pg_restore -f /dev/null`）才算完整。被截短的那份备份已改名为 `quarantine_truncated-dump_*`，不参与保留与恢复。

部署检查第 10 项：最近一次**成功**备份超过 36 小时判失败（看成功时间，不看有没有失败记录）；本地备份超过 50 GB、目录权限不是 700、异地副本过期只警告。

**本账号存储卷清单**（哪些备份）：

| 卷 / 文件 | 处理 |
|---|---|
| 两个数据库（`stf_v3`、`stf_diagnosis`）+ 账号定义 | 备份（按库导出，`infra_postgres_data` 卷本身不直接拷） |
| `stf_v3_obd_logs`、`infra_diagnostic_api_obd_logs` | 备份（原始日志，丢了找不回） |
| `stf_v3_manuals`、`infra_diagnostic_api_manuals` | 备份（每天完整一份） |
| `infra_diagnostic_api_audio` | 备份（V1 录音反馈） |
| `infra/.env` | 备份（只在加密包里） |
| `~/stf_v3_backups/archive/`（过程记录存档，§7.5） | 备份（随第二天的加密包；存档删掉的记录在当天备份里） |
| `vllm_hf_cache`、`infra_ollama_data`、`ollama_data` | 不备份：可重新下载 |
| `infra_diagnostic_api_logs`、`diagnostic_api_logs`、`stf_v3_logs`、`~/stf_v3_logs`、`stf_v3_backup_state` | 不备份：日志（留 30 天）/ 状态 |
| 匿名卷（其中一个约 3.1 GB，未被任何容器使用） | 不是 V3 的，不动 |

**禁止**：`podman volume prune`、`podman system prune --volumes`、`podman-compose down -v`——部署 `down` 期间所有卷都「没在用」，会被一起删掉（FM-8）。

### 7.3 恢复演练与整库恢复

演练在一个**一次性、无网络**的数据库容器 `stf-v3-restore-drill`（与 `stf-postgres` 同一镜像）里做，从不碰生产实例：

```
python3 stf_v3/scripts/backup.py drill                      # 用最新的本机备份
python3 stf_v3/scripts/backup.py drill --offsite --passphrase-file <托管的钥匙文件>   # 用共享盘副本 + 托管的钥匙（验收 T-9）
```

它会：解密 → 恢复账号定义与两个库 → 逐表比对行数和抽样摘要（与备份时同一快照里记下的清单比，不与此刻的真库比）→ 执行恢复收尾（`stf_v3/scripts/sql/restore_finalize.sql`：排队中的任务取消、进行中的任务标失败、模型控制器状态复位）→ 在演练库副本上演示「只找回一辆车的诊断」→ 删掉容器、它的数据卷和所有明文。输出一段 JSON，`ok: true` 才算通过；结果也记进 `status.json` 的 `last_drill`。每季度完整演练一次。

**整库恢复（真出事时）**：

1. 按备份清单（`manifest.json` 里的 `git_commit`、各库的 `alembic`）检出对应代码；
2. 停 V3：`podman-compose -p stf_v3 … down`、`systemctl --user stop stf-v3-gpu-worker`；V1/V2 同理；
3. 解密：`gpg --homedir ~/stf_v3_backups/.gnupg --batch --pinentry-mode loopback --passphrase-file <口令文件> -o bundle.tar -d <备份文件>`，`tar -xf bundle.tar`；
4. 需要时重建账号：`bash stf_v3/scripts/create_database.sh`（口令取自恢复出的 `infra.env`）+ `bash stf_v3/scripts/db_roles.sh`；
5. 按库恢复：`podman exec -i stf-postgres pg_restore -U <超级用户> -d <库> --clean --if-exists --exit-on-error < db_<库>.dump`；
6. **启动任何 V3 进程之前**执行收尾：`podman exec -i stf-postgres psql -U <超级用户> -d stf_v3 < stf_v3/scripts/sql/restore_finalize.sql`（首次启动后清扫任务会把被打断的诊断以 `diagnosis_interrupted` 关掉）；
7. 存储卷：`podman unshare tar -C <卷目录> -xzf vol_<卷>.tar.gz`；
8. 按部署流程启动，跑 `deploy_check.sh` 与 `isolation_check.sh compare`。

### 7.4 只找回一辆车 / 一次诊断

只恢复**诊断内容**（原始日志记录、会话、消息、报告、过程事件），**从不写回归属**（车队、成员、账号、车辆、设备凭证）；目标库里已有的行跳过；整个写入是一个事务。

```
python3 stf_v3/scripts/backup.py drill --keep               # 先把备份恢复进演练容器并保留它
python3 stf_v3/scripts/backup.py restore-vehicle --vehicle-id <车辆编号> [--conversation-id <会话编号>] --i-am-restoring-live
podman rm -f -v stf-v3-restore-drill                        # 用完删掉（-v 连同它的数据卷，否则留下两个库的明文副本）
```

车辆必须还在真库里（软删除的也算）。原始日志文件另外从备份包取回，不覆盖已有文件：解密解包后 `podman unshare tar -C <stf_v3_obd_logs 卷目录> -xzf vol_stf_v3_obd_logs.tar.gz --skip-old-files ./<车辆编号>/`。文档和命令示例只用假 VIN。

### 7.5 归档与清理（每天备份成功后）

| 什么 | 留多久 | 怎么处理 |
|---|---|---|
| 诊断过程记录（`audit_events`，回放 / 直播用） | 已结束的诊断 180 天 | 导出到 `~/stf_v3_backups/archive/audit_events_<时间>_<运行编号>.tsv.gz`（+ 同名 `.json` 清单：行数、校验值、会话编号），重读核对行数和校验值后，**由数据库属主账号**在一个事务里删掉恰好这些行，并在会话上标 `events_archived_at`；行数不符整个回滚，存档文件也撤掉 |
| 队列流水（procrastinate 已成功 / 已取消的任务） | 30 天 | 删；**失败的保留**供排查；定时任务防重复表还指着的跳过 |
| 手册转换工作目录 | 失败 7 天 | GPU 工人清理（§1.7） |

- **上线先只记数**：`~/stf_v3_backups/maintenance.apply` 这个文件不存在时，只记「候选 / 行数 / 删除 0」三个数到状态里（`backup.py status` 的 `maintenance`，`install_backup.sh --check` 也会报）。**人工核对一次数字合理后**再 `touch ~/stf_v3_backups/maintenance.apply` 打开删除；关掉就删这个文件。
- 当天没有成功备份（24 小时内）就跳过并记警告——被删的记录一定在某份备份里（FM-5）。
- 运行账号 `stf_v3_app` 对过程记录**永远只能追加**（黑匣子）；删除只由宿主机维护用属主账号做。
- 手动跑一次：`python3 stf_v3/scripts/backup.py maintain`（按开关）或 `maintain --apply`（这一次真删，仍要当天备份成功）。
- 已归档的诊断：`GET /v3/conversations/{id}` 显示 `events_archived: true`；回放 / 直播回 **410 `events_archived`**（报告和消息仍在）。
- **把一份存档导回去**（例如要回放一次老诊断）：
  ```
  gunzip -c ~/stf_v3_backups/archive/<文件>.tsv.gz > /tmp/a.tsv && podman cp /tmp/a.tsv stf-postgres:/tmp/a.tsv && rm /tmp/a.tsv
  podman exec stf-postgres psql -U stf_v3 -d stf_v3 -c "\copy audit_events FROM '/tmp/a.tsv'"
  podman exec stf-postgres psql -U stf_v3 -d stf_v3 -c "UPDATE diagnosis_conversations SET events_archived_at = NULL WHERE id IN (<同名 .json 里的会话编号>)"
  podman exec stf-postgres rm -f /tmp/a.tsv
  ```

### 7.6 每周核对

`stf-v3-backup-verify.timer`：每周日 05:00（香港时间），解密共享盘上最新的一份，逐个核对清单里每个文件都在、校验值一致；不做恢复，明文用完即删。结果记在状态的 `last_verify`，`/v3/health` 的 `backup.last_verify` 显示时间与结果；超过 8 天没核对或核对失败，部署检查警告。手动：`python3 stf_v3/scripts/backup.py verify`（`--local` 核对本机那份）。**完整恢复演练每季度一次**（§7.3），用 Google Drive 里的钥匙文件从共享盘恢复。

### 7.7 公开仓库：不许有真实 VIN

仓库是公开的。CI 任务 `vin-scan`（每个 PR、每次推 main，不限路径）扫描全部入库文件里的 17 位 VIN 形状，只放行 `JHMGK5831HX000000`、`1HGCM82633A123456` 两个项目假 VIN（外加 obd_agent 测试用的教科书示例 VIN）；发现就失败，并且只打印打码后的形式。本地：`python3 stf_v3/scripts/check_no_vins.py`。issue / PR 里也只写假 VIN——2026-09-28 清理过一次真实 VIN（`#135`、`#136`、`#167`），评论已删了重发；#167 正文编辑历史里的原始版本 GitHub 不允许删，按用户决定保留、不再追。

## 8. 日志（PROD-15A）

每个长期运行的进程把同一行 JSON 日志写两处：标准输出（`podman logs` / `journalctl`）和**自己的文件**。业务日志和框架日志（uvicorn、procrastinate、SQLAlchemy）走同一个出口。

| 进程 | 文件 |
|---|---|
| API（`stf-v3-api`） | 卷 `stf_v3_logs` 里的 `api.log` |
| 容器工人（`stf-v3-worker`） | 卷 `stf_v3_logs` 里的 `worker.log` |
| 宿主机 GPU 工人 | `~/stf_v3_logs/gpu-worker.log` |

- 每天 UTC 零点滚动为 `<进程>.log.<日期>.gz`，留 30 天（`STF_V3_LOG_KEEP_DAYS`），每个进程最多 2 GB（`STF_V3_LOG_MAX_MB`，超了先删最旧的一天）；文件 600、目录 700；不进备份。
- 重建容器后日志仍在：
  ```
  podman unshare cat $(podman volume inspect stf_v3_logs --format '{{.Mountpoint}}')/api.log | tail -20
  zcat ~/stf_v3_logs/gpu-worker.log.<日期>.gz | grep manual.ingest
  ```
- 日志里从来不写口令、令牌、邀请码（2026-09-28 开始写文件之前抽查过一整天：零命中）；新增日志字段时保持这一点。

## 9. 常见故障速查

| 现象 | 先看 | 章节 |
|---|---|---|
| 诊断一直排队 / 进行中 | `/v3/health` 的 `diagnosis`、`model_service`；`queue_ops.sh status` | §6.2、§6.4 |
| 模型起不来或被停 | `bash infra/vllm_ctl.sh status`、`nvidia-smi` | §4.7 |
| 手册转换卡住或失败 | `/v3/manuals` 状态、`journalctl --user -u stf-v3-gpu-worker` | §1.6、§1.7 |
| 设备上传被拒 | `podman logs stf-v3-api \| grep ingest.rejected` | §2.2 |
| 部署检查第 10 项红（备份过期） | `backup.py status`、`journalctl --user -u stf-v3-backup` | §7.2 |
| 新请求报连接失败 | `/v3/health` 的 `db_connections`；必要时临时回退上限 | §1.5 |
| 存储巡检警告「卷被重建」 | 卷里旧数据已丢，从最近一份备份恢复该卷 | §7.2、§7.3 |
| 要回滚到旧版本 | 部署前检查 + 回滚步骤 | §6.5 |
| 后端好像被改过 / 不确定谁部署的 | `deploy_watch.py report` | §10.2 |
| 前端首页 502、登录共享限流或日志卷不可写 | 前端 `/api/health`、Nginx 配置与客户端 IP、`stf_v3_frontend_logs` 所有权 | §11 |
| 网站打不开，或收到 `site-alert` issue | `selfheal.py status`、`podman ps -a`、`journalctl --user \| grep 'systemd-oomd killed'` | §12 |
| 诊断一直等模型，`controller_seen_s` 很大 | `queue_ops.sh status` 里卡在 `doing` 的 `llm.reconcile` | §1.4、§12.4 |

## 10. 协作者只读访问与部署变动监控（#272）

### 10.1 协作者能看什么

2026-10-30 起（用户决定），前端协作者的服务器账号可以**只读**访问部署所在的家目录。规矩：只读不改；要改后端代码、部署或接口，先在 issue 里提出，用户同意后由我们改、我们部署。

```
setfacl -m u:<协作者账号>:r-x ~      # 授权（家目录上一条 ACL，不用管理员）
setfacl -x u:<协作者账号> ~          # 收回
getfacl -p ~                         # 查看当前授权
```

- 效果：他能进家目录，读所有「其他人可读」的东西（仓库检出、`~/stf_v3_status`）；**写不了任何东西**；权限 600 / 700 的读不到（`infra/.env`、`.ssh`、`.config`、`.cloudflared`、备份、设备 token、日志）。容器与容器日志他看不到（rootless Podman 按账号隔离）。
- 开放前清过一遍（2026-10-30）：仓库里一份旧密钥备份 `infra/.env.bak.*`（原为 664）改 600；含实验车真实 VIN 的旧诊断输出 `~/prod08_runs`、`~/prod09_runs`、`~/prod09_*.log` 改为只有本账号可读。
- **以后的规矩**：本账号的 umask 是 0002，家目录里新放的东西默认对他可读。密钥、真实 VIN、日志、数据导出，放进去时就 `chmod 600`（目录 700）。
- 他在仓库里用 git 前需要先把仓库加进自己的 `safe.directory`（`git config --global --add safe.directory /home/<部署账号>/stf_ai_diagnosis_platform_v1`）。

### 10.2 部署变动监控

宿主机定时服务 `stf-v3-deploy-watch.timer` 每 5 分钟记一次「服务器上跑的是什么」，和上一次比，有变化就记一行。它不分是谁改的：我们自己的部署也会被记下，部署完确认（ack）即可。

| 记录的内容 | 变化意味着 |
|---|---|
| 检出的分支、提交、未提交的改动与新文件（被 `.gitignore` 忽略的不算） | 代码被换了或被改了 |
| 每个 `stf-*` 容器的镜像、提交标签、创建时间、状态（按需启停的 `stf-vllm` 不算） | 重新部署，或容器停了 / 挂了 |
| 宿主机工人 `stf-v3-gpu-worker`、`marker-worker` 的启动时间，以及各单元文件 | 工人被重启或重装 |
| V3 与 V1/V2 正在服务的接口文档（OpenAPI）摘要 | 接口变了 |
| 两个库的迁移版本 | 数据库结构变了 |

```
python3 ~/.local/share/stf_deploy_watch/deploy_watch.py report              # 还没确认的变化（--all 看全部）
python3 ~/.local/share/stf_deploy_watch/deploy_watch.py ack --note "PR #xxx 部署"   # 每次我们部署 / 分支验证完
bash stf_v3/ops/install_deploy_watch.sh [--check]                           # 安装 / 自检
```

- report 里出现**对不上我们操作的变化**，就是别人动过后端：先查清楚，再决定回滚还是追认。
- 状态在 `~/stf_v3_status/`（`current.json` 当前部署、`changes.jsonl` 变化、`acks.jsonl` 确认）：协作者可读、只有本账号可写；只放版本号和时间，不放配置、日志、数据。
- 定时器跑的是装在 `~/.local/share/stf_deploy_watch/`（700）的**副本**，不是检出里的脚本：检出是被监控的对象，分支验证时还会被切走。改了脚本要重跑安装，`--check` 会发现副本过期。
- 某一项一时读不到（例如 podman 没响应）只记一条 `error.*`，不会被当成「容器全没了」。
- 2026-10-30 装好时实测：往检出里放入、再删掉一个文件，两次都被记下。

## 11. V3 前端切换与回滚（issue #270，PR ③）

本节保留维护者执行前端部署、网关切换与回滚的步骤。维护者已于
2026-11-09 在 PolyU 部署并切换公网根路径，第一轮验收见 issue #279。
原 PR ③ 不修改 V3 后端、数据库模式或宿主机 GPU 工人。
先按 §11.1 核对线上 V3 API；若服务器还没有已合入的手册章节接口，先完成
`CLAUDE.md` 的「Backend V3 main deployment」。接口就绪后，前端切换无需
再次重建 API/worker、跑迁移或重启模型。`obd-ui` 旧镜像保留供回滚。

### 11.1 部署前记录与前端预热

先在**当前线上 API**核对已合入的手册章节接口（退出码 0 才算存在，
不要只搜索 `/sections` 字样）：

```bash
curl -fsS http://127.0.0.1:8002/v3/openapi.json | python3 -c 'import json,sys; paths=json.load(sys.stdin)["paths"]; sys.exit(0 if "/v3/manuals/{manual_id}/sections" in paths else 1)'
```

若请求失败或 OpenAPI 无法解析，先排查线上 API，不继续切换。若成功读取
OpenAPI 但缺少该路径，先按 `CLAUDE.md`「Backend V3 main deployment」
从已合入的 `main` 部署 V3 后端（包括其 Compose 重建、迁移及核验），再重复
上述检查。只有通过后才开始以下前端切换记录和预热；后端更新与前端切换的
部署记录分别留存。

先和管理员约定验证窗口，记录服务器的原分支、完整提交、`git remote -v`、
`stf-nginx` 与 `stf-obd-ui` 的镜像 ID，以及当前 Nginx 配置；运行
`deploy_watch.py report`、`/v3/health` 和旧首页检查。只使用维护者已审查的
PR 完整 SHA：从 PR fork 的实际 URL fetch，核对 `FETCH_HEAD` 后再切到
该提交；不要假定服务器的 `origin` 是 PR fork，也不要直接部署浮动分支名。
维护者在**同一服务器终端**执行以下预检并把打印出的 `ORIGINAL_SHA`
记入部署记录；`APPROVED_SHA` 从已审查的 PR head 复制完整 40 位值：

```bash
cd ~/stf_ai_diagnosis_platform_v1
test -z "$(git status --porcelain)" || { echo 'server checkout is not clean'; exit 1; }
ORIGINAL_SHA="$(git rev-parse HEAD)"
printf 'ORIGINAL_SHA=%s\n' "$ORIGINAL_SHA"
git symbolic-ref -q --short HEAD || true
git remote -v
APPROVED_REMOTE='https://github.com/SpaceDX666/stf_ai_diagnosis_platform_v1.git'
APPROVED_REF='codex/v3-deployment-cutover'
APPROVED_SHA='PASTE_REVIEWED_40_CHAR_SHA'
[[ "$APPROVED_SHA" =~ ^[0-9a-f]{40}$ ]] || exit 1
git fetch --no-tags "$APPROVED_REMOTE" "$APPROVED_REF"
test "$(git rev-parse FETCH_HEAD)" = "$APPROVED_SHA" || exit 1
git switch --detach "$APPROVED_SHA"
test "$(git rev-parse HEAD)" = "$APPROVED_SHA" || exit 1
```

保持旧网页在 3001 运行，先在服务器私有 `infra/.env` 设置
`STF_V3_FRONTEND_ORIGIN=https://stf-diagnosis.dev`（不要提交真实 `.env`）。

前端以 UID/GID 1001 运行，`stf_v3_frontend_logs` 具名卷要可写。PolyU 的
rootless Podman 3.4 不保证新卷自动归该 UID；首次启动前由**同一部署账号**
准备卷，且仅调整此卷的所有权：

```bash
podman volume create stf_v3_frontend_logs
FRONTEND_LOG_MOUNT="$(podman volume inspect stf_v3_frontend_logs --format '{{.Mountpoint}}')"
test -n "$FRONTEND_LOG_MOUNT" && test -d "$FRONTEND_LOG_MOUNT" || exit 1
podman unshare chown -R 1001:1001 "$FRONTEND_LOG_MOUNT"
podman unshare chmod 0700 "$FRONTEND_LOG_MOUNT"
```

用独立项目名 `-p stf_v3` 和 V3 两份 Compose 只构建、重建
`stf-v3-frontend`；Podman 3.4 的 `up --build` 不保证旧容器被重建。
PolyU 覆盖让它仅监听 `127.0.0.1:3002`，BFF 从本机访问
`127.0.0.1:8002`：

```bash
cd ~/stf_ai_diagnosis_platform_v1/infra
GIT_COMMIT="$(git -C .. rev-parse HEAD)" ~/.local/bin/podman-compose -p stf_v3 \
  -f docker-compose.v3.yml -f docker-compose.v3.polyu.yml build stf-v3-frontend
podman rm -f stf-v3-frontend 2>/dev/null || true
~/.local/bin/podman-compose -p stf_v3 \
  -f docker-compose.v3.yml -f docker-compose.v3.polyu.yml up -d stf-v3-frontend
```

启动后检查新容器创建时间和镜像 revision 标签、
`curl -fsS http://127.0.0.1:3002/api/health`、登录页及日志卷：

```bash
podman exec stf-v3-frontend sh -c 'test "$(id -u)" = 1001 && test -w /var/log/stf-v3-frontend'
curl -fsS http://127.0.0.1:3002/api/health
podman unshare ls -l "$FRONTEND_LOG_MOUNT"/access-*.jsonl
```

若卷不可写、前端不能访问 V3 或健康检查失败，**停止切换**。请求后应在
卷里有当天的访问记录；重建前端后仍能读到同一文件。日志按 UTC 日切、
压缩并保留 30 天；记录只含固定路由、状态及已验证的 ID，不含令牌、VIN、
原始 URL 或查询串，Nginx 访问日志也不保存真实 IP 和原始 URL。

### 11.2 网关切换与验收

在前端就绪后才重建 `stf-nginx`。`nginx.conf` 是单文件 bind mount：Git
切换可能替换 inode，单纯 `nginx -s reload` 会继续读旧文件。重建后在容器
内执行 `nginx -t`，确认根路径 upstream 为 3002、`/v1/`、`/v2/`、
`/v3/` 仍在，并分别检查本机前端健康、V3 健康及旧后端健康。Nginx
只从本机 cloudflared 连接信任 `CF-Connecting-IP`，再覆盖传给 BFF 的
`X-Real-IP`；非本机来源自报的该头不得影响限流键。

```bash
cd ~/stf_ai_diagnosis_platform_v1/infra
podman rm -f stf-nginx
~/.local/bin/podman-compose -f docker-compose.yml -f docker-compose.polyu.yml up -d --no-recreate --no-deps nginx
podman exec stf-nginx nginx -t
podman exec stf-nginx grep 'server 127.0.0.1:3002' /etc/nginx/nginx.conf
curl -fsS http://127.0.0.1:8080/api/health
curl -fsS http://127.0.0.1:8080/v3/health
curl -fsS http://127.0.0.1:8080/health
```

用公网 HTTPS 的干净手机与桌面浏览器，在隔离测试车队验证邀请码注册、
登录、建车、上传、诊断过程 SSE 与刷新回放、单一报告、已入库手册原文及
图片引用；同时确认旧 `/v1/`、`/v2/` 和 `/v3/health`。登录等写入接口
必须带正式公网 Origin；用 SSH 隧道打开的其他 Origin 被拒绝是预期结果。
真实 Jetson 行程与补传、弱网和 Android/iOS 安装另列 PROD-12～14，
不能因配置 CI 通过就记作已验收。全部通过后再停止旧 `stf-obd-ui`，保留
旧镜像和 3001 回滚方式，并核对部署变动监控后确认本次变更。

### 11.3 失败回滚

若前端、登录、真实 IP、SSE 或手册引用验收失败，先恢复记录的服务器
原提交及原 Nginx 配置，启动旧 `stf-obd-ui` 并确认 3001 健康；随后
**重建** `stf-nginx` 让单文件挂载指向旧配置，执行 `nginx -t` 并验证
公网根路径回到旧网页。停止测试前端，保留 `stf_v3_frontend_logs` 卷供
排障，**不要**运行 `podman volume rm` 或 `down -v`。后端、数据库、GPU
工人未因本次切换变动，回滚时也无需重建或迁移。把验收失败和回滚结果记入
PR；若发现部署监控有非本次操作的变化，先调查再确认。

```bash
# 填入 §11.1 部署记录中的原提交；只在原检出无未提交改动时切换。
ORIGINAL_SHA='PASTE_RECORDED_ORIGINAL_40_CHAR_SHA'
[[ "$ORIGINAL_SHA" =~ ^[0-9a-f]{40}$ ]] || exit 1
cd ~/stf_ai_diagnosis_platform_v1
git switch --detach "$ORIGINAL_SHA"
test "$(git rev-parse HEAD)" = "$ORIGINAL_SHA" || exit 1
cd infra
podman start stf-obd-ui || ~/.local/bin/podman-compose \
  -f docker-compose.yml -f docker-compose.polyu.yml up -d obd-ui
curl -fsS http://127.0.0.1:3001/ >/dev/null || exit 1
podman rm -f stf-nginx
~/.local/bin/podman-compose -f docker-compose.yml -f docker-compose.polyu.yml up -d --no-recreate --no-deps nginx
podman exec stf-nginx nginx -t
podman exec stf-nginx grep 'server 127.0.0.1:3001' /etc/nginx/nginx.conf
curl -fsS http://127.0.0.1:8080/ >/dev/null || exit 1
podman rm -f stf-v3-frontend
```

## 12. 停机与自动恢复（2026-11-21 事故后新增）

### 12.1 2026-11-21 发生了什么

共用服务器内存吃紧（不是我们占的，本账号当时约 7 GB），系统的内存保护 `systemd-oomd` 从 02:21 起陆续杀掉本账号下的进程：`cloudflared`、部署监控、当晚 03:30 的备份、宿主机 GPU 工人，以及全部容器（退出码 137）。服务器没有重启。`cloudflared` 与 GPU 工人由 systemd 自动拉起；**容器不会自己回来**，也没有任何告警，网站从 02:56 停到 11-22 00:50（约 22 小时），由人工恢复。数据没有丢（Postgres 自动完成崩溃恢复）。

怎么认出这类事故：

- `journalctl --user | grep 'systemd-oomd killed'` 有记录；
- `podman ps -a` 里 `stf-*` 是 `Exited (137)`，`uptime` 显示服务器并没有重启；
- `deploy_watch.py report` 出现成百条未确认的变化；宿主机 GPU 工人日志反复报连不上 5432。

### 12.2 自动拉起（`stf-v3-selfheal.timer`，每 2 分钟）

- **只管 6 个容器，按这个顺序**：`stf-postgres` → `stf-diagnostic-api` → `stf-nginx` → `stf-v3-api` → `stf-v3-worker` → `stf-v3-frontend`。只用 `podman start`（同一个容器、同一个镜像），不重建，不碰别的容器（`stf-vllm` 归按需控制器管）。
- **只拉异常退出的**：已退出满 3 分钟，且退出码不是 0。退出码 0 表示有人正常停掉了它，不拉。部署是删掉容器再新建，不会留下「已退出」的容器，所以不受影响。
- **Podman 还显示「运行中」但进程已经不在的容器也算**：容器和它的监护进程 conmon 一起被杀时会这样（2026-11-22 服务器演练发现）。脚本先 `podman stop` 让 Podman 认清它已停（退出码 -1），之后按上一条规则拉起。
- **内存还紧张时不拉**（`/proc/pressure/memory` 的 `full avg10` ≥ 10，或可用内存 < 8 GB）：拉起来也会再被杀，等下一轮。每个容器每小时最多拉 3 次。
- **需要数据库的三个容器**（`stf-diagnostic-api`、`stf-v3-api`、`stf-v3-worker`）等 Postgres 能连上才拉。
- **连带拉起的 Ollama 会被再停掉**：拉 `stf-diagnostic-api` 会把它依赖的 `stf-ollama` 一起带起来，旧 API 启动时的预热会把模型装进两张显卡，挡住 V3 按需启动 vLLM（2026-11-22 人工恢复时就踩到了）。规则：同一个 pod 里被连带拉起的容器，之前是正常停掉的（退出码 0）就立刻再停；之前是被杀的（说明原本在跑）就保留。
- 预计恢复时间：被杀后约 5 分钟（3 分钟观察 + 一轮定时 + 启动）。

```
python3 ~/.local/share/stf_selfheal/selfheal.py status             # 上一轮结果 + 最近的动作
python3 ~/.local/share/stf_selfheal/selfheal.py pause --note "…"   # 维护时暂停
python3 ~/.local/share/stf_selfheal/selfheal.py resume
bash stf_v3/ops/install_selfheal.sh [--check]                      # 安装 / 自检（改了脚本或单元文件后重跑）
```

- 状态在 `~/stf_v3_status/`（`selfheal.json` 上一轮、`selfheal.jsonl` 动作、`selfheal.pause` 暂停标记），只有容器名和状态。它拉起容器同样会被部署变动监控记下，事后 `deploy_watch.py ack`。
- 定时器跑的是装在 `~/.local/share/stf_selfheal/`（700）的副本；`--check` 会发现副本或单元文件过期、定时器没启用、最近 10 分钟没跑过，并提示是否仍处于暂停。
- **要故意让受管容器以非 0 退出码停着**（`podman kill`、回滚演练）之前先 `pause`，做完 `resume`。
- 它不做的事：不重建容器、不跑迁移、不补备份、不启动 vLLM；服务器整机重启后的启动顺序仍按 §4.1 手动执行。

### 12.2.1 隧道记录与卡死重启（2026-12-02 两次告警后新增）

2026-12-02 晚上公网两次打不开登录页（各约半小时，issue #300、#301），但 6 个容器全程健康、网关没有收到那些请求、`cloudflared` 也没有写任何日志：只知道请求丢在「外网 → 服务器」这一段，分不清是 GitHub → Cloudflare 还是 Cloudflare → 隧道。自动拉起脚本现在每一轮（2 分钟）顺带做两件事：

- **记一行到 `~/stf_v3_status/tunnel.jsonl`**（留一周，约 5000 行）：`unit`（`cloudflared` 服务状态）、`connections`（隧道连接数，正常是 4）、`requests_delta` / `errors_delta`（这 2 分钟隧道收到的请求数 / 出错数，取自 `cloudflared` 本机的计数页 `127.0.0.1:20241–20245/metrics`）、`gateway`（本机网关 `127.0.0.1:8080/health`）、`public`（**从服务器自己访问正式网址** `/v3/health`：`ok`、`http_<码>`，或 `timeout` / `dns` / `tls` / `connection`）。
- **隧道卡死时重启它**：正式网址连续 3 轮（约 6 分钟）不通、而本机网关正常，就 `systemctl --user restart cloudflared`；每小时最多一次，暂停期间不重启。动作记在 `selfheal.jsonl`（`public_unreachable` → `tunnel_restarted` → `public_back`）。本机网关也不通时不重启隧道（原因在本机，归容器规则管）。

再收到「网站无法访问」告警时，对着告警时间看这份记录：

| `tunnel.jsonl` 里那段时间 | 说明 |
|---|---|
| `public` 一直 `ok`，`requests_delta` 正常 | 服务器这边到 Cloudflare 是通的，问题在 GitHub 探测机到 Cloudflare 那一段，多半不用处理 |
| `public` 不通，`gateway` 是 `ok` | Cloudflare ↔ 隧道 / 校园网出口有问题；脚本会自动重启一次隧道，没恢复再看 `journalctl --user -u cloudflared` |
| `gateway` 不通 | 本机服务的问题，按 §12.2 / §12.4 处理 |
| `connections` 小于 4 或 `unit` 不是 `active` | 隧道本身没连好：`systemctl --user status cloudflared` |

`selfheal.py status` 第二行是最新一条（`tunnel: unit=… gateway=… public=…`）。`cloudflared` 本身一直由 systemd 看护（`Restart=on-failure`），日志在 `journalctl --user -u cloudflared`（共用服务器的日志只留一两天）。

### 12.3 外部探测与告警（GitHub `uptime` 工作流，每 15 分钟）

从 GitHub 的机器访问正式网址。它在服务器之外，所以服务器或隧道整个挂掉也能发现。

| 检查 | 不满足时判为 |
|---|---|
| 登录页返回 200 | 网站无法访问 |
| `/v3/health` 返回 200，`status` 和 `db` 都是 `ok` | 网站无法访问 |
| 宿主机 GPU 工人有心跳 | 服务异常 |
| 按需模型控制器 15 分钟内运行过（`model_service.controller_seen_s`） | 服务异常 |
| 最近一次成功备份不超过 36 小时 | 服务异常 |

- 同一个问题连续 4 次（间隔 30 秒）都在才算数，部署时的短暂中断不会告警。
- 告警里有**逐次结果**（如「登录页 ✗✗✗✗，后端健康检查 ✗✓✗✗」）和失败方式（20 秒超时 / 域名解析失败 / TLS 握手失败 / 连接失败）。登录页全不通而健康检查有几次通，说明服务多半正常、是外网到服务器这一段时通时断，告警会直接提示去看 §12.2.1 的隧道记录（2026-12-02 新增）。
- 有问题时保持**一个**打开的 issue（标签 `site-alert`，指派给维护者，GitHub 会发邮件）。情况变了（无法访问 ↔ 服务异常）就改标题并补一条评论；恢复后自动评论并关闭。issue 里只有检测时间和上表的问题描述，不贴健康检查原文。
- 手动跑一次：仓库 Actions → `uptime` → Run workflow。选 `simulate = down` 是**告警演练**：不访问网站，直接开一个标明「演练」的告警 issue，用来确认邮件能收到；下一次检测（最多 15 分钟后，或再手动跑一次）会自动关闭它。
- GitHub 的定时任务可能晚几分钟到几十分钟；仓库连续 60 天没有活动时，GitHub 会停用定时工作流，需要到 Actions 页重新启用。

### 12.4 自动拉起没救回来时：手动恢复顺序

1. 确认内存压力已经过去：`cat /proc/pressure/memory`、`free -g`。
2. `podman start stf-postgres`（崩溃恢复自动完成）→ `podman start stf-diagnostic-api` → **立刻** `podman stop stf-ollama`（如果它之前是停着的；用 `nvidia-smi` 确认显存已释放）→ `podman start stf-nginx`。共用 pod 不要用 `podman-compose up`。
3. V3：`predeploy_check.sh` → `isolation_check.sh snapshot` → `podman-compose -p stf_v3 … down` 再 `up -d stf-v3-api stf-v3-worker stf-v3-frontend`（只 `podman start` 的话，部署核验里「30 分钟内新建」的三项会红）→ `systemctl --user restart stf-v3-gpu-worker`。
4. 看 `/v3/health` 的 `model_service.controller_seen_s`：应在一两分钟以内。一直增长说明控制器任务卡在 `doing`，见 §1.4「排队锁冲突」。
5. 备份被打断的话补跑：`systemctl --user start --no-block stf-v3-backup.service`（状态 `activating` 表示正在跑，约 2 分钟）。
6. `deploy_check.sh`（vLLM 关着时带 `LLM_CHECK=skip`）→ `isolation_check.sh compare` → `deploy_watch.py ack --note "…"`。

**修订记录**：v0.21（2026-11-22）新增 §12 停机与自动恢复（2026-11-21 事故经过、自动拉起定时服务、GitHub 外部探测与告警 issue、手动恢复顺序）；§1.4 补「排队锁冲突」；§9 加两行。v0.20（2026-11-17）§1.6 宿主机 GPU 工人：`[gpu]` 依赖 PyMuPDF 1.24.14 → 1.28.0（旧版抢救表格乱码），`install.sh --check` 核对版本，依赖版本变了也要重跑 `install.sh`。v0.19（2026-11-15，issue #285）§4.1、§4.7：`vllm_ctl.sh stop` 先把退出状态和日志存到 `~/stf_v3_logs/vllm/` 再 `down`，用于查明启动中途退出。
v0.18（2026-11-10，issue #279）记录 2026-11-09 前端已由维护者
部署上线及第一轮验收；§11.2、§11.3 的 Nginx 重建改为
`up -d --no-recreate --no-deps nginx`，避免连带重建同组 Postgres 和 V1 API。

v0.17（2026-11-09，PR #278）V3 后端重建命令带上前端、
§11.1 先核对线上手册章节接口并按需部署后端、部署核验加入前端第 11 项；
此版为部署前准备，实际部署状态见 v0.18。

v0.16（2026-11-09）加入 §11 上线准备、可信隧道 IP、
日志卷、验收与回滚；配置提交不代表 PolyU 已切换。
