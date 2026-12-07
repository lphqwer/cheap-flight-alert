"""管理者設定邀請碼：D1 settings 同時寫入雜湊（訂閱驗證用）與明文（只供登入後的後台顯示與複製）。
與後台「更換邀請碼」寫入相同的兩個欄位；明文不寫進 Log、程序參數或具名檔，只經匿名記憶體檔（Linux memfd）交給 Wrangler。
需在 Linux（含 WSL）執行。

雜湊（Worker 驗證時必須相同，見 AGENTS.md「邀請碼雜湊」）：
  hex( HMAC-SHA256( key = TOKEN_PEPPER 的 UTF-8, message = 去除前後空白後的邀請碼 UTF-8 ) )，小寫 64 字元

執行（在 Code Root）：
  uv run python scripts/set_invite_code.py --local    # 本機模擬 D1（PROJECT_DATA_ROOT/databases）
  uv run python scripts/set_invite_code.py --remote   # 正式 D1（需已 wrangler login）
邀請碼以不回顯方式輸入；TOKEN_PEPPER 取自環境變數，未設定時同樣以不回顯方式輸入。
"""

import argparse
import getpass
import hashlib
import hmac
import os
import subprocess
import sys
from pathlib import Path

DB_NAME = "cheap-flight-alert"
BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"


def invite_code_hash(code: str, pepper: str) -> str:
    return hmac.new(pepper.encode(), code.strip().encode(), hashlib.sha256).hexdigest()


def update_sql(code: str, pepper: str) -> str:
    """明文存去除前後空白後的值（與後台換碼相同）；SQL 字面值中的 ' 寫成 ''。"""
    plain = code.strip().replace("'", "''")
    digest = invite_code_hash(code, pepper)  # 只含 0-9a-f
    return (f"UPDATE settings SET invite_code = '{plain}', invite_code_hash = '{digest}', "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = 1")


def main() -> int:
    parser = argparse.ArgumentParser(description="設定邀請碼（D1 寫入雜湊與供後台顯示的明文）")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--local", action="store_true", help="寫入本機模擬 D1")
    target.add_argument("--remote", action="store_true", help="寫入正式 D1")
    args = parser.parse_args()

    pepper = os.environ.get("TOKEN_PEPPER") or getpass.getpass("TOKEN_PEPPER（不回顯）：")
    code = getpass.getpass("新邀請碼（不回顯）：")
    if not pepper or not code.strip():
        print("TOKEN_PEPPER 與邀請碼都不可空白", file=sys.stderr)
        return 1
    if getpass.getpass("再輸入一次邀請碼：").strip() != code.strip():
        print("兩次輸入的邀請碼不同", file=sys.stderr)
        return 1

    cmd = ["npx", "wrangler", "d1", "execute", DB_NAME]
    if args.local:
        data_root = os.environ.get("PROJECT_DATA_ROOT")
        if not data_root:
            print("--local 需要環境變數 PROJECT_DATA_ROOT", file=sys.stderr)
            return 1
        cmd += ["--local", "--persist-to", str(Path(data_root) / "databases")]
    else:
        cmd += ["--remote"]
    # 明文不放進程序參數（其他本機帳號可讀），也不落成具名檔：寫進匿名記憶體檔（memfd），程序結束（含被強制終止）即由核心回收。
    # Wrangler 會多次開啟 --file（先讀 15 bytes 檢查、再整份讀；--remote 另算 md5 再上傳），管線不可行；
    # 經 npx 啟動的 node 不繼承額外 fd，故給 /proc/<本程序>/fd/N（只有同一使用者能開啟）。
    fd = os.memfd_create("invite_code_sql")
    try:
        with open(fd, "w", closefd=False) as f:
            f.write(update_sql(code, pepper))
        result = subprocess.run(cmd + ["--file", f"/proc/{os.getpid()}/fd/{fd}"], cwd=BACKEND_DIR)
    finally:
        os.close(fd)
    if result.returncode == 0:
        print("邀請碼已寫入 settings（invite_code、invite_code_hash）")
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
