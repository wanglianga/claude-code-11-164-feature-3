"""SQLite 数据访问层：schema 初始化、连接管理、密码哈希。

数据库保存：人员与技能、门店岗位、排班工作表与已发布责任快照、
员工承诺、换班申请与逐人同意、责任变更历史、现场交接、审计事件、公司时钟与会话。
"""
from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("SCHED_DATA_DIR", str(BASE_DIR / "data")))
DB_PATH = Path(os.environ.get("SCHED_DB_PATH", str(DATA_DIR / "app.db")))

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS employees (
    id TEXT PRIMARY KEY,
    employee_no TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('scheduler','supervisor','lead','employee')),
    password_hash TEXT NOT NULL,
    password_salt TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS stores (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    code TEXT UNIQUE NOT NULL,
    address TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS posts (
    id TEXT PRIMARY KEY,
    store_id TEXT NOT NULL REFERENCES stores(id),
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    UNIQUE(store_id, code)
);

CREATE TABLE IF NOT EXISTS skills (
    id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL REFERENCES employees(id),
    post_id TEXT NOT NULL REFERENCES posts(id),
    valid_from_min INTEGER NOT NULL,
    valid_to_min INTEGER,
    note TEXT NOT NULL DEFAULT '',
    created_clock_min INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS shifts (
    id TEXT PRIMARY KEY,
    code TEXT UNIQUE NOT NULL,
    store_id TEXT NOT NULL REFERENCES stores(id),
    post_id TEXT NOT NULL REFERENCES posts(id),
    assignee_id TEXT NOT NULL REFERENCES employees(id),
    start_min INTEGER NOT NULL,
    end_min INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('draft','published')),
    version INTEGER NOT NULL DEFAULT 1,
    created_clock_min INTEGER NOT NULL,
    updated_clock_min INTEGER NOT NULL
);

-- 已发布责任快照：草稿编辑不改变这里；发布/换班生效时在同一事务内 upsert。
CREATE TABLE IF NOT EXISTS responsibilities (
    shift_id TEXT PRIMARY KEY REFERENCES shifts(id),
    store_id TEXT NOT NULL,
    post_id TEXT NOT NULL,
    assignee_id TEXT NOT NULL REFERENCES employees(id),
    start_min INTEGER NOT NULL,
    end_min INTEGER NOT NULL,
    source TEXT NOT NULL,
    source_ref TEXT,
    published_clock_min INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS commitments (
    id TEXT PRIMARY KEY,
    shift_id TEXT NOT NULL REFERENCES shifts(id),
    employee_id TEXT NOT NULL REFERENCES employees(id),
    scope_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('confirmed','invalidated')),
    source TEXT NOT NULL DEFAULT 'manual',
    ref_request_id TEXT,
    confirmed_clock_min INTEGER NOT NULL,
    invalidated_clock_min INTEGER,
    UNIQUE(shift_id, employee_id)
);

CREATE TABLE IF NOT EXISTS swap_requests (
    id TEXT PRIMARY KEY,
    code TEXT UNIQUE NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('delegate','swap')),
    store_id TEXT NOT NULL REFERENCES stores(id),
    requester_id TEXT NOT NULL REFERENCES employees(id),
    orig_shift_id TEXT NOT NULL REFERENCES shifts(id),
    replacement_employee_id TEXT NOT NULL REFERENCES employees(id),
    reverse_shift_id TEXT REFERENCES shifts(id),
    status TEXT NOT NULL CHECK(status IN ('consulting','approved','rejected','cancelled')),
    title TEXT NOT NULL DEFAULT '',
    frozen_scope_json TEXT NOT NULL,
    lock_shift_ids_json TEXT NOT NULL,
    scope_dirty INTEGER NOT NULL DEFAULT 0,
    created_clock_min INTEGER NOT NULL,
    decided_clock_min INTEGER,
    approved_by TEXT REFERENCES employees(id),
    reject_reason TEXT,
    operation_id TEXT
);

CREATE TABLE IF NOT EXISTS swap_consents (
    id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL REFERENCES swap_requests(id) ON DELETE CASCADE,
    employee_id TEXT NOT NULL REFERENCES employees(id),
    party_role TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','consented','withdrawn','stale')),
    scope_hash TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_clock_min INTEGER NOT NULL,
    decided_clock_min INTEGER,
    UNIQUE(request_id, employee_id)
);

