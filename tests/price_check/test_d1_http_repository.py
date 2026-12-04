import io
import json
import urllib.error

import pytest

from execution.price_check.repositories import d1_http_repository as mod
from execution.price_check.repositories.d1_http_repository import D1Error, D1HttpRepository


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_query_posts_sql_with_params_and_returns_rows(monkeypatch):
    sent = {}

    def fake_urlopen(request, timeout):
        sent.update(url=request.full_url, auth=request.get_header("Authorization"), body=json.loads(request.data))
        return FakeResponse(json.dumps({"success": True, "errors": [], "result": [
            {"success": True, "results": [{"marker": "x"}], "meta": {}}]}).encode())

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    rows = D1HttpRepository("acc", "db", "tok").query("SELECT ? AS marker", ["x"])

    assert rows == [{"marker": "x"}]
    assert sent == {"url": "https://api.cloudflare.com/client/v4/accounts/acc/d1/database/db/query",
                    "auth": "Bearer tok", "body": {"sql": "SELECT ? AS marker", "params": ["x"]}}


def test_http_error_raises_d1error_without_token(monkeypatch):
    def fake_urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, io.BytesIO(b'{"errors":[{"code":10000}]}'))

    monkeypatch.setattr(mod.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(D1Error) as info:
        D1HttpRepository("acc", "db", "secret-token").query("SELECT 1")
    assert "403" in str(info.value) and "secret-token" not in str(info.value)


def test_from_env_reports_missing_variables(monkeypatch):
    for key in ("CF_ACCOUNT_ID", "CF_D1_DATABASE_ID", "CF_API_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(D1Error, match="CF_ACCOUNT_ID"):
        D1HttpRepository.from_env()
