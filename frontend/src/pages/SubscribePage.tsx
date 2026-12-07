import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { taiwanDate, validateSubscription, type FieldError } from "../../../shared/subscription_validation";
import { getOptions, postSubscription, type PublicOptions } from "../api/public_api";
import DateRangesPicker from "../components/DateRangesPicker";
import DestinationPicker from "../components/DestinationPicker";

export default function SubscribePage() {
  const [options, setOptions] = useState<PublicOptions | null>(null);
  const [clockOffset, setClockOffset] = useState(0); // 伺服器時間 − 本機時間（ms）
  const [, setMinuteTick] = useState(0);
  const [loadError, setLoadError] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  const [email, setEmail] = useState("");
  const [countries, setCountries] = useState<string[]>([]);
  const [cityIds, setCityIds] = useState<number[]>([]);
  const [origins, setOrigins] = useState<string[]>([]);
  const [anyTime, setAnyTime] = useState(false);
  const [dateRanges, setDateRanges] = useState([{ start: "", end: "" }]);
  const [minDays, setMinDays] = useState("3");
  const [maxDays, setMaxDays] = useState("5");
  const [stops, setStops] = useState<"nonstop" | "one_stop">("nonstop");
  const [thresholdPct, setThresholdPct] = useState("");
  const [maxPrice, setMaxPrice] = useState("");
  const [errors, setErrors] = useState<FieldError[]>([]);
  const [formMessage, setFormMessage] = useState("");
  const [done, setDone] = useState("");
  const [sending, setSending] = useState(false);

  useEffect(() => {
    getOptions()
      .then((o) => {
        setOptions(o);
        setClockOffset(Date.parse(o.now) - Date.now());
        setThresholdPct(String(o.threshold.default));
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
  const int = (s: string) => (s.trim() === "" ? NaN : Number(s));

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!options) return;
    setFormMessage("");
    const input = {
      inviteCode,
      email,
      countries,
      cityIds,
      origins,
      anyTime,
      dateRanges,
      stops,
      minDays: int(minDays),
      maxDays: int(maxDays),
      thresholdPct: int(thresholdPct),
      maxPriceTwd: maxPrice.trim() === "" ? null : int(maxPrice),
    };
    // 與 Worker 同一份驗證函式；Worker 仍會再驗一次
    const v = validateSubscription(input, {
      today: currentToday(), // 送出當下重新計算，不沿用上一次繪製的值
      thresholdMin: options.threshold.min,
      thresholdMax: options.threshold.max,
      destinations: options.destinations,
      originIds: options.origins.map((o) => o.id),
    });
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

        <fieldset>
          <legend>想去哪裡</legend>
          <DestinationPicker
            destinations={options.destinations}
            countries={countries}
            cityIds={cityIds}
            onChange={(c, ids) => {
              setCountries(c);
              setCityIds(ids);
            }}
          />
          {err("destinations")}
        </fieldset>

        <fieldset>
          <legend>從哪裡出發</legend>
          {options.origins.map((o) => (
            <label className="check" key={o.id}>
              <input
                type="checkbox"
                checked={origins.includes(o.id)}
                onChange={(e) => setOrigins(e.target.checked ? [...origins, o.id] : origins.filter((x) => x !== o.id))}
              />
              {o.name}
            </label>
          ))}
          <p className="hint">勾兩個以上時，也會找「A 出 B 回」的行程。</p>
          {err("origins")}
        </fieldset>

        <fieldset>
          <legend>有空的日期</legend>
          <DateRangesPicker
            today={currentToday()}
            anyTime={anyTime}
            ranges={dateRanges}
            onChange={(a, r) => {
              setAnyTime(a);
              setDateRanges(r);
            }}
          />
          {err("dateRanges")}
        </fieldset>

        <fieldset>
          <legend>想玩幾天</legend>
          <div className="range">
            <input type="number" inputMode="numeric" min={1} max={30} aria-label="最少天數" value={minDays} onChange={(e) => setMinDays(e.target.value)} />
            <span>到</span>
            <input type="number" inputMode="numeric" min={1} max={30} aria-label="最多天數" value={maxDays} onChange={(e) => setMaxDays(e.target.value)} />
            <span>天</span>
          </div>
          {err("days")}
        </fieldset>

        <fieldset>
          <legend>轉機</legend>
          <label className="check">
            <input type="radio" name="stops" checked={stops === "nonstop"} onChange={() => setStops("nonstop")} />
            只要直飛
          </label>
          <label className="check">
            <input type="radio" name="stops" checked={stops === "one_stop"} onChange={() => setStops("one_stop")} />
            最多轉機 1 次（含直飛）
          </label>
          {err("stops")}
        </fieldset>

        <fieldset>
          <legend>多便宜才通知</legend>
          <div className="range">
            <span>比一般價格便宜</span>
            <input
              type="number"
              inputMode="numeric"
              min={options.threshold.min}
              max={options.threshold.max}
              aria-label="便宜門檻（%）"
              value={thresholdPct}
              onChange={(e) => setThresholdPct(e.target.value)}
            />
            <span>
              % 以上（可設 {options.threshold.min}–{options.threshold.max}）
            </span>
          </div>
          {err("thresholdPct")}
          <label className="field">
            價格上限（新台幣，選填，留空＝不限）
            <input type="number" inputMode="numeric" min={1} value={maxPrice} onChange={(e) => setMaxPrice(e.target.value)} />
          </label>
          {err("maxPriceTwd")}
        </fieldset>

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
