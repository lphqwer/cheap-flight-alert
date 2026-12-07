// 管理訂閱：/manage?token=<token>；加 &action=unsubscribe 時先顯示取消訂閱確認
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { taiwanDate, validateConditions, withoutUnavailableDestinations, type FieldError, type SubscriptionConditions } from "../../../shared/subscription_validation";
import { call, getOptions, type PublicOptions } from "../api/public_api";
import ConditionsFields, { conditionsInput, formFromConditions, validationContext, type ConditionsForm } from "../components/ConditionsFields";

interface Managed {
  email: string;
  status: "pending" | "active" | "disabled" | "unsubscribed";
  conditions: SubscriptionConditions;
}

const STATUS_TEXT: Record<Exclude<Managed["status"], "active">, string> = {
  pending: "此訂閱尚未確認，請先到信箱點確認連結。",
  disabled: "此訂閱已被管理者停用。",
  unsubscribed: "已取消訂閱，之後不會再收到通知信。",
};

export default function ManagePage() {
  const params = new URLSearchParams(location.search);
  const token = params.get("token") ?? "";
  const api = `/api/manage?token=${encodeURIComponent(token)}`;
  const [options, setOptions] = useState<PublicOptions | null>(null);
  const [clockOffset, setClockOffset] = useState(0); // 伺服器時間 − 本機時間（ms）
  const [, setMinuteTick] = useState(0);
  const [loadError, setLoadError] = useState("");
  const [managed, setManaged] = useState<Managed | null>(null);
  const [form, setForm] = useState<ConditionsForm | null>(null);
  const [confirming, setConfirming] = useState(params.get("action") === "unsubscribe");
  const [errors, setErrors] = useState<FieldError[]>([]);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const [sending, setSending] = useState(false);

  useEffect(() => {
    Promise.all([getOptions(), call(api)])
      .then(([o, { status, body }]) => {
        if (status !== 200) throw new Error(body.message ?? `讀取失敗（${status}）`);
        const m = body as unknown as Managed;
        setOptions(o);
        setClockOffset(Date.parse(o.now) - Date.now());
        setManaged(m);
        const { removed, ...available } = withoutUnavailableDestinations(m.conditions, o.destinations);
        setForm(formFromConditions({ ...m.conditions, ...available }));
        if (removed) setMessage({ ok: true, text: `有 ${removed} 個目的地已停止提供，已從表單移除；按「儲存」後生效。` });
      })
      .catch((e: Error) => setLoadError(e.message));
    const timer = setInterval(() => setMinuteTick((n) => n + 1), 60_000);
    return () => clearInterval(timer);
  }, [api]);

  if (loadError) return <Shell><p className="error">{loadError}</p></Shell>;
  if (!options || !managed || !form) return <Shell><p>載入中…</p></Shell>;

  const currentToday = () => taiwanDate(new Date(Date.now() + clockOffset));
  const header = <p>訂閱 email：{managed.email}</p>;
  if (managed.status !== "active")
    return (
      <Shell>
        {header}
        <p className="notice">{STATUS_TEXT[managed.status]}</p>
        {message && !message.ok && <p className="error" role="alert">{message.text}</p>}
        {managed.status === "unsubscribed" && <p><a href="/">重新訂閱</a></p>}
      </Shell>
    );

  async function send(e: FormEvent, init: RequestInit, onOk: () => void) {
    e.preventDefault();
    setSending(true);
    setMessage(null);
    try {
      const { status, body } = await call(api, init);
      if (status === 200) onOk();
      else if (status === 409) {
        // 狀態已在別處改變（被停用或已取消）：重新讀取以顯示實際狀態
        const fresh = await call(api);
        if (fresh.status === 200) setManaged(fresh.body as unknown as Managed);
      }
      else if (body.errors) setErrors(body.errors);
      setMessage({ ok: status === 200, text: body.message ?? `送出失敗（${status}）` });
    } catch {
      setMessage({ ok: false, text: "網路連線失敗，請稍後再試。" });
    } finally {
      setSending(false);
    }
  }

  function save(e: FormEvent) {
    // 與 Worker 同一份驗證函式；Worker 仍會再驗一次
    const v = validateConditions(conditionsInput(form!), validationContext(options!, currentToday()));
    if (!v.ok) {
      e.preventDefault();
      setErrors(v.errors);
      setMessage({ ok: false, text: "請修正標示的欄位。" });
      return;
    }
    setErrors([]);
    return send(e, { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify(v.value) }, () => {});
  }

  const unsubscribe = (e: FormEvent) => send(e, { method: "DELETE" }, () => setManaged({ ...managed, status: "unsubscribed" }));

  if (confirming)
    return (
      <Shell>
        {header}
        <form onSubmit={unsubscribe}>
          <p>確定要取消訂閱嗎？取消後不會再收到便宜機票通知信。</p>
          {message && <p className="error" role="alert">{message.text}</p>}
          <button type="submit" disabled={sending} style={{ background: "#b42318" }}>
            {sending ? "處理中…" : "確定取消訂閱"}
          </button>
          <button type="button" className="link" onClick={() => setConfirming(false)}>
            不取消，查看或修改訂閱條件
          </button>
        </form>
      </Shell>
    );

  return (
    <Shell>
      {header}
      <form onSubmit={save} noValidate>
        <ConditionsFields options={options} today={currentToday()} form={form} onChange={(patch) => setForm((f) => ({ ...f!, ...patch }))} errors={errors} />
        {message && <p className={message.ok ? "notice" : "error"} role="alert">{message.text}</p>}
        <button type="submit" disabled={sending}>
          {sending ? "儲存中…" : "儲存"}
        </button>
        <button type="button" className="link" onClick={() => (setMessage(null), setConfirming(true))}>
          取消訂閱
        </button>
      </form>
    </Shell>
  );
}

function Shell({ children }: { children: ReactNode }) {
  return (
    <main className="page">
      <h1>管理訂閱</h1>
      {children}
    </main>
  );
}
