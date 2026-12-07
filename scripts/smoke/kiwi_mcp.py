"""冒煙測試：直接以 MCP 協定呼叫 https://mcp.kiwi.com 的 search-flight。

執行：uv run python -m scripts.smoke.kiwi_mcp [--save-fixtures tests/price_check/fixtures]
結論印在最後一行；成立 exit 0，不成立 exit 1。
"""

import argparse
import asyncio
import json
import sys
import time
from datetime import date, timedelta
from pathlib import Path

from mcp import Client

KIWI_MCP_URL = "https://mcp.kiwi.com"


async def search(args: dict) -> tuple[list[str], dict | None, bool]:
    async with Client(KIWI_MCP_URL, read_timeout_seconds=90) as client:
        result = await client.call_tool("search-flight", args)
    texts = [c.text for c in result.content if getattr(c, "text", None)]
    return texts, result.structured_content, bool(result.is_error)


def has_itineraries(texts: list[str], structured: dict | None, is_error: bool) -> bool:
    """至少有一筆行程才算有效回應；沒有 structured 時解析第一個文字區塊的 JSON，格式不明一律視為無效。"""
    if is_error:
        return False
    body = structured
    if body is None and texts:
        try:
            body = json.loads(texts[0])
        except ValueError:
            return False
    items = body.get("itineraries") if isinstance(body, dict) else None
    return isinstance(items, list) and len(items) > 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--origin", default="TPE")
    parser.add_argument("--destination", default="NRT")
    parser.add_argument("--save-fixtures", type=Path, help="把真實回應存成 JSON fixture")
    args = parser.parse_args()
    out = date.today() + timedelta(days=21)
    back = out + timedelta(days=5)
    tool_args = {
        "flyFrom": args.origin, "flyTo": args.destination,
        "departureDate": out.strftime("%d/%m/%Y"), "returnDate": back.strftime("%d/%m/%Y"),
        "currency": "TWD", "locale": "en", "adults": 1, "cabinClass": "M",
    }
    print(f"search-flight 參數：{json.dumps(tool_args, ensure_ascii=False)}")
    try:
        t0 = time.monotonic()
        texts, structured, is_error = asyncio.run(search(tool_args))
        print(f"耗時 {time.monotonic() - t0:.1f}s，is_error={is_error}，文字區塊 {len(texts)} 個，structured={'有' if structured else '無'}")
    except Exception as e:  # noqa: BLE001 — 冒煙測試要把任何失敗轉成明確結論
        print(f"結論：不成立：MCP 呼叫失敗 {type(e).__name__}: {e}")
        return 1

    ok = has_itineraries(texts, structured, is_error)
    body = structured if structured is not None else texts
    print("回應摘要（前 1500 字）：")
    print(json.dumps(body, ensure_ascii=False)[:1500])
    if args.save_fixtures:
        args.save_fixtures.mkdir(parents=True, exist_ok=True)
        path = args.save_fixtures / "kiwi_search_flight_roundtrip.json"
        if structured is not None:  # 精簡：只留前 3 筆行程；文字區塊與 structured 內容重複，不另存
            structured = {**structured, "itineraries": structured.get("itineraries", [])[:3]}
            texts = []
        path.write_text(json.dumps({"arguments": tool_args, "is_error": is_error, "content_text": texts,
                                    "structured_content": structured}, ensure_ascii=False, indent=1))
        print(f"fixture 已存到 {path}")
    if not ok:
        print("結論：不成立：Kiwi 回傳錯誤、空回應或沒有任何行程")
        return 1
    print("結論：成立：Kiwi search-flight 回傳行程")
    return 0


if __name__ == "__main__":
    sys.exit(main())
