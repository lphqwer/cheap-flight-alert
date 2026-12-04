"""冒煙測試：透過 D1 HTTP API 寫入後再讀出。

只使用專用表 smoke_checks：建表 → 寫入一筆隨機值 → 讀出比對 → 刪表，不碰正式資料表。
需要環境變數 CF_ACCOUNT_ID、CF_D1_DATABASE_ID、CF_API_TOKEN。
執行：uv run python -m scripts.smoke.d1_http
"""

import sys
import uuid

from execution.price_check.repositories.d1_http_repository import D1HttpRepository


def main() -> int:
    marker = uuid.uuid4().hex
    try:
        repo = D1HttpRepository.from_env()
        repo.query("CREATE TABLE IF NOT EXISTS smoke_checks (marker TEXT PRIMARY KEY, created_at TEXT NOT NULL)")
        try:
            repo.query("INSERT INTO smoke_checks (marker, created_at) VALUES (?, datetime('now'))", [marker])
            rows = repo.query("SELECT marker, created_at FROM smoke_checks WHERE marker = ?", [marker])
        finally:
            repo.query("DROP TABLE IF EXISTS smoke_checks")
    except Exception as e:  # noqa: BLE001
        print(f"結論：不成立：{type(e).__name__}: {e}")
        return 1
    print(f"讀回：{rows}")
    if rows and rows[0]["marker"] == marker:
        print("結論：成立：D1 HTTP API 寫入後讀出一致（smoke_checks 已刪除）")
        return 0
    print("結論：不成立：讀回資料與寫入不一致")
    return 1


if __name__ == "__main__":
    sys.exit(main())
