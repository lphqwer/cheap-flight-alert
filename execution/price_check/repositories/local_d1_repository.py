"""本機 D1（wrangler ``--local --persist-to``）的 SQLite 檔；試跑（``--dry-run``）用，介面同 ``D1HttpRepository.query``。"""

import hashlib
import hmac
import sqlite3
import tomllib
from contextlib import closing
from pathlib import Path
from typing import Any

D1_DIR = Path("databases/v3/d1/miniflare-D1DatabaseObject")  # wrangler --persist-to "$PROJECT_DATA_ROOT/databases" 的存放位置
WRANGLER_TOML = Path(__file__).parents[3] / "backend" / "wrangler.toml"


def miniflare_file_name(database_id: str) -> str:
    """wrangler 本機 D1 的檔名：workerd ``idFromName(database_id)``，金鑰為 SHA-256(namespace 名稱)。"""
    key = hashlib.sha256(b"miniflare-D1DatabaseObject").digest()
    head = hmac.new(key, database_id.encode(), hashlib.sha256).digest()[:16]
    return (head + hmac.new(key, head, hashlib.sha256).digest()[:16]).hex() + ".sqlite"


def wrangler_database_id(toml_path: Path = WRANGLER_TOML) -> str:
    return tomllib.loads(toml_path.read_text(encoding="utf-8"))["d1_databases"][0]["database_id"]


class LocalD1Repository:
    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)

    @classmethod
    def from_data_root(cls, data_root: Path | str, database_id: str) -> "LocalD1Repository":
        """依 database_id 找 wrangler 正在用的那個檔；不存在就停止，不另建或改用其他檔。"""
        path = Path(data_root) / D1_DIR / miniflare_file_name(database_id)
        if not path.is_file():
            raise RuntimeError(f"找不到 database_id {database_id} 的本機 D1（{path}）；"
                               "請先以 wrangler d1 migrations apply --local --persist-to 建立")
        return cls(path)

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