CREATE TABLE IF NOT EXISTS assignment_history (
    id TEXT PRIMARY KEY,
    shift_id TEXT NOT NULL REFERENCES shifts(id),
    employee_id TEXT NOT NULL REFERENCES employees(id),
    old_employee_id TEXT REFERENCES employees(id),
    change_type TEXT NOT NULL,
    ref_type TEXT,
    ref_id TEXT,
    operation_id TEXT,
    clock_min INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS handovers (
    shift_id TEXT PRIMARY KEY REFERENCES shifts(id),
    incoming_employee_id TEXT NOT NULL REFERENCES employees(id),
    checked_in_clock_min INTEGER,
    checked_in_by TEXT REFERENCES employees(id),
    lead_confirmed_clock_min INTEGER,
    confirmed_by TEXT REFERENCES employees(id),
    status TEXT NOT NULL CHECK(status IN ('checked_in','completed'))
);

CREATE TABLE IF NOT EXISTS audit_events (
    id TEXT PRIMARY KEY,
    operation_id TEXT NOT NULL,
    clock_min INTEGER NOT NULL,
    actor_id TEXT,
    actor_name TEXT NOT NULL DEFAULT '',
    type TEXT NOT NULL,
    request_id TEXT,
    shift_id TEXT,
    message TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL REFERENCES employees(id),
    created_clock_min INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS clock_state (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    now_min INTEGER NOT NULL
);

-- ============================================================
-- 跨店借调（feature-3）
-- 口径：借调是“原店已发布班内的责任分段”，不改变员工正式所属门店，
-- 不新增员工、不重复计工时；往返旅途用固定分钟计入原班占用。
-- ============================================================

-- 借调主案：三方（原店主管释放范围 / 接收店主管确认岗位时段负责人 / 员工确认地点往返）齐备才生效
CREATE TABLE IF NOT EXISTS loan_requests (
    id TEXT PRIMARY KEY,
    code TEXT UNIQUE NOT NULL,
    batch_code TEXT NOT NULL DEFAULT '',
    natural_person_id TEXT NOT NULL REFERENCES employees(id),  -- 同一自然人；临时档案历史归并到此人
    home_store_id TEXT NOT NULL REFERENCES stores(id),         -- 正式所属门店（全程不变）
    recv_store_id TEXT NOT NULL REFERENCES stores(id),         -- 接收门店（隔壁店）
    orig_shift_id TEXT NOT NULL REFERENCES shifts(id),         -- 原店已发布班（借调分段所在班）
    recv_post_id TEXT NOT NULL REFERENCES posts(id),           -- 接收店批准岗位（权限不扩到全店）
    access_mode TEXT NOT NULL CHECK(access_mode IN ('local_profile','token_exchange')),
    -- 员工申请的接收店在岗时段 [want_recv_start, want_recv_end)
    want_recv_start_min INTEGER NOT NULL,
    want_recv_end_min INTEGER NOT NULL,
    -- 原店主管批准的释放窗口（原班内坐标 [home_release_start, home_release_end)，可收窄=只同意一半）
    home_release_start_min INTEGER,
    home_release_end_min INTEGER,
    -- 接收店主管确认的岗位时段与负责人
    recv_start_min INTEGER,
    recv_end_min INTEGER,
    recv_owner_id TEXT REFERENCES employees(id),
    -- 固定单程旅途分钟（题目固定值 20；往返各占一段，均在原班内）
    travel_min_each INTEGER NOT NULL DEFAULT 20,
    travel_note TEXT NOT NULL DEFAULT '',
    -- 借调资格证明：只保证 30 分钟新鲜
    qual_verified_min INTEGER,
    qual_expires_min INTEGER,
    source_revoked INTEGER NOT NULL DEFAULT 0,                 -- 源资格被撤（即时同步，两路都停新任务）
    -- 行程四段记录：到店签到 / 现场接班 / 工作结束 / 返回原店
    arrived_recv_min INTEGER,
    on_site_min INTEGER,
    work_end_min INTEGER,
    returned_home_min INTEGER,
    escalated_min INTEGER,
    escalate_reason TEXT NOT NULL DEFAULT '',
    -- 状态机：approving 三方审批中 -> effective 生效 -> completed 原店返岗确认；
    -- 旁路 cancelled（审批中/途中取消）、rejected（主管拒绝）、terminated（资格撤/超期异常终止）
    status TEXT NOT NULL CHECK(status IN ('approving','effective','completed','cancelled','rejected','terminated')),
    resume_status TEXT NOT NULL DEFAULT '' CHECK(resume_status IN ('','resumed','reassigned','new_shift')),
    resume_shift_id TEXT REFERENCES shifts(id),
    cancel_reason TEXT NOT NULL DEFAULT '',
    cancelled_by TEXT REFERENCES employees(id),
    cancelled_min INTEGER,
    terminate_reason TEXT NOT NULL DEFAULT '',
    terminated_by TEXT REFERENCES employees(id),
    terminated_min INTEGER,
    created_clock_min INTEGER NOT NULL,
    effective_clock_min INTEGER,
    finished_clock_min INTEGER,
    operation_id TEXT
);

-- 三方审批行（每案每方唯一；fingerprint 为该方确认时的范围指纹，范围变更后旧确认失效需重认）
CREATE TABLE IF NOT EXISTS loan_approvals (
    id TEXT PRIMARY KEY,
    loan_id TEXT NOT NULL REFERENCES loan_requests(id) ON DELETE CASCADE,
    party TEXT NOT NULL CHECK(party IN ('home_supervisor','recv_supervisor','employee')),
    decision TEXT NOT NULL DEFAULT 'pending'
        CHECK(decision IN ('pending','approved','confirmed','rejected')),
    actor_id TEXT REFERENCES employees(id),
    decided_clock_min INTEGER,
    fingerprint TEXT NOT NULL DEFAULT '',
    scope_json TEXT NOT NULL DEFAULT '{}',
    note TEXT NOT NULL DEFAULT '',
    created_clock_min INTEGER NOT NULL DEFAULT 0,
    UNIQUE(loan_id, party)
);

-- 接收店本地临时人员档案（仅含自然人号、公开名、本次岗位时段与受限资格副本；不是新员工账号）
CREATE TABLE IF NOT EXISTS local_persons (
    id TEXT PRIMARY KEY,
    loan_id TEXT NOT NULL REFERENCES loan_requests(id) ON DELETE CASCADE,
    natural_person_id TEXT NOT NULL REFERENCES employees(id),
    natural_person_no TEXT NOT NULL,          -- 自然人号（= 原店工号）
    public_name TEXT NOT NULL,                -- 公开名
    store_id TEXT NOT NULL REFERENCES stores(id),
    post_id TEXT NOT NULL REFERENCES posts(id),
    start_min INTEGER NOT NULL,
    end_min INTEGER NOT NULL,
    copied_qual_json TEXT NOT NULL DEFAULT '{}', -- 复制的受限人员资格资料（只读副本）
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','merged','cancelled','deactivated')),
    created_clock_min INTEGER NOT NULL,
    merged_clock_min INTEGER,
    UNIQUE(loan_id)
);

-- 按任务向原店核验后换取的接收店 30 分钟限时权（绑定借调案+任务+岗位时段；结束后重放一律拒绝）
CREATE TABLE IF NOT EXISTS loan_access_tokens (
    token TEXT PRIMARY KEY,
    loan_id TEXT NOT NULL REFERENCES loan_requests(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL,
    natural_person_id TEXT NOT NULL REFERENCES employees(id),
    post_id TEXT NOT NULL REFERENCES posts(id),
    start_min INTEGER NOT NULL,
    end_min INTEGER NOT NULL,
    issued_clock_min INTEGER NOT NULL,
    expires_clock_min INTEGER NOT NULL,      -- issued + 30
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','used','revoked','expired')),
    exchange_seq INTEGER NOT NULL DEFAULT 1
);

-- 接收门店本地任务系统（模拟）：任务只属于接收店、只对应批准岗位与时段
CREATE TABLE IF NOT EXISTS loan_tasks (
    id TEXT PRIMARY KEY,
    code TEXT UNIQUE NOT NULL,
    store_id TEXT NOT NULL REFERENCES stores(id),
    post_id TEXT NOT NULL REFERENCES posts(id),
    title TEXT NOT NULL,
    start_min INTEGER NOT NULL,
    end_min INTEGER NOT NULL,
    owner_id TEXT REFERENCES employees(id),   -- 接收店负责人
    loan_id TEXT REFERENCES loan_requests(id),-- 绑定的借调案（规模剧本任务预置绑定；普通任务池可空）
    status TEXT NOT NULL DEFAULT 'open'
        CHECK(status IN ('open','claimed','running','done','stopped')),
    access_mode TEXT NOT NULL DEFAULT '' CHECK(access_mode IN ('','local_profile','token_exchange')),
    natural_person_id TEXT REFERENCES employees(id),
    local_person_id TEXT REFERENCES local_persons(id),
    access_token TEXT REFERENCES loan_access_tokens(token),
    claimed_clock_min INTEGER,
    started_clock_min INTEGER,
    finished_clock_min INTEGER,
    stopped_clock_min INTEGER,
    stop_reason TEXT NOT NULL DEFAULT '',
    created_clock_min INTEGER NOT NULL
);

-- 借调任务工时台账：按自然人归集的接收店分段历史（归并到同一自然人，不新增员工、不重复计原班工时）
CREATE TABLE IF NOT EXISTS person_loan_work (
    id TEXT PRIMARY KEY,
    natural_person_id TEXT NOT NULL REFERENCES employees(id),
    loan_id TEXT NOT NULL REFERENCES loan_requests(id),
    task_id TEXT NOT NULL,
    store_id TEXT NOT NULL REFERENCES stores(id),
    post_id TEXT NOT NULL REFERENCES posts(id),
    start_min INTEGER NOT NULL,
    end_min INTEGER NOT NULL,
    minutes INTEGER NOT NULL,
    access_mode TEXT NOT NULL,
    local_person_id TEXT,
    clock_min INTEGER NOT NULL
);

-- 原店身份端连接模拟开关（up/down；断连期间 token 路线不能取新权，local 路线凭 30 分钟内证明可办）
CREATE TABLE IF NOT EXISTS source_link_state (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    status TEXT NOT NULL DEFAULT 'up' CHECK(status IN ('up','down')),
    changed_clock_min INTEGER NOT NULL DEFAULT 0,
    planned_recover_min INTEGER,
    note TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_shifts_assignee_time ON shifts(assignee_id, start_min);
CREATE INDEX IF NOT EXISTS idx_resp_assignee_time ON responsibilities(assignee_id, start_min);
CREATE INDEX IF NOT EXISTS idx_consents_request ON swap_consents(request_id);
CREATE INDEX IF NOT EXISTS idx_audit_request ON audit_events(request_id);
CREATE INDEX IF NOT EXISTS idx_audit_shift ON audit_events(shift_id);
CREATE INDEX IF NOT EXISTS idx_hist_shift ON assignment_history(shift_id);
CREATE INDEX IF NOT EXISTS idx_loan_person ON loan_requests(natural_person_id, status);
CREATE INDEX IF NOT EXISTS idx_loan_store ON loan_requests(home_store_id, recv_store_id);
CREATE INDEX IF NOT EXISTS idx_loan_appr_loan ON loan_approvals(loan_id);
CREATE INDEX IF NOT EXISTS idx_lp_loan ON local_persons(loan_id);
CREATE INDEX IF NOT EXISTS idx_lat_loan ON loan_access_tokens(loan_id);
CREATE INDEX IF NOT EXISTS idx_lt_store ON loan_tasks(store_id, status);
CREATE INDEX IF NOT EXISTS idx_plw_person ON person_loan_work(natural_person_id);
"""


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    iterations = 120_000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), iterations)
    return f"pbkdf2${iterations}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iterations_s, salt, expected = stored.split("$", 3)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iterations_s))
        return secrets.compare_digest(digest.hex(), expected)
    except Exception:
        return False


def new_id(prefix: str = "") -> str:
    return f"{prefix}{secrets.token_hex(8)}"


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def begin_immediate(conn: sqlite3.Connection) -> None:
    """进入立即写事务。

    Python sqlite3  legacy 隔离模式会在 DML 前隐式开事务；若同一连接此前已有
    未提交的简单写（例如演示剧本里先推进时钟），先落盘再开 IMMEDIATE，
    避免 “cannot start a transaction within a transaction”。
    """
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    """请求级连接；正常关闭。写事务由 service 层显式 BEGIN IMMEDIATE。"""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    # 轻量迁移：员工正式所属门店（基线库没有该列时补上；现有账号默认属于星桥社区店 store-1）
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(employees)").fetchall()}
    if "home_store_id" not in cols:
        conn.execute("ALTER TABLE employees ADD COLUMN home_store_id TEXT NOT NULL DEFAULT 'store-1'")
    conn.execute(
        "INSERT OR IGNORE INTO source_link_state(id,status,changed_clock_min) VALUES(1,'up',0)")
    conn.commit()


def reset_database() -> sqlite3.Connection:
    """删除并重建全部表（演示重置用）。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = connect()
    tables = [
        "audit_events", "sessions", "clock_state", "handovers", "assignment_history",
        "swap_consents", "swap_requests", "commitments", "responsibilities", "shifts",
        "skills", "posts", "stores", "employees",
        "person_loan_work", "loan_tasks", "loan_access_tokens", "local_persons",
        "loan_approvals", "loan_requests", "source_link_state",
    ]
    conn.execute("PRAGMA foreign_keys=OFF")
    for t in tables:
        conn.execute(f"DROP TABLE IF EXISTS {t}")
    conn.execute("PRAGMA foreign_keys=ON")
    init_schema(conn)
    return conn
