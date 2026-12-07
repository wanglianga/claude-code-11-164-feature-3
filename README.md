# 星桥门店 · 排班换班 + 跨店借调办理应用

一个面向虚构门店的**排班 + 换班 + 现场接班 + 跨店借调**全栈演示系统：

- **前端**：React 18 + TypeScript + Vite + React Router（排班编辑、个人承诺、换班征询、主管审查、现场接班、办理追溯；
  以及跨店借调的**双方审批、员工行程、接收店模拟任务、返岗页**四个页面）。
- **后端**：FastAPI（Python 3.12）+ SQLite，业务规则全部在服务端用**整数分钟坐标**计算。
- **跨店借调（feature-3）**：三方齐备才生效的班内责任分段；固定 20 分钟旅途计入原班；
  接收店本地任务系统完整实现**临时本地人员档案**与**原店核验 30 分钟限时权**两条接入协议，
  含 50 人获批 / 10 人到岗、源店断连 30 分钟新鲜度对照、源资格撤销即时同步、旧授权重放防护与历史归并。
- **交付**：根目录 `Dockerfile`（多阶段构建）+ `docker-compose.yml`，一条命令一键启动；本地开发方式见下。

> 题目中的工时/休息/技能/借调规则均为**虚构教学规则**，不是对真实劳动法规的推断。门店、人员、班表、账号均为虚构数据。

---

## 1. 一键启动（Docker / Compose，推荐）

```bash
# 在仓库根目录（本交付环境为 /workspace/164-feature-3）
docker compose up --build
# 首次构建约几分钟（前端 npm 构建 + Python 依赖）
```

启动后：

- 应用（页面 + API 同源）：<http://localhost:8000>
- FastAPI 自带 Swagger / OpenAPI 文档：<http://localhost:8000/docs>
- 健康检查：<http://localhost:8000/api/health>

SQLite 数据保存在 Compose 命名卷 `xingqiao_sched_data`（容器内 `/data/app.db`），首次启动自动建表并写入种子数据
（**2 家门店、8 个岗位、63 个账号、134 条技能、76 个班次**，含隔壁门店与 50 名批量借调员工）。

```bash
docker compose logs -f app      # 看日志
docker compose down             # 停止
docker compose down -v          # 停止并删除数据卷（下次启动重新种子）
```

> 本隔离开发容器内**没有 docker 二进制 / 守护进程**，因此未实际执行镜像构建；
> 已在同一运行时（Python 3.12 venv + Node 22）按 Dockerfile 的等价步骤完成本地构建与全量验证（见第 4 节）。

无 Docker 时按第 2 节本地开发启动；本仓库已在自带 Python/Node 运行时的隔离容器中完成开发与验证。

---

## 2. 本地开发启动

环境已预装：Python 3.12（`/opt/python-3.12/bin/python3`）、Node 22 / npm 10（`/opt/node-22/bin/node`）。
依赖源已配置为清华 pip 镜像与 npmmirror。

### 2.1 后端（FastAPI + SQLite）

