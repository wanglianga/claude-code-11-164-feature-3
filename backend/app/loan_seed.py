"""跨店借调子系统的虚构种子世界（feature-3）。

在基线“星桥社区店 store-1”之外增加：
- 隔壁门店「星桥邻里店 store-2」，两店固定单程路程 20 分钟（题目固定旅途分钟）；
- 邻店主管 S004 陆鸣、邻店现场负责人 S005 江栎（正式所属门店均为 store-2）；
- 邻店岗位与主角们的邻店岗位资格；
- 50 名批量借调员工 L001–L050（正式所属 store-1，各有一个周一 09–17 已发布原班），
  供“获批 50 人、实际到店 10 人”的规模剧本使用；他们是真实自然人，不是临时档案；
- 接收店本地任务系统的任务池。

所有账号密码仍为 demo1234（批量员工也可登录，用于以本人身份完成接入协议动作）。
"""
from __future__ import annotations

import sqlite3

from .db import hash_password, new_id
from .serializers import scope_hash
from .timeutil import at

DEMO_PASSWORD = "demo1234"

LOAN_STORE = (
    "store-2", "星桥邻里店（隔壁店）", "XQ-02",
    "虚构市星桥区梧桐路 21 号（与星桥社区店梧桐路 17 号相距固定 20 分钟路程）",
    "跨店借调接收门店模拟；借调批准仅限本次岗位时段，不授予全店权限。",
)

# (id, 工号, 姓名, 角色, 正式所属门店)
LOAN_EMPLOYEES = [
    ("emp-rzhou", "S004", "陆鸣（邻店主管）", "supervisor", "store-2"),
    ("emp-rlead", "S005", "江栎（邻店现场负责人）", "lead", "store-2"),
]

LOAN_POSTS = [
    ("post2-cash", "store-2", "CASH2", "邻店收银岗"),
    ("post2-kitchen", "store-2", "KITCHEN2", "邻店后厨岗"),
    ("post2-floor", "store-2", "FLOOR2", "邻店理货岗"),
    ("post2-lead", "store-2", "LEAD2", "邻店值班主管岗"),
]

# 主角在接收店岗位的资格（长期有效，便于完整走查；撤销用例通过接口/改技能即时收回）
HERO_RECV_SKILLS = [
    ("emp-a", "post2-cash", "沈一具备邻店收银资格"),
    ("emp-b", "post2-kitchen", "韩二具备邻店后厨资格"),
    ("emp-c", "post2-floor", "楚三具备邻店理货资格"),
    ("emp-d", "post2-kitchen", "孟四具备邻店后厨资格"),
    ("emp-e", "post2-cash", "许五具备邻店收银资格"),
    ("emp-rzhou", "post2-lead", "邻店主管"),
    ("emp-rzhou", "post2-cash", "邻店主管可兼收银"),
    ("emp-rlead", "post2-lead", "邻店现场负责人"),
    ("emp-rlead", "post2-floor", "邻店现场负责人可兼理货"),
]

BATCH_COUNT = 50

# 接收店任务池（普通任务，未绑定借调案；时段与批量剧本一致，方便页面直接演示）
SEED_LOAN_TASKS = [
    ("lt-seed-cash-1", "LT-001", "post2-cash", "邻店午间收银台支援", at(0, 10), at(0, 12)),
    ("lt-seed-kitchen-1", "LT-002", "post2-kitchen", "邻店后厨午间备餐", at(0, 11), at(0, 13)),
    ("lt-seed-floor-1", "LT-003", "post2-floor", "邻店周二理货上架", at(1, 9), at(1, 11)),
    ("lt-seed-cash-2", "LT-004", "post2-cash", "邻店周一晚高峰收银", at(0, 17), at(0, 19)),
]


def batch_employee_id(i: int) -> str:
    return f"emp-batch-{i:02d}"


def batch_employee_no(i: int) -> str:
    return f"L{i:03d}"


