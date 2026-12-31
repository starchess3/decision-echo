"""SQLite 持久化层：决策档案 + 后悔应验记录。

决策一旦生成即落库（含完整预演结果），这样「查看档案」不再重复调用 LLM。
回访后把真实选择、后悔分、复盘一并写回同一条记录，形成「预测 → 应验」的闭环。
"""

import json
import os
import sqlite3
import uuid
from datetime import datetime, timedelta

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "decision_echo.db")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    id             TEXT PRIMARY KEY,
    created_at     TEXT NOT NULL,
    title          TEXT,
    option_a       TEXT,
    option_b       TEXT,
    user_values    TEXT,          -- JSON array
    result         TEXT,          -- 完整预演结果 JSON
    revisit_days   INTEGER NOT NULL DEFAULT 30,
    revisit_due    TEXT,          -- 计划回访时间（软提醒，不强制）
    status         TEXT NOT NULL DEFAULT 'pending',  -- pending | revisited
    chosen_path    TEXT,          -- 'A' | 'B'
    overall_regret INTEGER,       -- 0-10 总体后悔
    regret_scores  TEXT,          -- JSON: {维度名: 0-10}
    would_switch   INTEGER,       -- 0/1 若能重来是否换路
    regret_lean    TEXT,          -- action/inaction/mixed/none：行动 vs 不行动后悔
    reflection     TEXT,          -- 回访自述
    accuracy       TEXT,          -- JSON 计分卡
    summary        TEXT,          -- AI 应验复盘
    revisited_at   TEXT
);