```bash
cd backend
/opt/python-3.12/bin/python3 -m venv .venv
.venv/bin/pip install -r requirements.txt \
  -i https://pypi.tuna.tsinghua.edu.cn/simple
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

本交付容器内 `backend/.venv` 已创建并装好依赖，可直接：

```bash
cd /workspace/164-feature-3/backend
.venv/bin/uvicorn app.main:app --port 8000
```

后端启动时若库为空会自动建表 + 种子。数据库默认 `backend/data/app.db`，可用环境变量 `SCHED_DB_PATH` / `SCHED_DATA_DIR` 覆盖。

### 2.2 前端（React + TS）

方式 A —— 开发服务器（热更新，`/api` 代理到 `127.0.0.1:8000`）：

```bash
cd frontend
/opt/node-22/bin/npm install        # frontend/.npmrc 已指定 npmmirror
/opt/node-22/bin/npm run dev        # http://localhost:5173
```

> 若本机 `~/.npm` 缓存目录不可写（本容器中 `/home/node/.npm` 属 root），可加 `--cache /tmp/npm-cache`。

方式 B —— 构建后由 FastAPI 同源托管（与 Docker 形态一致）：

```bash
cd frontend
/opt/node-22/bin/npm run build      # 产物在 frontend/dist（当前约 287 KB JS / gzip 92 KB）
cd ../backend && .venv/bin/uvicorn app.main:app --port 8000
# 直接访问 http://localhost:8000 即得到完整页面（含借调四页面）
```

类型检查：`npm run typecheck`（`tsc --noEmit`）；生产构建：`npm run build`（Vite）。

---

## 3. 测试账号（密码统一为 `demo1234`）

登录页可点击账号芯片一键登录。

### 3.1 排班/换班基线账号

| 工号 | 姓名 | 角色 | 用途 |
| --- | --- | --- | --- |
| `S001` | 林知夏 | 排班员 scheduler | 编周表、发布、登记技能、推进/设置公司时钟、重置与加载剧本、加载借调规模剧本、切换原店连接、模拟源资格撤销 |
| `S002` | 周砚 | 主管 supervisor（store-1 社区店） | 审查换班；**原店借调主管**：批准/收窄释放范围、确认返岗与原岗恢复 |
| `S003` | 陈岸 | 现场负责人 lead（store-1） | 确认换班现场交接 |
| `S101` | 沈一（A） | 员工 | 换班主角；**借调主流程**：周一 `W1-MON-A` 半时段（11:00–11:40）+ 临时档案协议 + 四段行程 + 返岗恢复 |
| `S102` | 韩二（B） | 员工 | **token 限时权协议**完整借调；借调期间 `W1-MON-B` 被代给 G，返岗时不得占回 |
| `S103` | 楚三（C） | 员工 | 借调**途中取消**（LN-003） |
| `S104` | 孟四（D） | 员工 | 跨午夜夜班内借调；**两店同刻要人**冲突（LN-004） |
| `S105` | 许五（E） | 员工 | **源资格被撤**即时同步 + 终止（LN-005） |
| `S106` | 赵六（F） | 员工 | 岗位技能班中到期草稿、代班场景 |
| `S107` | 钱七（G·备用） | 员工 | 并发竞争接人；借调期间接走 B 的周一后厨班 |
| `S108` | 孙八（H·备用） | 员工 | 确定性撤回/关闭与旧页回写场景 |

### 3.2 跨店借调新增账号

| 工号 | 姓名 | 角色 / 所属门店 | 用途 |
| --- | --- | --- | --- |
| `S004` | 陆鸣（邻店主管） | supervisor，**store-2 星桥邻里店** | **接收店主管**：确认岗位/时段/负责人、拒绝、停止任务 |
| `S005` | 江栎（邻店现场负责人） | lead，store-2 | 接收店任务现场管理、代记录开始/完成/停止 |
| `L001`–`L050` | 借调员 01–50 | employee，正式所属 store-1 | 50 人规模剧本的自然人（各有周一 09–17 已发布原班与两店岗位资格）；`L001`–`L010` 为「实际到店 10 人」，可登录以本人身份完成交换/领取 |

两家门店固定相距 **20 分钟单程**（题目给定固定旅途分钟）；借调资格证明与任务限时权有效期均为 **30 分钟**。

---

## 4. 自动化验证方式与实际结论

先启动后端（本地 8000 或 Docker 映射的 8000），然后在仓库根目录：

```bash
./scripts/verify.sh                 # 依次运行两套纯标准库 E2E（推荐）
# 或分别运行：
python3 scripts/verify_e2e.py       # 排班/换班/现场基线，11 节 118 项断言
python3 scripts/verify_loans.py    # 跨店借调专项，7 节 103 项断言
# 自定义地址： BASE=http://127.0.0.1:8000 python3 scripts/verify_loans.py
```

两个脚本都会先 `POST /api/demo/reset` 重置为种子数据，再驱动真实 HTTP 接口（含多线程并发）。

### 4.1 本次环境实际执行结果（后端 `http://127.0.0.1:8000`，最终代码冷启动后）

- `./scripts/verify.sh`：**退出码 0**
  - `scripts/verify_e2e.py`：**PASS=118 FAIL=0**（基线全部既有验收点无回归）；
  - `scripts/verify_loans.py`：**PASS=103 FAIL=0**（借调全部验收点）。
