"""以 Cloudflare D1 HTTP API 執行 SQL（查價程式在 GitHub Actions 存取 D1 的唯一入口）。"""

import json
import os
import urllib.error
import urllib.request
from typing import Any

API_BASE = "https://api.cloudflare.com/client/v4"


class D1Error(RuntimeError):
    """D1 HTTP API 回報失敗；訊息不含 API token。"""


class D1HttpRepository:
    def __init__(self, account_id: str, database_id: str, api_token: str, timeout: float = 30) -> None:
        self._url = f"{API_BASE}/accounts/{account_id}/d1/database/{database_id}/query"
        self._token = api_token
        self._timeout = timeout

    @classmethod
    def from_env(cls) -> "D1HttpRepository":
        missing = [k for k in ("CF_ACCOUNT_ID", "CF_D1_DATABASE_ID", "CF_API_TOKEN") if not os.environ.get(k)]
        if missing:
            raise D1Error(f"缺少環境變數：{', '.join(missing)}")
        return cls(os.environ["CF_ACCOUNT_ID"], os.environ["CF_D1_DATABASE_ID"], os.environ["CF_API_TOKEN"])

    def query(self, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        """執行單一 SQL（以 ? 綁定參數），回傳結果列。"""
        request = urllib.request.Request(
            self._url,
            data=json.dumps({"sql": sql, "params": params or []}).encode(),
            headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                body = json.load(response)
        except urllib.error.HTTPError as e:
            raise D1Error(f"D1 HTTP {e.code}: {e.read().decode(errors='replace')[:500]}") from e
        except urllib.error.URLError as e:
            raise D1Error(f"D1 連線失敗：{e.reason}") from e
        if not body.get("success") or not body.get("result") or not body["result"][0].get("success", True):
            raise D1Error(f"D1 查詢失敗：{body.get('errors') or body}")
        return body["result"][0].get("results") or []
