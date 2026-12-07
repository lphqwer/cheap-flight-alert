import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import "../styles/admin.css";
import { newDestinationError } from "../../../shared/destination_validation";
import { adminCall, type AdminDestination, type AdminResult, type AdminSettings, type AdminSubscriber } from "../api/admin_api";

type Api = <T = object>(method: string, path: string, body?: unknown) => Promise<AdminResult<T>>;
interface SectionProps {
  api: Api;
}

// 後台各功能；Ticket 09 在此加入查價狀態、寄信紀錄、價格走勢
const SECTIONS: { key: string; label: string; Component: (p: SectionProps) => ReactNode }[] = [
  { key: "settings", label: "設定", Component: SettingsSection },
  { key: "invite", label: "邀請碼", Component: InviteCodeSection },
  { key: "subscribers", label: "訂閱者", Component: SubscribersSection },
  { key: "destinations", label: "目的地", Component: DestinationsSection },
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
