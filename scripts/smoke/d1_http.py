"""冒煙測試：透過 D1 HTTP API 寫入後再讀出。

每次執行使用自己的專用表 smoke_checks_<隨機值>：建表 → 寫入 → 讀出比對 → 只刪除這張表，
不碰正式資料表，並行執行也不會互刪。
需要環境變數 CF_ACCOUNT_ID、CF_D1_DATABASE_ID、CF_API_TOKEN。
執行：uv run python -m scripts.smoke.d1_http
"""

import sys
import uuid

from execution.price_check.repositories.d1_http_repository import D1HttpRepository


def main() -> int:
    marker = uuid.uuid4().hex
    table = f"smoke_checks_{marker}"  # 只含 0-9a-f，可安全放進 SQL 識別字
    try:
        repo = D1HttpRepository.from_env()
        repo.query(f"CREATE TABLE {table} (marker TEXT PRIMARY KEY, created_at TEXT NOT NULL)")
        try:
            repo.query(f"INSERT INTO {table} (marker, created_at) VALUES (?, datetime('now'))", [marker])
            rows = repo.query(f"SELECT marker, created_at FROM {table} WHERE marker = ?", [marker])
        finally:
            repo.query(f"DROP TABLE IF EXISTS {table}")
    except Exception as e:  # noqa: BLE001
        print(f"結論：不成立：{type(e).__name__}: {e}")
        return 1
    print(f"讀回：{rows}")
    if rows and rows[0]["marker"] == marker:
        print(f"結論：成立：D1 HTTP API 寫入後讀出一致（{table} 已刪除）")
        return 0
    print("結論：不成立：讀回資料與寫入不一致")
    return 1


if __name__ == "__main__":
    sys.exit(main())