- `npm run typecheck`（TypeScript 5.6 `--noEmit`）：**通过，0 错误**；
- `npm run build`（Vite 5）：**通过**，产物 `dist/assets/index-D9RYCRfc.js`（286.66 kB / gzip 91.64 kB）+ `index-B13siLMu.css`（17.54 kB / gzip 4.55 kB）；
- FastAPI 同源托管 `frontend/dist` 已实际验证：`GET /` 返回 SPA index、构建产物 JS/CSS 均 `200`；
- 后端全部模块 `py_compile` 通过；新增「任务绑定借调案 + 范围校验」接口经 curl/Python 实际调用验证（绑定 201、越岗位绑定 422 `TASK_LOAN_SCOPE_MISMATCH`）。

### 4.2 借调专项脚本覆盖的关键验收点（`scripts/verify_loans.py`）

- **A 三方主流程 + 半时段**：A 就 `W1-MON-A` 申请邻店收银 11:00–13:00（派生释放窗 [10:40,13:20]，含往返 40 分钟）；
  原店主管只批准前半 `[10:40,12:00]`（80 分钟=申请释放窗一半），系统把可行接收窗自动收窄为 `[11:00,11:40]`（最长在岗 40 分钟）；
  接收店试报 `[11:00,11:10…11:40 之外]` 越界被 422；员工旧确认在范围变更后自动失效、按新范围重认；三方齐备才 `effective`。
- **旅途硬约束**：申请 17:00–19:00（原班 17:00 结束、接班坐标=原班末刻）被 `422 TRAVEL_WINDOW_OUTSIDE_SHIFT` 拦截，并回带 `earliest_recv_start/latest_recv_end`；有效案断言 `到店-出发=20`、`回店-离岗=20` 且全程在释放窗/原班内。
- **四段记录与工时**：到店签到(660) → 现场接班(665) → 工作结束(695，台账 30 分钟归并 `emp-a`) → 返回原店(720) → 原店确认恢复；
  A 周 0 工时仍为 **2400 分钟（40h）**，借调分段/旅途不叠加；`W1-MON-A` 留下 `loan_segment_resume` 历史，责任人始终是 A。
- **结束后重放**：completed 后用归并档案再领任务 → `409 LOAN_NOT_ACTIVE`。
- **B token 路线 + 返岗防占回**：B 案走 exchange（30 分钟权、绑定任务）→ claim → start → complete；
  借调期间 S001 代 B 发起 `W1-MON-B→G` 单向代班，G 同意、周砚批准，责任原子转给 G；
  B 记录返回后周砚返岗确认得到 `resume_status=reassigned`，原班责任人仍是 G、无 B 写回历史；旧令牌/旧交换重放均 `409 LOAN_NOT_ACTIVE`，令牌被吊销。
- **C 途中取消**：C 案生效后在已出发未到店时取消 → `cancelled`；之后 arrive/claim 全拒；`W1-MON-C` 责任仍归 C。
- **D 两店同刻要人**：D 的夜班内借调 LN-004 生效审批中，第二个重叠窗借调被 `409 LOAN_TIME_CONFLICT` 并回带 `existing_loan_id`。
- **E 源资格被撤**：E 案 token 已交换/领取后，`source-revoke` 置撤销标记并把技能有效期收至当前、吊销全部令牌；
  再次 exchange/claim（含旧令牌重放）均 `409 SOURCE_QUALIFICATION_REVOKED`；主管 terminate 后已领取任务被停止。
- **F 50/10 规模与断连时序**（确定性坐标，T0=周一 10:00=600，资格证明 600–630）：
  - `local_profile` 剧本：获批 50、到店 10、**预建 50 份档案、0 交换**；t=10(610) 断连（计划 t=30 恢复）；
    t=15(615) L001 凭 30 分钟内证明+本地档案 claim 成功且 `degraded=true`、证明不刷新；
    延断至 t=35(635，计划恢复推迟 645)：L002 与已有在办任务的 L001 领新任务均 `409 QUALIFICATION_RECHECK_UNAVAILABLE`（等待 10 分钟）；
    L001 在办任务保持 `running` 并 escalate 联系主管；t=45 恢复后在线重核可继续；10 人全部领取。
  - `token_exchange` 剧本：**0 档案、恰好 10 次交换**（仅 10 位到岗者各 1 次）；t=15 交换被 `409 SOURCE_LINK_DOWN` 拒绝并回带 `wait_minutes=15`；
    t=30(630) 恢复后交换成功（新权 630–660）并领取——**实际等待 15 分钟**；t=35 延断时 L002 交换仍被拒。
