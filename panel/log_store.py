"""
日志持久化 —— SQLite 存储，每条 yield 消息当一条记录存。
脚本崩了 Ctrl+C 了，打开面板历史全部在。
"""

import json
import sqlite3
import threading
import time
from pathlib import Path

from touken.runtime_paths import LOG_DIR


class LogStore:
    """线程安全的日志持久化存储"""

    def __init__(self, db_path: str | Path = None):
        if db_path is None:
            db_path = LOG_DIR / "maamaru_logs.db"
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        """每个线程拿自己的连接（SQLite 连接不是线程安全的）"""
        if not hasattr(self._local, "conn") or self._local.conn is None:
            conn = sqlite3.connect(str(self._db_path))
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn
        return self._local.conn

    def _init_db(self):
        conn = self._get_conn()
        conn.execute("""
            CREATE TABLE IF NOT EXISTS logs (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                ts          REAL    NOT NULL,
                run_id      TEXT    NOT NULL,
                script      TEXT    NOT NULL,
                message     TEXT    NOT NULL
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_logs_ts ON logs(ts DESC)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_logs_run ON logs(run_id)
        """)
        conn.commit()

    def append(self, run_id: str, script: str, message: str):
        """追加一条日志"""
        conn = self._get_conn()
        conn.execute(
            "INSERT INTO logs (ts, run_id, script, message) VALUES (?, ?, ?, ?)",
            (time.time(), run_id, script, message),
        )
        conn.commit()

    def raid_progress_messages(self, run_id: str) -> list[str]:
        """Persisted round boundaries, including legacy runs before recovery existed."""
        return [row[0] for row in self._get_conn().execute(
            "SELECT message FROM logs WHERE run_id = ? AND "
            "(message LIKE '[RAID] 第 % 圈结束' OR "
            "message LIKE '[RAID] ===== 第 %' OR "
            "message LIKE '%已手动停止%' OR message LIKE '%看门狗已处决%') "
            "ORDER BY id", (run_id,)).fetchall()]

    def get_recent(self, limit: int = 100, after_id: int = 0,
                   run_id: str | None = None, *, server: str = "",
                   chronological: bool = False) -> list[dict]:
        """获取最近日志，支持增量拉取（after_id）和按 run 回看（run_id）。"""
        conn = self._get_conn()
        conditions = []
        args = []
        if run_id:
            conditions.append("run_id = ?")
            args.append(run_id)
            limit = max(1, min(int(limit), 5000))
        if server == "jp":
            conditions.append("script GLOB 'jp-*'")
        elif server == "cn":
            conditions.append("script NOT GLOB 'jp-*'")
        ascending = bool(run_id or after_id > 0 or chronological)
        if ascending:
            conditions.append("id > ?")
            args.append(after_id)
        where = "WHERE " + " AND ".join(conditions) if conditions else ""
        order = "ASC" if ascending else "DESC"
        rows = conn.execute(
            f"SELECT id, ts, run_id, script, message FROM logs {where} ORDER BY id {order} LIMIT ?",
            (*args, limit),
        ).fetchall()
        if not ascending:
            rows.reverse()
        return [
            {
                "id": row[0],
                "ts": row[1],
                "run_id": row[2],
                "script": row[3],
                "message": row[4],
            }
            for row in rows
        ]

    def get_last_id(self) -> int:
        """获取最新日志 ID（用于增量拉取）"""
        conn = self._get_conn()
        row = conn.execute("SELECT MAX(id) FROM logs").fetchone()
        return row[0] or 0

    def close(self):
        """关掉本线程的 SQLite 连接（测试清理临时库时用，Windows 不放文件锁）。"""
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            self._local.conn = None
            try:
                conn.close()
            except Exception:
                pass


# 全局单例
_store: LogStore | None = None
_lock = threading.Lock()


def get_store() -> LogStore:
    global _store
    if _store is None:
        with _lock:
            if _store is None:
                _store = LogStore()
    return _store