def seed_loan_world(conn: sqlite3.Connection) -> None:
    """写入借调世界基础数据。调用方负责事务提交（与 seed_all 同一事务）。"""
    pw_hash = hash_password(DEMO_PASSWORD)
    salt = pw_hash.split("$")[2]

    conn.execute(
        "INSERT INTO stores(id,name,code,address,note) VALUES(?,?,?,?,?)", LOAN_STORE)

    for eid, no, name, role, home_store in LOAN_EMPLOYEES:
        conn.execute(
            "INSERT INTO employees(id,employee_no,name,role,password_hash,password_salt,home_store_id) "
            "VALUES(?,?,?,?,?,?,?)",
            (eid, no, name, role, pw_hash, salt, home_store),
        )

    for pid, sid, code, name in LOAN_POSTS:
        conn.execute("INSERT INTO posts(id,store_id,code,name) VALUES(?,?,?,?)", (pid, sid, code, name))

    skill_i = 0
    for eid, pid, note in HERO_RECV_SKILLS:
        skill_i += 1
        conn.execute(
            "INSERT INTO skills(id,employee_id,post_id,valid_from_min,valid_to_min,note,created_clock_min) "
            "VALUES(?,?,?,?,?,?,?)",
            (f"sk-ln-{skill_i:02d}", eid, pid, 0, None, note, at(0, 7)),
        )

    # 50 名批量借调员工：自然人档案在 employees（正式归属 store-1），各有一个周一 09–17 已发布原班
    for i in range(1, BATCH_COUNT + 1):
        eid = batch_employee_id(i)
        no = batch_employee_no(i)
        name = f"借调员{i:02d}"
        conn.execute(
            "INSERT INTO employees(id,employee_no,name,role,password_hash,password_salt,home_store_id) "
            "VALUES(?,?,?, 'employee',?,?, 'store-1')",
            (eid, no, name, pw_hash, salt),
        )
        conn.execute(
            "INSERT INTO skills(id,employee_id,post_id,valid_from_min,valid_to_min,note,created_clock_min) "
            "VALUES(?,?, 'post-cash',0,NULL,'原店收银长期资格（批量借调员）',?)",
            (f"sk-bh-{i:02d}", eid, at(0, 7)),
        )
        conn.execute(
            "INSERT INTO skills(id,employee_id,post_id,valid_from_min,valid_to_min,note,created_clock_min) "
            "VALUES(?,?, 'post2-cash',0,NULL,'接收店邻店收银资格（批量借调演练）',?)",
            (f"sk-br-{i:02d}", eid, at(0, 7)),
        )
        sid = f"sh-batch-{i:02d}"
        code = f"W1-BATCH-{i:02d}"
        s, e = at(0, 9), at(0, 17)
        conn.execute(
            "INSERT INTO shifts(id,code,store_id,post_id,assignee_id,start_min,end_min,status,version,"
            "created_clock_min,updated_clock_min) VALUES(?,?, 'store-1','post-cash',?,?,?, 'published',1,?,?)",
            (sid, code, eid, s, e, at(0, 7), at(0, 7)),
        )
        h = scope_hash("store-1", "post-cash", s, e)
        conn.execute(
            "INSERT INTO responsibilities(shift_id,store_id,post_id,assignee_id,start_min,end_min,"
            "source,source_ref,published_clock_min) VALUES(?,'store-1','post-cash',?,?,?, 'seed_publish','seed',?)",
            (sid, eid, s, e, at(0, 7)),
        )
        conn.execute(
            "INSERT INTO commitments(id,shift_id,employee_id,scope_hash,status,source,confirmed_clock_min) "
            "VALUES(?, ?, ?, ?, 'confirmed','manual',?)",
            (f"cmt-{sid}", sid, eid, h, at(0, 7)),
        )
        conn.execute(
            "INSERT INTO assignment_history(id,shift_id,employee_id,old_employee_id,change_type,"
            "ref_type,ref_id,operation_id,clock_min,note) VALUES(?, ?, ?, NULL,'initial_publish',"
            "'seed','seed','op-seed', ?, '批量借调员原班首次发布')",
            (new_id("his-"), sid, eid, at(0, 7)),
        )

    for tid, code, pid, title, s, e in SEED_LOAN_TASKS:
        conn.execute(
            "INSERT INTO loan_tasks(id,code,store_id,post_id,title,start_min,end_min,owner_id,status,"
            "created_clock_min) VALUES(?,?,'store-2',?,?,?,?,'emp-rlead','open',?)",
            (tid, code, pid, title, s, e, at(0, 8)),
        )
