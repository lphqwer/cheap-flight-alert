import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { taiwanDate, validateSubscription, type FieldError } from "../../../shared/subscription_validation";
import { getOptions, postSubscription, type PublicOptions } from "../api/public_api";
import ConditionsFields, { conditionsInput, newConditionsForm, validationContext, type ConditionsForm } from "../components/ConditionsFields";

export default function SubscribePage() {
  const [options, setOptions] = useState<PublicOptions | null>(null);
  const [clockOffset, setClockOffset] = useState(0); // 伺服器時間 − 本機時間（ms）
  const [, setMinuteTick] = useState(0);
  const [loadError, setLoadError] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  const [email, setEmail] = useState("");
  const [form, setForm] = useState<ConditionsForm>(newConditionsForm(0));
  const [errors, setErrors] = useState<FieldError[]>([]);
  const [formMessage, setFormMessage] = useState("");
  const [done, setDone] = useState("");
  const [sending, setSending] = useState(false);

  useEffect(() => {
    getOptions()
      .then((o) => {
        setOptions(o);
        setClockOffset(Date.parse(o.now) - Date.now());
        setForm(newConditionsForm(o.threshold.default));
      })
      .catch((e: Error) => setLoadError(e.message));
    // 每分鐘重繪：頁面開著跨過午夜時，日期選擇器的可選範圍也會更新
    const timer = setInterval(() => setMinuteTick((n) => n + 1), 60_000);
    return () => clearInterval(timer);
  }, []);

  if (loadError) return <Shell><p className="error">{loadError}，請稍後重新整理。</p></Shell>;
  if (!options) return <Shell><p>載入中…</p></Shell>;
  if (options.full) return <Shell><p className="notice">名額已滿，目前無法訂閱。</p></Shell>;
  if (done) return <Shell><p className="notice">{done}</p></Shell>;

  // 當下的台灣日期（以伺服器時差校正）；繪製與送出各自呼叫，頁面開著跨過午夜也與 Worker 判定一致
  const currentToday = () => taiwanDate(new Date(Date.now() + clockOffset));
  const errorOf = (field: string) => errors.find((e) => e.field === field)?.message;
  const err = (field: string) => (errorOf(field) ? <p className="error" role="alert">{errorOf(field)}</p> : null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!options) return;
    setFormMessage("");
    // 與 Worker 同一份驗證函式；Worker 仍會再驗一次。today 在送出當下重新計算，不沿用上一次繪製的值
    const v = validateSubscription({ ...conditionsInput(form), inviteCode, email }, validationContext(options, currentToday()));
    if (!v.ok) {
      setErrors(v.errors);
      setFormMessage("請修正標示的欄位。");
      return;
    }
    setErrors([]);
    setSending(true);
    try {
      const { status, body } = await postSubscription(v.value);
      if (status === 202) setDone(body.message ?? "已收到申請，請到信箱收信。");
      else if (status === 409) setOptions({ ...options, full: true });
      else {
        if (status === 403) setErrors([{ field: "inviteCode", message: body.message ?? "邀請碼錯誤" }]);
        else if (body.errors) setErrors(body.errors);
        setFormMessage(body.message ?? `送出失敗（${status}）`);
      }
    } catch {
      setFormMessage("網路連線失敗，請稍後再試。");
    } finally {
      setSending(false);
    }
  }

  return (
    <Shell>
      <form onSubmit={submit} noValidate>
        <label className="field">
          邀請碼
          <input value={inviteCode} onChange={(e) => setInviteCode(e.target.value)} autoComplete="off" />
        </label>
        {err("inviteCode")}

        <label className="field">
          Email
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" />
        </label>
        {err("email")}

        <ConditionsFields options={options} today={currentToday()} form={form} onChange={(patch) => setForm((f) => ({ ...f, ...patch }))} errors={errors} />

        {formMessage && <p className="error" role="alert">{formMessage}</p>}
        <button type="submit" disabled={sending}>
          {sending ? "送出中…" : "訂閱"}
        </button>
      </form>
    </Shell>
  );
}

function Shell({ children }: { children: ReactNode }) {
  return (
    <main className="page">
      <h1>便宜機票通知</h1>
      <p>設定想去的地方與有空的日期，出現明顯比平常便宜的來回機票時，會寄 email 通知你。</p>
      {children}
    </main>
  );
}
