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
