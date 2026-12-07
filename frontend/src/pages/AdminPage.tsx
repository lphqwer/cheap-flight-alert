import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import "../styles/admin.css";
import { trendXs } from "../components/trend_scale";
import { newDestinationError } from "../../../shared/destination_validation";
import {
  adminCall,
  type AdminDestination,
  type AdminNotification,
  type AdminResult,
  type AdminRun,
  type AdminSettings,
  type AdminSubscriber,
  type TrendPoint,
  type TrendRoute,
} from "../api/admin_api";

type Api = <T = object>(method: string, path: string, body?: unknown) => Promise<AdminResult<T>>;
interface SectionProps {
  api: Api;
}

// 後台各功能
const SECTIONS: { key: string; label: string; Component: (p: SectionProps) => ReactNode }[] = [
  { key: "settings", label: "設定", Component: SettingsSection },
  { key: "invite", label: "邀請碼", Component: InviteCodeSection },
  { key: "subscribers", label: "訂閱者", Component: SubscribersSection },
  { key: "destinations", label: "目的地", Component: DestinationsSection },
  { key: "runs", label: "查價狀態", Component: RunsSection },
  { key: "notifications", label: "寄信紀錄", Component: NotificationsSection },
  { key: "trends", label: "價格走勢", Component: TrendsSection },
];

// 登入連結只能用一次：同一 token 只呼叫一次 API（StrictMode 開發模式會重跑 effect）
const sessionRequests = new Map<string, Promise<AdminResult<object>>>();

export default function AdminPage() {
  const [authed, setAuthed] = useState<boolean | null>(null);
  const [loginError, setLoginError] = useState("");
  const [section, setSection] = useState(SECTIONS[0].key);

  useEffect(() => {
    const token = new URLSearchParams(location.search).get("token");
    if (token) {
      if (!sessionRequests.has(token)) sessionRequests.set(token, adminCall("GET", `session?token=${encodeURIComponent(token)}`));
      sessionRequests
        .get(token)!
        .then((r) => {
          history.replaceState(null, "", "/admin"); // 網址不留登入 token
          if (r.status !== 200) setLoginError(r.body.message ?? "登入失敗");
          setAuthed(r.status === 200);
        })
        .catch(() => {
          setLoginError("網路連線失敗，請稍後再試。");
          setAuthed(false);
        });
    } else {
      adminCall("GET", "settings")
        .then((r) => setAuthed(r.status === 200))
        .catch(() => setAuthed(false));
    }
  }, []);

  const api: Api = async (method, path, body) => {
    const r = await adminCall<any>(method, path, body);
    if (r.status === 401) setAuthed(false);
    return r;
  };

  if (authed === null) return <Shell><p>載入中…</p></Shell>;
  if (!authed) return <Shell><LoginForm initialError={loginError} /></Shell>;
  const Current = SECTIONS.find((s) => s.key === section)!.Component;
  return (
    <Shell>
      <nav className="admin-nav" aria-label="後台功能">
        {SECTIONS.map((s) => (
          <button key={s.key} type="button" aria-current={s.key === section ? "page" : undefined} onClick={() => setSection(s.key)}>
            {s.label}
          </button>
        ))}
      </nav>
      <Current api={api} />
    </Shell>
  );
}

function Shell({ children }: { children: ReactNode }) {
  return (
    <main className="page">
      <h1>後台</h1>
      {children}
    </main>
  );
}

function Status({ msg }: { msg: { ok: boolean; text: string } | null }) {
  if (!msg) return null;
  return (
    <p className={msg.ok ? "notice" : "error"} role={msg.ok ? "status" : "alert"}>
      {msg.text}
    </p>
  );
}

/** 區塊初次讀取：非 200 或網路失敗時回傳錯誤訊息供重試；401 由 api 轉回登入畫面 */
function useLoad<T>(api: Api, path: string, onData: (body: T) => void) {
  const [error, setError] = useState("");
  const load = () => {
    setError("");
    return api<T>("GET", path)
      .then((r) => (r.status === 200 ? onData(r.body) : setError(r.body.message ?? `讀取失敗（${r.status}）`)))
      .catch(() => setError("網路連線失敗，請稍後再試。"));
  };
  useEffect(() => {
    load();
  }, []);
  return { error, load };
}