- **G 审计/列表**：`loan.created/employee_confirmed/home_approved/recv_confirmed/effective/arrived/on_site/work_ended/
  returned_home/home_return_confirmed/cancelled/source_link_changed/access_exchanged/task_claimed/source_qualification_revoked/
  terminated/scale_built` 事件齐全；列表与状态过滤正确。

### 4.3 前端验证（实际执行）

- `npm run typecheck`：0 错误；`npm run build`：通过。
- 后端以 uvicorn 实际运行，`/api/health`、登录（含 S004 返回 `home_store_id=store-2`）、借调全套接口、
  规模剧本与两种协议动作均经 `verify_loans.py` 与 curl 实际调用验证。
- 页面与 API 同源托管已用 HTTP 请求验证；四页面（`/loans`、`/loans/:id`、`/itinerary/:id`、`/receive`、`/return/:id`）
  复用既有设计体系与通用组件，类型安全由 `tsc` 保证，业务流程由上述 E2E 覆盖。

---

## 5. 建议的手动剧本走查（UI）

### 5.1 跨店借调主流程（约 5 分钟）

1. **S001 林知夏**登录 → 顶部时钟设为**周一 10:00**（或用 +1 小时）→ 打开「跨店借调」→「＋ 发起跨店借调」：
   员工选 **沈一（S101）**（S101 本人登录时自动锁定），原班选 `W1-MON-A`（周一 09:00–17:00 收银），
   接收店选 **星桥邻里店**、岗位 **邻店收银岗**，日期周一、接班 **11:00**、下班 **13:00**，协议选「临时本地人员档案」，勾选员工确认 → 提交。
   表单会实时显示派生释放窗 `10:40→13:20` 与原班包含校验；若把下班设到 17:00 后会出现红色越界提示。
2. 退出换 **S101** 登录 → 进详情点「我确认地点与往返安排」（若发起时已勾选则员工方已就绪）。
3. 换 **S002 周砚**（原店主管）→ 详情②勾选「**只同意一半时段**」→「批准释放范围」：
   可见释放窗收窄为 `10:40→12:00`、可行接收窗自动变为 `11:00→11:40`，员工确认被重置。
4. 换 **S004 陆鸣**（邻店主管）→ 详情③表单已预填可行窗 11:00–11:40、岗位邻店收银、负责人江栎 →「确认接收安排」。
5. 换回 **S101** → 重新确认 → 三方齐备，案状态变「已生效·借调进行」，资格卡显示 30 分钟新鲜期，档案区出现 1 份受限临时档案。
6. 进「员工行程」：时钟设 **11:00** 点「到店签到」；回详情或行程页用「登记本岗任务」（S004/S001 可登记），
   时钟设 **11:05** 在行程页点「接班 `LT-…`」（或到「邻店任务」页领取/开始）；时钟设 **11:35** 点「工作结束」（台账 +30 分钟）；
   时钟设 **12:00** 点「记录返回原店」。
7. 换 **S002** →「返岗页」→「确认返岗·原岗恢复」→ 案完成、档案 merged、审计留下 `loan_segment_resume`；
   回排班页可见 A 周工时仍为 40h。

### 5.2 两种接入协议与 50/10 断连对照（「邻店任务」页）

1. 用 **S001** 登录进「邻店任务」：上半部分选「方案A 临时档案」→「加载该协议剧本」：
   统计显示 获批 50 / 到店 10 / 档案 50 / 交换 0；下方对照表给出 t=15、t=35 行为。
2. 在右上「当前操作身份」点 **切换 L001**（页面用 demo1234 直接登录该到岗者）；
   用顶部时钟控件设到**周一 10:10**，在「原店身份端连接模拟」点「断开 20 分钟」；时钟设 **10:15**，
   在 `LT-SCALE-L-001` 任务卡点「以本地人员档案领取」→ 成功并提示降级。
