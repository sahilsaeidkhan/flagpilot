"""SQLite audit log: every plan, approval and API call result.

This is the proof behind "a human approved this". No secrets are
stored here, only what was planned, who approved what, and what
Flagsmith answered.
"""

import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    prompt TEXT NOT NULL,
    plan_json TEXT,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS run_meta (
    run_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (run_id, key)
);
"""


class Store:
    def __init__(self, path: str | Path = "flagpilot.db"):
        self.path = Path(path)
        # Uvicorn serves requests on worker threads, so the one connection
        # has to be usable from any of them.
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def create_run(self, run_id: str, prompt: str, created_at: str) -> None:
        self.conn.execute(
            "INSERT INTO runs (id, prompt, status, created_at) VALUES (?, ?, 'planned', ?)",
            (run_id, prompt, created_at),
        )
        self.conn.commit()

    def save_plan(self, run_id: str, plan_json: str) -> None:
        self.conn.execute("UPDATE runs SET plan_json = ? WHERE id = ?", (plan_json, run_id))
        self.conn.commit()

    def set_status(self, run_id: str, status: str) -> None:
        self.conn.execute("UPDATE runs SET status = ? WHERE id = ?", (status, run_id))
        self.conn.commit()

    def log(self, run_id: str, kind: str, detail: dict, created_at: str) -> None:
        self.conn.execute(
            "INSERT INTO audit (run_id, kind, detail, created_at) VALUES (?, ?, ?, ?)",
            (run_id, kind, json.dumps(detail), created_at),
        )
        self.conn.commit()

    def get_run(self, run_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT id, prompt, plan_json, status, created_at FROM runs WHERE id = ?",
            (run_id,),
        ).fetchone()
        if not row:
            return None
        return {
            "id": row[0], "prompt": row[1],
            "plan": json.loads(row[2]) if row[2] else None,
            "status": row[3], "created_at": row[4],
        }

    def set_meta(self, run_id: str, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO run_meta (run_id, key, value) VALUES (?, ?, ?)",
            (run_id, key, value),
        )
        self.conn.commit()

    def get_meta(self, run_id: str, key: str) -> str | None:
        row = self.conn.execute(
            "SELECT value FROM run_meta WHERE run_id = ? AND key = ?",
            (run_id, key),
        ).fetchone()
        return row[0] if row else None

    def audit_for(self, run_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT kind, detail, created_at FROM audit WHERE run_id = ? ORDER BY id",
            (run_id,),
        ).fetchall()
        return [{"kind": r[0], "detail": json.loads(r[1]), "created_at": r[2]} for r in rows]