function Loading({ error, retry }: { error: string; retry: () => void }) {
  if (!error) return <p>載入中…</p>;
  return (
    <div>
      <Status msg={{ ok: false, text: error }} />
      <button type="button" onClick={retry}>
        重試
      </button>
    </div>
  );
}

function LoginForm({ initialError }: { initialError: string }) {
  const [email, setEmail] = useState("");
  const [msg, setMsg] = useState(initialError ? { ok: false, text: initialError } : null);
  const [sending, setSending] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setSending(true);
    try {
      const r = await adminCall("POST", "login-link", { email });
      setMsg({ ok: r.status === 202, text: r.body.message ?? `送出失敗（${r.status}）` });
    } catch {
      setMsg({ ok: false, text: "網路連線失敗，請稍後再試。" });
    } finally {
      setSending(false);
    }
  }

  return (
    <form onSubmit={submit}>
      <label className="field">
        管理者 email
        <input type="email" required autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} />
      </label>
      <button type="submit" disabled={sending}>
        寄送登入連結
      </button>
      <Status msg={msg} />
    </form>
  );
}

function SettingsSection({ api }: SectionProps) {
  const [form, setForm] = useState<Record<keyof AdminSettings, string> | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const { error, load } = useLoad<AdminSettings>(api, "settings", (body) =>
    setForm(Object.fromEntries(Object.entries(body).map(([k, v]) => [k, String(v)])) as Record<keyof AdminSettings, string>),
  );
  if (!form) return <Loading error={error} retry={load} />;

  async function submit(e: FormEvent) {
    e.preventDefault();
    const body = Object.fromEntries(Object.entries(form!).map(([k, v]) => [k, v.trim() === "" ? NaN : Number(v)]));
    const r = await api("PUT", "settings", body);
    setMsg({ ok: r.status === 200, text: r.status === 200 ? "已儲存，訂閱頁會使用新設定。" : (r.body.message ?? `儲存失敗（${r.status}）`) });
  }

  const input = (key: keyof AdminSettings, label: string) => (
    <label className="field">
      {label}
      <input type="number" inputMode="numeric" value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })} />
    </label>
  );
  return (
    <form onSubmit={submit}>
      <fieldset>
        <legend>便宜門檻（%）</legend>
        {input("defaultThresholdPct", "訂閱頁預設值")}
        {input("thresholdMinPct", "允許最小值")}
        {input("thresholdMaxPct", "允許最大值")}
      </fieldset>
      {input("subscriberLimit", "名額上限（人）")}
      <button type="submit">儲存設定</button>
      <Status msg={msg} />
    </form>
  );
}

function InviteCodeSection({ api }: SectionProps) {
  const [current, setCurrent] = useState<string | null | undefined>(undefined);
  const [next, setNext] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const { error, load } = useLoad<{ inviteCode: string | null }>(api, "invite-code", (body) => setCurrent(body.inviteCode));
  if (current === undefined) return <Loading error={error} retry={load} />;

  async function copy() {
    try {
      await navigator.clipboard.writeText(current!);
      setMsg({ ok: true, text: "已複製邀請碼。" });
    } catch {
      setMsg({ ok: false, text: "無法自動複製，請手動選取邀請碼複製。" });
    }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!confirm("更換後舊邀請碼立即失效（已訂閱者不受影響）。確定更換？")) return;
    const r = await api<{ inviteCode: string }>("PUT", "invite-code", { inviteCode: next });
    if (r.status === 200) {
      setCurrent(r.body.inviteCode);
      setNext("");
    }
    setMsg({ ok: r.status === 200, text: r.status === 200 ? "已更換邀請碼。" : (r.body.message ?? `更換失敗（${r.status}）`) });
  }

  return (
    <div className="admin-section">
      <div className="field">
        目前邀請碼
        {current === null ? (
          <p className="hint">尚未設定（或只以舊方式存了雜湊）。請在下方設定新的邀請碼。</p>
        ) : (
          <div className="range">
            <input readOnly value={current} aria-label="目前邀請碼" onFocus={(e) => e.target.select()} />
            <button type="button" onClick={copy}>
              複製
            </button>
          </div>
        )}
      </div>
      <form onSubmit={submit}>
        <label className="field">
          新邀請碼
          <input value={next} required maxLength={100} autoComplete="off" onChange={(e) => setNext(e.target.value)} />
        </label>
        <button type="submit">更換邀請碼</button>
      </form>
      <Status msg={msg} />
    </div>
  );
}