CREATE TABLE IF NOT EXISTS user_profile (
    id            INTEGER PRIMARY KEY CHECK (id = 1),  -- 单行
    nickname      TEXT,
    age_range     TEXT,
    role          TEXT,
    risk          TEXT,
    personality   TEXT,          -- JSON array 性格标签
    stable_values TEXT,          -- JSON array 长期价值观
    education     TEXT,          -- 学历
    major         TEXT,          -- 专业/方向
    skills        TEXT,          -- JSON array 技能
    work_history  TEXT,          -- JSON array {company,title,duration,note}
    stage         TEXT,          -- 当前处境自述
    updated_at    TEXT
);
"""


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _conn():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init():
    with _conn() as c:
        c.executescript(_SCHEMA)
        # 轻量迁移：为旧库补新增列（幂等）
        cols = [r[1] for r in c.execute("PRAGMA table_info(decisions)").fetchall()]
        if "regret_lean" not in cols:
            c.execute("ALTER TABLE decisions ADD COLUMN regret_lean TEXT")


def _row_to_dict(row):
    if row is None:
        return None
    d = dict(row)
    for k in ("user_values", "result", "regret_scores", "accuracy"):
        if d.get(k):
            try:
                d[k] = json.loads(d[k])
            except (json.JSONDecodeError, TypeError):
                pass
    d["would_switch"] = bool(d.get("would_switch"))
    return d


def create_decision(result, revisit_days=30):
    """落一条新决策，返回带 id 的公开信息。"""
    parsed = result.get("parsed", {})
    created_at = _now()
    due = (datetime.now() + timedelta(days=revisit_days)).isoformat(timespec="seconds")
    row_id = uuid.uuid4().hex
    with _conn() as c:
        c.execute(
            "INSERT INTO decisions (id, created_at, title, option_a, option_b, "
            "user_values, result, revisit_days, revisit_due, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')",
            (
                row_id,
                created_at,
                parsed.get("decision_title", "未命名决策"),
                (parsed.get("option_a") or {}).get("label", "A"),
                (parsed.get("option_b") or {}).get("label", "B"),
                json.dumps(parsed.get("user_values", []), ensure_ascii=False),
                json.dumps(result, ensure_ascii=False),
                revisit_days,
                due,
            ),
        )
    return {"id": row_id, "revisit_due": due}


def list_decisions():
    """档案列表：只取摘要字段，不取完整 result（省流量）。"""
    with _conn() as c:
        rows = c.execute(
            "SELECT id, created_at, title, option_a, option_b, status, chosen_path, "
            "revisit_due, overall_regret, revisited_at "
            "FROM decisions ORDER BY created_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_decision(decision_id):
    with _conn() as c:
        row = c.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
    return _row_to_dict(row)


def delete_decision(decision_id):
    with _conn() as c:
        cur = c.execute("DELETE FROM decisions WHERE id = ?", (decision_id,))
    return cur.rowcount > 0


def save_revisit(decision_id, chosen_path, overall_regret, regret_scores,
                 would_switch, regret_lean, reflection, accuracy, summary):
    with _conn() as c:
        cur = c.execute(
            "UPDATE decisions SET status='revisited', chosen_path=?, overall_regret=?, "
            "regret_scores=?, would_switch=?, regret_lean=?, reflection=?, accuracy=?, summary=?, "
            "revisited_at=? WHERE id=?",
            (
                chosen_path,
                overall_regret,
                json.dumps(regret_scores, ensure_ascii=False),
                1 if would_switch else 0,
                regret_lean,
                reflection,
                json.dumps(accuracy, ensure_ascii=False),
                summary,
                _now(),
                decision_id,
            ),
        )
    return cur.rowcount > 0


def revisited_decisions():
    """返回所有已应验的完整记录（供画像计算）。"""
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM decisions WHERE status='revisited' ORDER BY revisited_at ASC"
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


# --------------------------------------------------------------------------
# 用户个人信息（供预演锚定「你是谁」，替代每次推断）
# --------------------------------------------------------------------------
def get_user_profile():
    with _conn() as c:
        row = c.execute("SELECT * FROM user_profile WHERE id = 1").fetchone()
    if row is None:
        return None
    d = dict(row)
    for k in ("personality", "stable_values", "skills"):
        if d.get(k):
            try:
                d[k] = json.loads(d[k])
            except (json.JSONDecodeError, TypeError):
                d[k] = []
        else:
            d[k] = []
    if d.get("work_history"):
        try:
            d["work_history"] = json.loads(d["work_history"])
        except (json.JSONDecodeError, TypeError):
            d["work_history"] = []
    else:
        d["work_history"] = []
    return d


def save_user_profile(data):
    with _conn() as c:
        c.execute(
            "INSERT INTO user_profile "
            "(id, nickname, age_range, role, risk, personality, stable_values, "
            "education, major, skills, work_history, stage, updated_at) "
            "VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET "
            "nickname=excluded.nickname, age_range=excluded.age_range, role=excluded.role, "
            "risk=excluded.risk, personality=excluded.personality, stable_values=excluded.stable_values, "
            "education=excluded.education, major=excluded.major, skills=excluded.skills, "
            "work_history=excluded.work_history, stage=excluded.stage, updated_at=excluded.updated_at",
            (
                data.get("nickname", ""),
                data.get("age_range", ""),
                data.get("role", ""),
                data.get("risk", ""),
                json.dumps(data.get("personality", []) or [], ensure_ascii=False),
                json.dumps(data.get("stable_values", []) or [], ensure_ascii=False),
                data.get("education", ""),
                data.get("major", ""),
                json.dumps(data.get("skills", []) or [], ensure_ascii=False),
                json.dumps(data.get("work_history", []) or [], ensure_ascii=False),
                data.get("stage", ""),
                _now(),
            ),
        )


def clear_user_profile():
    with _conn() as c:
        c.execute("DELETE FROM user_profile WHERE id = 1")


def clear_all():
    """清空所有决策与个人信息（用于演示/重置）。"""
    with _conn() as c:
        c.execute("DELETE FROM decisions")
        c.execute("DELETE FROM user_profile")


def all_decisions_full():
    """返回所有决策的完整记录（用于导出演示数据）。"""
    with _conn() as c:
        rows = c.execute("SELECT * FROM decisions ORDER BY created_at ASC").fetchall()
    return [_row_to_dict(r) for r in rows]


def insert_decision_raw(row):
    """按完整行插入一条决策（用于演示种子数据）。row 的键需与列名一致。"""
    cols = ["id", "created_at", "title", "option_a", "option_b", "user_values", "result",
            "revisit_days", "revisit_due", "status", "chosen_path", "overall_regret",
            "regret_scores", "would_switch", "regret_lean", "reflection", "accuracy",
            "summary", "revisited_at"]
    row = dict(row)
    for k in ("user_values", "result", "regret_scores", "accuracy"):
        if isinstance(row.get(k), (dict, list)):
            row[k] = json.dumps(row[k], ensure_ascii=False)
    if row.get("would_switch") is not None:
        row["would_switch"] = 1 if row["would_switch"] else 0
    with _conn() as c:
        c.execute(
            f"INSERT OR REPLACE INTO decisions ({','.join(cols)}) "
            f"VALUES ({','.join(['?'] * len(cols))})",
            [row.get(k) for k in cols],
        )