3. 时钟设 **10:35**（先把断连计划改为延断：再点一次「断开 20 分钟」会以当前坐标+20 重设），
   用身份切换换 **L002** 领取 `LT-SCALE-L-002` → 红色 `QUALIFICATION_RECHECK_UNAVAILABLE`；
   切回 L001 对新任务领取同样被拒，但 L001 在办任务仍在「进行中」，可点「联系主管」。
4. 点「恢复连接」、时钟设 **10:45** 后 L002 可领取；其余 L003–L010 可在身份切换后逐个领取（或直接看统计 10/10）。
5. 选「方案B 限时权交换」加载剧本 → 切 **L001**；10:10 断连、10:15 点「① 交换」→ `SOURCE_LINK_DOWN` 并提示等待 15 分钟；
   10:30 恢复后交换→领取成功；加载/循环后统计为 **档案 0、交换 10**。

### 5.3 异常剧本

- **途中取消**：S103（C）的 LN-003 在生效后、到店前于行程页取消；之后签到/领任务均被拒。
- **两店同刻要人**：S104（D）发起 LN-004 后，再就同一夜班发重叠借调会被 409。
- **源资格被撤**：S001 在 LN-005 详情点「模拟源资格被撤」（或用排班页改技能有效期），两路新任务即时被拦、令牌吊销；S002 可终止。
- **结束后旧授权重放 / 占回别人的班**：按 4.2-B 的 UI 路径（B 案期间用换班页把 `W1-MON-B` 代给 G 并批准，再走返岗页），
  返岗页红色提示原班已归 G，确认后 `reassigned`，旧令牌领取被 409。

### 5.4 基线换班/现场剧本（沿用）

见 git 交付版 README 既有走查：S001「一键加载演示剧本」→ `SW-001`（A/B 周一跨 2 个公司日征询）/`SW-002`（A/C 周五已生效）；
S002 批准、S003 现场双确认等；`scripts/verify_e2e.py` 118 项断言覆盖。

---

## 6. 关键设计与规则口径

### 6.1 时间坐标

- 所有班次/时间点在服务端保存为**整数分钟**：坐标 `t` = 自锚点 `2026-12-07（周一）00:00` 起的分钟数；
  每天 1440、公司周 10080，周序号 `t // 10080`。区间一律**左闭右开 `[start, end)`**，端点相接不算重叠；跨午夜用连续绝对坐标。
- 前端表单用「天序号 + HH:MM」录入（`src/format.ts` 与后端 `timeutil.py` 同锚点），展示文本由后端坐标格式化。

### 6.2 虚构排班规则（`backend/app/rules.py`，对候选整份班表执行）

重叠 `OVERLAP`；相邻班休息 `< 600` 分钟 `REST_TOO_SHORT`；每人每公司周相交分钟 `> 2400`（40h）`WEEK_HOURS_EXCEEDED`；
岗位技能须覆盖整个时段（班中失效 `SKILL_EXPIRED_MIDSHIFT` 等）。换班批准在 `BEGIN IMMEDIATE` 事务内做四道门禁并原子更换责任。

### 6.3 跨店借调协议（`backend/app/loans.py` + `routers/loans.py`）

**数据模型**（`db.py` 新增 7 张表 + `employees.home_store_id` 轻量迁移）：

- `loan_requests`：借调主案（自然人、原/收门店、原班、接收岗位、申请/批准释放窗、确认时段与负责人、
  固定旅途、资格证明时间、撤销标记、四段行程时间戳、状态机与返岗处置）；
- `loan_approvals`：三方审批行（`home_supervisor / recv_supervisor / employee`，带范围指纹）；
- `local_persons`：接收店临时本地人员档案（仅自然人号、公开名、岗位时段、受限资格副本；非员工账号）；
- `loan_access_tokens`：按任务交换的 30 分钟限时权（绑定借调案+任务+岗位时段）；
- `loan_tasks`：接收店本地任务系统；`person_loan_work`：按自然人归集的借调任务台账；`source_link_state`：原店身份端连接开关。

**状态机**：`approving → effective → completed`，旁路 `cancelled / rejected / terminated`。
三方各自负责自己的范围切片；员工确认带最终范围指纹，共享范围（释放窗/接收时段/岗位）任何变化都会把员工确认重置为待确认；
三方齐备且 `evaluate_gates` 通过时在独立立即事务内生效并按协议 provision 接入能力。

