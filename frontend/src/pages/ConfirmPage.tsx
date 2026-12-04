import { useEffect, useState } from "react";
import { confirmSubscription, type ApiResult } from "../api/public_api";

// 確認連結只能用一次：同一 token 只呼叫一次 API（StrictMode 開發模式會重跑 effect）
const pending = new Map<string, Promise<ApiResult>>();

export default function ConfirmPage() {
  const token = new URLSearchParams(location.search).get("token") ?? "";
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null);

  useEffect(() => {
    if (!pending.has(token)) pending.set(token, confirmSubscription(token));
    pending
      .get(token)!
      .then(({ status, body }) => setResult({ ok: status === 200, message: body.message ?? `確認失敗（${status}）` }))
      .catch(() => setResult({ ok: false, message: "網路連線失敗，請稍後重新整理。" }));
  }, [token]);

  return (
    <main className="page">
      <h1>確認訂閱</h1>
      {!result ? <p>確認中…</p> : <p className={result.ok ? "notice" : "error"}>{result.message}</p>}
      <p>
        <a href="/">回到訂閱頁</a>
      </p>
    </main>
  );
}
