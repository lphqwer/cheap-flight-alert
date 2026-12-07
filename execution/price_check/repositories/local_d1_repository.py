"""本機 D1（wrangler ``--local --persist-to``）的 SQLite 檔；試跑（``--dry-run``）用，介面同 ``D1HttpRepository.query``。"""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

D1_DIR = Path("databases/v3/d1/miniflare-D1DatabaseObject")  # wrangler --persist-to "$PROJECT_DATA_ROOT/databases" 的存放位置


class LocalD1Repository:
    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)

    @classmethod
    def from_data_root(cls, data_root: Path | str) -> "LocalD1Repository":
        files = [p for p in (Path(data_root) / D1_DIR).glob("*.sqlite") if p.name != "metadata.sqlite"]
        if not files:
            raise RuntimeError(f"{Path(data_root) / D1_DIR} 沒有本機 D1 檔；請先以 wrangler d1 migrations apply --local --persist-to 建立")
        # shortcut: wrangler 以 database_id 衍生檔名，換過 id 會留下舊檔；取最近修改者（wrangler 正在用的那個）
        return cls(max(files, key=lambda p: p.stat().st_mtime))

    @property
    def path(self) -> Path:
        return self._path

    def query(self, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self._path)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")  # 與 D1 相同
            rows = [dict(r) for r in conn.execute(sql, params or [])]
            conn.commit()
            return rows