const STATUS_LABEL: Record<AdminSubscriber["status"], string> = { pending: "待確認", active: "訂閱中", disabled: "已停用", unsubscribed: "已取消" };

function SubscribersSection({ api }: SectionProps) {
  const [data, setData] = useState<{ activeCount: number; limit: number; subscribers: AdminSubscriber[] } | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const { error, load } = useLoad<{ activeCount: number; limit: number; subscribers: AdminSubscriber[] }>(api, "subscribers", setData);
  if (!data) return <Loading error={error} retry={load} />;

  async function disable(s: AdminSubscriber) {
    if (!confirm(`停用 ${s.email}？停用後不再收到通知，也不能用這個 email 重新訂閱。`)) return;
    const r = await api("POST", `subscribers/${s.id}/disable`, {});
    setMsg({ ok: r.status === 200, text: r.status === 200 ? `已停用 ${s.email}` : (r.body.message ?? `停用失敗（${r.status}）`) });
    await load();
  }

  return (
    <div className="admin-section">
      <p>
        目前人數 <strong>{data.activeCount}</strong>／上限 {data.limit}
      </p>
      <Status msg={msg} />
      {data.subscribers.length === 0 ? (
        <p className="hint">還沒有訂閱者。</p>
      ) : (
        <ul className="admin-list">
          {data.subscribers.map((s) => (
            <li key={s.id}>
              <span className="admin-email">{s.email}</span>
              <span className="hint">
                {STATUS_LABEL[s.status]}・申請 {s.createdAt.slice(0, 10)}
              </span>
              {s.status !== "disabled" && (
                <button type="button" className="link" onClick={() => disable(s)}>
                  停用
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

const EMPTY_CITY = { countryCode: "", countryName: "", cityCode: "", cityName: "", airportCodes: "" };

function DestinationsSection({ api }: SectionProps) {
  const [list, setList] = useState<AdminDestination[] | null>(null);
  const [add, setAdd] = useState(EMPTY_CITY);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const { error, load } = useLoad<{ destinations: AdminDestination[] }>(api, "destinations", (body) => setList(body.destinations));
  if (!list) return <Loading error={error} retry={load} />;

  const update = (i: number, patch: Partial<AdminDestination>) => setList(list.map((d, j) => (j === i ? { ...d, ...patch } : d)));
  const countries = [...new Map(list.map((d) => [d.countryCode, d])).values()];

  function addCity(e: FormEvent) {
    e.preventDefault();
    const code = add.countryCode.trim().toUpperCase();
    const sameCountry = list!.filter((d) => d.countryCode === code);
    const country = sameCountry[0];
    const row = {
      countryCode: code,
      countryName: country?.countryName ?? add.countryName.trim(),
      countrySort: country?.countrySort ?? Math.max(0, ...list!.map((d) => d.countrySort)) + 1,
      cityCode: add.cityCode.trim().toUpperCase(),
      cityName: add.cityName.trim(),
      airportCodes: add.airportCodes.replace(/\s/g, "").toUpperCase(),
      enabled: true,
      sortOrder: Math.max(0, ...sameCountry.map((d) => d.sortOrder)) + 1,
    };
    const invalid = newDestinationError(list!, row);
    if (invalid) return setMsg({ ok: false, text: invalid }); // 保留表單內容讓管理者修正
    setList([...list!, row]);
    setAdd(EMPTY_CITY);
    setMsg({ ok: true, text: "已加入清單，按「儲存目的地」後生效。" });
  }

  async function save() {
    const r = await api<{ destinations: AdminDestination[] }>("PUT", "destinations", { destinations: list });
    if (r.status === 200) setList(r.body.destinations);
    setMsg({ ok: r.status === 200, text: r.status === 200 ? "已儲存，訂閱頁與查價會使用新清單。" : (r.body.message ?? `儲存失敗（${r.status}）`) });
  }

  const newCountry = add.countryCode !== "" && !countries.some((c) => c.countryCode === add.countryCode.trim().toUpperCase());
  return (
    <div className="admin-section">
      <p className="hint">取消勾選＝停用（訂閱頁不顯示、查價不查）。城市不能刪除。</p>
      {countries.map((c) => (
        <fieldset key={c.countryCode}>
          <legend>
            {c.countryName}（{c.countryCode}）
          </legend>
          <label className="field">
            國家名稱
            <input
              value={c.countryName}
              onChange={(e) => setList(list.map((d) => (d.countryCode === c.countryCode ? { ...d, countryName: e.target.value } : d)))}
            />
          </label>
          {list.map((d, i) =>
            d.countryCode !== c.countryCode ? null : (
              <div key={d.id ?? `new-${d.cityCode}`} className="range">
                <label className="check">
                  <input type="checkbox" checked={d.enabled} onChange={(e) => update(i, { enabled: e.target.checked })} />
                  {d.cityCode}
                </label>
                <input aria-label={`${d.cityCode} 城市名稱`} value={d.cityName} onChange={(e) => update(i, { cityName: e.target.value })} />
                <input aria-label={`${d.cityCode} 機場代碼`} value={d.airportCodes} onChange={(e) => update(i, { airportCodes: e.target.value.toUpperCase() })} />
                {d.id === undefined && (
                  <button type="button" className="link" onClick={() => setList(list.filter((_, j) => j !== i))}>
                    移除（未儲存）
                  </button>
                )}
              </div>
            ),
          )}
        </fieldset>
      ))}
      <button type="button" className="primary" onClick={save}>
        儲存目的地
      </button>
      <Status msg={msg} />
      <form onSubmit={addCity}>
        <fieldset>
          <legend>新增城市</legend>
          <label className="field">
            國家代碼（2 碼，例如 JP；歐洲用 EU）
            <input required list="country-codes" value={add.countryCode} onChange={(e) => setAdd({ ...add, countryCode: e.target.value })} />
            <datalist id="country-codes">
              {countries.map((c) => (
                <option key={c.countryCode} value={c.countryCode}>
                  {c.countryName}
                </option>
              ))}
            </datalist>
          </label>
          {newCountry && (
            <label className="field">
              國家名稱（新國家）
              <input required value={add.countryName} onChange={(e) => setAdd({ ...add, countryName: e.target.value })} />
            </label>
          )}
          <label className="field">
            城市代碼（3 碼，例如 SDJ）
            <input required value={add.cityCode} onChange={(e) => setAdd({ ...add, cityCode: e.target.value })} />
          </label>
          <label className="field">
            城市名稱
            <input required value={add.cityName} onChange={(e) => setAdd({ ...add, cityName: e.target.value })} />
          </label>
          <label className="field">
            機場代碼（多個以逗號分隔，例如 NRT,HND）
            <input required value={add.airportCodes} onChange={(e) => setAdd({ ...add, airportCodes: e.target.value })} />
          </label>
          <button type="submit">加入清單</button>
        </fieldset>
      </form>
    </div>
  );
}

/** UTC ISO 時間 → 台灣時間「2026/12/04 09:17」 */
const twTime = (iso: string) =>
  new Date(iso).toLocaleString("zh-TW", { timeZone: "Asia/Taipei", hour12: false, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });

const SLOT_LABEL: Record<AdminRun["slot"], string> = { morning: "早上 9:17", evening: "晚上 19:17" };
const RUN_STATUS_LABEL: Record<AdminRun["status"], string> = { running: "執行中", success: "成功", failed: "失敗", skipped: "略過" };
const STOPS_LABEL = { nonstop: "直飛", one_stop: "最多 1 次轉機" };

function RunsSection({ api }: SectionProps) {
  const [data, setData] = useState<{ lastSuccessAt: string | null; runs: AdminRun[] } | null>(null);
  const { error, load } = useLoad<{ lastSuccessAt: string | null; runs: AdminRun[] }>(api, "runs", setData);
  if (!data) return <Loading error={error} retry={load} />;

  // 依時段分組（新到舊），組內依嘗試次數排列：第 1 次＝主排程，之後＝重試
  const slots = new Map<string, AdminRun[]>();
  for (const r of data.runs) slots.set(`${r.slotDate} ${r.slot}`, [...(slots.get(`${r.slotDate} ${r.slot}`) ?? []), r]);
  return (
    <div className="admin-section">
      <p>
        最後一次成功：<strong>{data.lastSuccessAt ? twTime(data.lastSuccessAt) : "尚無"}</strong>
      </p>
      {slots.size === 0 ? (
        <p className="hint">還沒有查價紀錄。</p>
      ) : (
        <ul className="admin-list">
          {[...slots.values()].map((runs) => (
            <li key={runs[0].id}>
              <span>
                {runs[0].slotDate} {SLOT_LABEL[runs[0].slot]}
              </span>
              <span className="hint">
                {[...runs]
                  .sort((a, b) => a.attempt - b.attempt)
                  .map((r) => `${r.attempt === 1 ? "主排程" : `重試${r.attempt > 2 ? r.attempt - 1 : ""}`} ${RUN_STATUS_LABEL[r.status]}${r.source ? `（${r.source}）` : ""}`)
                  .join(" → ")}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function itineraryText(n: AdminNotification): string {
  if (!n.cityName) return n.itineraryKey.split("|").join(" ｜ "); // 沒有對應的確認行程時顯示行程鍵
  const back = n.returnOriginName === n.originName ? "" : `，${n.returnOriginName}回`;
  return `${n.originName} ⇄ ${n.cityName}${back}・${n.departDate} 去 ${n.returnDate} 回・${STOPS_LABEL[n.stops!]}`;
}

function NotificationsSection({ api }: SectionProps) {
  const [list, setList] = useState<AdminNotification[] | null>(null);
  const { error, load } = useLoad<{ notifications: AdminNotification[] }>(api, "notifications", (body) => setList(body.notifications));
  if (!list) return <Loading error={error} retry={load} />;
  if (list.length === 0) return <p className="hint">還沒有寄出任何通知信。</p>;
  return (
    <div className="admin-section">
      <p className="hint">最近 200 筆（每列一個行程；同一封彙整信可含多個行程）。</p>
      <ul className="admin-list">
        {list.map((n) => (
          <li key={n.id}>
            <span className="admin-email">{n.email}</span>
            <span>{itineraryText(n)}</span>
            <strong>NT${n.priceTwd.toLocaleString()}</strong>
            <span className="hint">{twTime(n.sentAt)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

const routeQuery = (r: TrendRoute) => `direction=${r.direction}&originId=${encodeURIComponent(r.originId)}&destinationId=${r.destinationId}&stops=${r.stops}`;
const routeLabel = (r: TrendRoute) =>
  `${r.direction === "outbound" ? `${r.originName} → ${r.cityName}` : `${r.cityName} → ${r.originName}`}（${STOPS_LABEL[r.stops]}）`;

function TrendsSection({ api }: SectionProps) {
  const [routes, setRoutes] = useState<TrendRoute[] | null>(null);
  const [selected, setSelected] = useState("");
  const [points, setPoints] = useState<TrendPoint[] | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const latest = useRef(0); // 每次選擇遞增的請求編號：只有最新一次請求的回應（成功或失敗）會更新畫面，A→B→A 也不例外
  const { error, load } = useLoad<{ routes: TrendRoute[] }>(api, "price-trends", (body) => setRoutes(body.routes));
  if (!routes) return <Loading error={error} retry={load} />;
  if (routes.length === 0) return <p className="hint">每日歷史價格表還沒有資料。</p>;

  async function choose(q: string) {
    const id = ++latest.current;
    setSelected(q);
    setPoints(null);
    setMsg(null);
    if (!q) return;
    try {
      const r = await api<{ points: TrendPoint[] }>("GET", `price-trends?${q}`);
      if (latest.current !== id) return;
      if (r.status === 200) setPoints(r.body.points);
      else setMsg({ ok: false, text: r.body.message ?? `讀取失敗（${r.status}）` });
    } catch {
      if (latest.current === id) setMsg({ ok: false, text: "網路連線失敗，請稍後再試。" });
    }
  }

  return (
    <div className="admin-section">
      <label className="field">
        航線（單程航段）
        <select value={selected} onChange={(e) => choose(e.target.value)}>
          <option value="">請選擇</option>
          {routes.map((r) => (
            <option key={routeQuery(r)} value={routeQuery(r)}>
              {routeLabel(r)}
            </option>
          ))}
        </select>
      </label>
      <Status msg={msg} />
      {selected && points && <TrendChart points={points} />}
    </div>
  );
}

/** 每個掃描日一點：當天掃到的未來 12 個月中最低的單程價 */
function TrendChart({ points }: { points: TrendPoint[] }) {
  const priced = points.filter((p) => p.minPriceTwd !== null) as { scanDate: string; minPriceTwd: number }[];
  if (priced.length === 0) return <p className="hint">這條航線還沒有價格資料。</p>;
  const W = 600, H = 220, PAD = { l: 64, r: 12, t: 12, b: 28 };
  const lo = Math.min(...priced.map((p) => p.minPriceTwd)), hi = Math.max(...priced.map((p) => p.minPriceTwd));
  const xs = trendXs(points.map((p) => p.scanDate), PAD.l, W - PAD.l - PAD.r);
  const y = (v: number) => PAD.t + (hi === lo ? (H - PAD.t - PAD.b) / 2 : ((hi - v) * (H - PAD.t - PAD.b)) / (hi - lo));
  const xy = points.flatMap((p, i) => (p.minPriceTwd === null ? [] : [[xs[i], y(p.minPriceTwd)] as const]));
  const last = priced.at(-1)!;
  return (
    <figure className="trend">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`${points[0].scanDate} 至 ${points.at(-1)!.scanDate} 每日最低價，介於 NT$${lo.toLocaleString()} 與 NT$${hi.toLocaleString()}，最新 NT$${last.minPriceTwd.toLocaleString()}`}
      >
        <line x1={PAD.l} y1={H - PAD.b} x2={W - PAD.r} y2={H - PAD.b} stroke="#c4ccd4" />
        <text x={PAD.l - 6} y={y(hi) + 4} textAnchor="end" fontSize="12">{hi.toLocaleString()}</text>
        {hi !== lo && <text x={PAD.l - 6} y={y(lo) + 4} textAnchor="end" fontSize="12">{lo.toLocaleString()}</text>}
        <text x={PAD.l} y={H - 8} fontSize="12">{points[0].scanDate}</text>
        <text x={W - PAD.r} y={H - 8} textAnchor="end" fontSize="12">{points.at(-1)!.scanDate}</text>
        <polyline points={xy.map(([a, b]) => `${a},${b}`).join(" ")} fill="none" stroke="#1a5fb4" strokeWidth="2" />
        {xy.map(([a, b], i) => (
          <circle key={i} cx={a} cy={b} r="3" fill="#1a5fb4">
            <title>{`${priced[i].scanDate}：NT$${priced[i].minPriceTwd.toLocaleString()}`}</title>
          </circle>
        ))}
      </svg>
      <figcaption className="hint">
        每點＝當天掃描到的未來 12 個月內最低單程價（新台幣）；最新 {last.scanDate}：NT${last.minPriceTwd.toLocaleString()}
      </figcaption>
    </figure>
  );
}
