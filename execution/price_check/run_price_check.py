"""查價入口（GitHub Actions 執行）。

目前只是骨架：解析參數後結束；完整流程由 Ticket 05/06 實作。
執行：uv run python -m execution.price_check.run_price_check --slot morning [--dry-run]
"""

import argparse
import sys


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="便宜機票查價")
    parser.add_argument("--slot", required=True, choices=["morning", "evening"], help="查價時段")
    parser.add_argument("--dry-run", action="store_true", help="信件寫入 <Data Root>/temporary/outbox/，不寄信、不寫正式資料庫")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    print(f"run_price_check: slot={args.slot} dry_run={args.dry_run}（骨架，尚未實作查價流程）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
