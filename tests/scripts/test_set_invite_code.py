from scripts.set_invite_code import invite_code_hash


def test_hash_matches_documented_vector():
    # 與 AGENTS.md「邀請碼雜湊」的測試向量相同；Worker（WebCrypto HMAC-SHA256）必須算出同一值
    assert invite_code_hash("  test-invite ", "test-pepper") == (
        "43d67068c5aa8b56712b9e4d4044cf79d3cb668ce7c858b0db179cb157527562")
