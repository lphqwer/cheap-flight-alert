import sqlite3

import scripts.smoke.d1_http as smoke


class SqliteRepo:
    """以 SQLite 模擬 D1 HTTP API；所有冒煙執行共用同一個資料庫。"""

    def __init__(self, conn, on_insert=None):
        self.conn, self.on_insert = conn, on_insert

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, params or [])
        rows = cur.fetchall()
        if sql.startswith("INSERT") and self.on_insert:
            hook, self.on_insert = self.on_insert, None
            hook()  # 第一次執行寫入後、讀回前，第二次執行從頭跑完（含清理）
        cols = [c[0] for c in cur.description or []]
        return [dict(zip(cols, row)) for row in rows]


def test_interleaved_runs_do_not_drop_each_others_table(monkeypatch):
    conn = sqlite3.connect(":memory:")
    results = []
    repos = iter([SqliteRepo(conn, on_insert=lambda: results.append(smoke.main())), SqliteRepo(conn)])
    monkeypatch.setattr(smoke.D1HttpRepository, "from_env", classmethod(lambda cls: next(repos)))

    results.append(smoke.main())

    assert results == [0, 0]
    assert conn.execute("SELECT count(*) FROM sqlite_master WHERE type = 'table'").fetchone() == (0,)