**时间与工时口径（题目硬性要求）**：

- 单程旅途固定 `TRAVEL_MIN_EACH=20`，去程 `[rs-20, rs)`、返程 `[re, re+20)` 必须完整落在原店主管批准的释放窗 `[hs,he]` 内，
  而释放窗又必须 ⊆ 原已发布班 `[shift.start, shift.end)`——从数据结构上杜绝「8 点原店下班、8 点整到 20 分钟外接班」；
- 借调**不新增 shifts 行、不改原班起止与正式责任人**，因此整班跨店累计工作量仍按原班计一次（A 周 0 恒为 2400 分钟），
  班外前后班 10 小时休息口径不变；接收岗位技能仍须覆盖整个在岗段并在生效/领任务时终判；
- 同一自然人占用窗重叠的未终态借调直接 `409 LOAN_TIME_CONFLICT`（两店同刻要人）。

**两条接入协议（都完整实现、角色权限不因路线放宽）**：

1. `local_profile`：生效即建档案（单案 1 份；50 人剧本预建 50 份）。领新任务时校验：案有效 → 任务门店/岗位/时段不超出批准范围 →
   源资格未撤且覆盖任务 → 证明 30 分钟新鲜；过期则尝试在线重核刷新，源店断开且超期即 `QUALIFICATION_RECHECK_UNAVAILABLE`。
   断连但证明仍新鲜时凭本地副本办理（响应 `degraded=true`）。结束时档案 `merged`（历史入 `person_loan_work` 归并自然人）或取消/终止时停用。
2. `token_exchange`：不建档案；每次领新任务先 `POST /api/loan-tasks/{id}/exchange`——要求本人会话、原店连接 `up`、源资格实时有效且未撤，
   签发绑定该任务、30 分钟过期的令牌（计数 `exchange_seq`）；claim/start 类动作校验令牌匹配且未吊销/过期。
   源店断开时交换返回 `SOURCE_LINK_DOWN` 与 `wait_minutes/planned_recover_min`，不能取新权。

**新鲜度与撤销**：资格证明 `qual_expires = verified + 30`；任何一路超过期限且无法重新核查都停止**新任务**；
`source-revoke`（或排班员改技能有效期）立即置 `source_revoked`、把技能收至当前时刻并吊销全部活跃令牌，
后续 claim/exchange 一律 `SOURCE_QUALIFICATION_REVOKED`——不存在「来源已撤仍显示有效」。
已领取/在办任务不被断连/超期强行中断（保留真实工作去向），页面提供「联系主管」`escalate`，主管可 `terminate` 并停止剩余任务。

**四段记录与返岗**：`arrive`（到店签到）、任务 `start`（现场接班联动 `on_site_min`）、任务 `complete`（工作结束联动 `work_end_min` 并写台账）、
`return-home`（返回原店；有未结任务时 409 `TASKS_STILL_OPEN`）分别落坐标与审计。
`home-return-confirm` 只由**原店主管**操作：比对 `responsibilities` 当前责任人——仍是本人则写 `loan_segment_resume` 历史并 `resumed`；
已被换班/代班他人承接则只能 `reassigned` 或改排本人当前承担的新班 `new_shift`，**员工点「已回」绝不写回责任**。
完结/取消/终止统一吊销令牌、停用/归并档案、停止未结任务；之后任何旧凭证或旧档案动作都被 `LOAN_NOT_ACTIVE / TOKEN_REVOKED / LOCAL_PROFILE_UNAVAILABLE` 拒绝。

**规模剧本**：`POST /api/loan-scale/scenario {"mode": ...}`（S001/S002/S004 等主管/排班员）确定性构造
50 名批量员工（`L001–L050`，各有周一 09–17 原班与两店资格）的三方齐备借调，前 10 人带 `arrived` 与专属任务；
`GET /api/loan-scale/stats` 返回获批/到店/档案份数/交换次数/任务状态与每人明细，供页面与验证脚本核对
「获批 50、到店 10、档案 50 vs 交换 10」与等待时长。

### 6.4 换班保护协议（基线，保持不变）

