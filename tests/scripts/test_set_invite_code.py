import os
import stat
import subprocess
import sys

from scripts import set_invite_code
from scripts.set_invite_code import invite_code_hash, update_sql


def test_hash_matches_documented_vector():
    # 與 AGENTS.md「邀請碼雜湊」的測試向量相同；Worker（WebCrypto HMAC-SHA256）必須算出同一值
    assert invite_code_hash("  test-invite ", "test-pepper") == (
        "43d67068c5aa8b56712b9e4d4044cf79d3cb668ce7c858b0db179cb157527562")


def test_update_sql_writes_trimmed_plaintext_and_hash_and_escapes_quotes():
    import sqlite3

    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE settings (id INTEGER PRIMARY KEY, invite_code TEXT, invite_code_hash TEXT, updated_at TEXT)")
    db.execute("INSERT INTO settings (id) VALUES (1)")
    db.execute(update_sql("  it's-x ", "test-pepper"))
    assert db.execute("SELECT invite_code, invite_code_hash FROM settings").fetchone() == (
        "it's-x", invite_code_hash("it's-x", "test-pepper"))


def test_main_keeps_plaintext_out_of_process_args_and_removes_sql_file(monkeypatch, tmp_path):
    # Review B-1：程序參數（/proc/<pid>/cmdline）其他本機帳號可讀，明文只能經權限 0600 的暫存檔交給 Wrangler
    code = "secret-invite-XYZ"
    monkeypatch.setattr(sys, "argv", ["set_invite_code.py", "--local"])
    monkeypatch.setenv("TOKEN_PEPPER", "test-pepper")
    monkeypatch.setenv("PROJECT_DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(set_invite_code.getpass, "getpass", lambda _prompt: code)
    seen = {}

    def fake_run(cmd, cwd):
        sql_file = cmd[cmd.index("--file") + 1]
        seen.update(cmd=cmd, file=sql_file, mode=stat.S_IMODE(os.stat(sql_file).st_mode), sql=open(sql_file).read())
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(set_invite_code.subprocess, "run", fake_run)
    assert set_invite_code.main() == 0
    assert not any(code in arg for arg in seen["cmd"])
    assert seen["sql"] == update_sql(code, "test-pepper")
    assert seen["mode"] == 0o600
    assert not os.path.exists(seen["file"])