窄范围依赖锁定（交换行 + 投影后相邻休息依赖班）、范围指纹与 `stale` 重认、批准时当前整周规则终判、
`BEGIN IMMEDIATE` 事务原子换责、批准/撤回同刻并发恰好一方成功、旧页回写 409 带最新快照。详见 `scripts/verify_e2e.py`。

### 6.5 可追溯

`audit_events`（append-only，带 `operation_id`、公司时钟坐标、演员、类型、`request_id=借调案/换班案 id`、JSON 载荷）
+ `assignment_history`（含 `loan_segment_resume` / `swap_effect` / `initial_publish`）
+ `person_loan_work` + `commitments` + `handovers` + 借调各表共同构成链路；前端「办理追溯」页可按事件流查询，
借调详情/行程/返岗页内嵌本案时间线。

---

## 7. 目录结构（新增/改动以 ★ 标注）

```
/workspace/164-feature-3
├── Dockerfile, docker-compose.yml, .dockerignore, .gitignore
├── README.md
├── scripts/
│   ├── verify.sh            # ★ 依次运行 verify_e2e.py + verify_loans.py
│   ├── verify_e2e.py        # 基线 118 项断言
│   └── verify_loans.py     # ★ 跨店借调 103 项断言（纯标准库）
├── backend/
│   ├── requirements.txt
│   └── app/
│       ├── main.py          # 注册借调路由、同源托管 dist
│       ├── db.py            # ★ 借调 7 表 schema、employees.home_store_id 迁移、重置清单
│       ├── timeutil.py, rules.py, schemas.py   # ★ schemas 增借调模型
│       ├── serializers.py  # ★ employee_brief 带 home_store_id；loan 字典在 loans.py
│       ├── deps.py, services.py                 # ★ reseed 清理新表
│       ├── seed.py          # ★ 末尾调用 seed_loan_world
│       ├── loan_seed.py     # ★ 邻店/ S004/S005 / 邻店岗位资格 / 50 批量员工与原班 / 任务池
│       ├── loans.py         # ★ 借调领域服务：状态机/三方门禁/时间规则/两协议/规模剧本/序列化
│       └── routers/
│           ├── auth clock catalog schedule swaps site audit demo
│           └── loans.py     # ★ /api/loans、/api/loan-tasks、/api/loan-scale 三组路由
└── frontend/
    ├── package.json, vite.config.ts, tsconfig.json, .npmrc
    └── src/
        ├── App.tsx          # ★ 新增 5 条借调路由
        ├── api.ts           # ★ Loan/Scale 类型与标签
        ├── auth.tsx, format.ts, styles.css   # ★ 借调样式
        ├── components/
        │   ├── Layout.tsx   # ★ 导航增「跨店借调」「邻店任务」
        │   ├── common.tsx
        │   └── LoanBits.tsx # ★ 分段轨道/资格卡/审批卡/错误盒
        └── pages/
            ├── Login.tsx    # ★ 增 S004/S005 与 L001–L010 提示
            ├── Loans.tsx        # ★ 双方借调审批列表 + 发起 Modal（协议/半时段预览）
            ├── LoanDetail.tsx   # ★ 三方审批操作、分段、任务登记、异常管控、时间线
            ├── Itinerary.tsx    # ★ 员工行程：四段记录与任务联动
            ├── Receive.tsx       # ★ 接收店模拟任务：两协议动作/断连开关/50-10 对照/身份切换
            ├── Return.tsx       # ★ 返岗页：原店确认、防占回、收权归并
            └── （基线）Dashboard Schedule Commitments Swaps SwapDetail Review Site Trace
```

---

## 8. 备注

- 数据库与账号仅供隔离开发/演示；`demo1234` 不是生产凭据。
- 容器内若需重跑验证：服务在 `127.0.0.1:8000` 时于仓库根执行 `./scripts/verify.sh`；
  Docker 形态可 `docker compose exec app python scripts/verify_loans.py`（镜像已 `COPY scripts`）。
- 本项目使用 SQLite（题目基线明确）；环境预装的 PostgreSQL/Redis 与本题无关，借调的「原店身份端」是应用内确定性连接模拟（`source_link_state` + 公司时钟坐标），不依赖外部服务。
- 所有规则、门店、人员、时间坐标均为虚构教学设定。
