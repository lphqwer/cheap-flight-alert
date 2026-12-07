// Ticket 08：後台登入與管理設定。透過 Worker 路由入口 handleRequest 測後台 API，D1 為本機模擬，寄信用假的 sender。
import { env } from "cloudflare:test";
import { beforeEach, describe, expect, it } from "vitest";
import { handleRequest } from "../../backend/src/index";
import type { OutgoingMail } from "../../backend/src/integrations/gmail_smtp_sender";

const SITE = "https://cfa.example";
const ADMIN = "admin@example.com"; // vitest.config.ts 的 ADMIN_EMAIL
const INVITE_HASH = "43d67068c5aa8b56712b9e4d4044cf79d3cb668ce7c858b0db179cb157527562"; // test-pepper + "test-invite"
const T0 = new Date("2026-12-04T03:00:00Z");
const MIN = 60_000;
const DAY = 24 * 60 * MIN;

let sent: OutgoingMail[];
let now: Date;
const deps = { sender: async (mail: OutgoingMail) => void sent.push(mail), now: () => now };

const call = (method: string, path: string, body?: unknown, cookie?: string) => {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["content-type"] = "application/json";
  if (cookie) headers.cookie = cookie;
  return handleRequest(
    new Request(`${SITE}${path}`, { method, headers, body: body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body) }),
    env,
    deps,
  );
};

const sha256Hex = async (s: string) =>
  [...new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)))].map((b) => b.toString(16).padStart(2, "0")).join("");

const loginToken = (mail: OutgoingMail) => {
  const m = mail.text.match(new RegExp(`${SITE}/admin\\?token=([A-Za-z0-9_-]+)`));
  if (!m) throw new Error(`信中沒有登入連結：${mail.text}`);
  return m[1];
};

/** 要登入連結 → 用連結換 session，回傳 Cookie 標頭值 */
async function login(): Promise<string> {
  await env.DB.prepare("DELETE FROM mail_send_log").run();
  await call("POST", "/api/admin/login-link", { email: ADMIN });
  const res = await call("GET", `/api/admin/session?token=${loginToken(sent.at(-1)!)}`);
  expect(res.status).toBe(200);
  return res.headers.get("set-cookie")!.split(";")[0];
}

const subscribeForm = (email: string, inviteCode = "test-invite") => ({
  inviteCode,
  email,
  countries: ["JP"],
  cityIds: [],
  origins: ["taipei"],
  anyTime: true,
  dateRanges: [],
  minDays: 3,
  maxDays: 5,
  stops: "nonstop",
  thresholdPct: 20,
  maxPriceTwd: null,
});

async function addSubscriber(email: string, status: string): Promise<number> {
  return (await env.DB.prepare(
    "INSERT INTO subscribers (email, status, threshold_pct, min_days, max_days, created_at, updated_at) VALUES (?, ?, 20, 3, 5, ?, ?) RETURNING id",
  )
    .bind(email, status, "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z")
    .first<number>("id"))!;
}

const options = async () => (await call("GET", "/api/public/options")).json<any>();

beforeEach(async () => {
  sent = [];
  now = T0;
  await env.DB.batch([
    env.DB.prepare("DELETE FROM mail_send_log"),
    env.DB.prepare("DELETE FROM one_time_tokens"),
    env.DB.prepare("DELETE FROM admin_sessions"),
    env.DB.prepare("DELETE FROM subscribers"),
    env.DB.prepare("DELETE FROM destinations WHERE id > 47"),
    env.DB.prepare("UPDATE destinations SET enabled = 1"),
    env.DB.prepare("UPDATE destinations SET country_name_zh = '日本' WHERE country_code = 'JP'"),
    env.DB.prepare(
      "UPDATE settings SET invite_code_hash = ?, invite_code = 'test-invite', subscriber_limit = 50, default_threshold_pct = 20, threshold_min_pct = 10, threshold_max_pct = 60",
    ).bind(INVITE_HASH),
  ]);
});

describe("後台登入", () => {
  it("輸入 ADMIN_EMAIL（不分大小寫、前後空白）才寄登入信；其他 email 回應相同但不寄", async () => {
    const other = await call("POST", "/api/admin/login-link", { email: "someone@example.com" });
    expect(sent).toHaveLength(0);
    const admin = await call("POST", "/api/admin/login-link", { email: " Admin@Example.com " });
    expect(sent).toHaveLength(1);
    expect(sent[0].to).toBe(ADMIN);
    expect(admin.status).toBe(other.status);
    expect(admin.status).toBe(202);
    expect(await admin.json()).toEqual(await other.json());
  });

  it("登入連結只存雜湊，15 分鐘有效", async () => {
    await call("POST", "/api/admin/login-link", { email: ADMIN });
    const token = loginToken(sent[0]);
    const row = await env.DB.prepare("SELECT token_hash, purpose, expires_at FROM one_time_tokens").first();
    expect(row).toEqual({ token_hash: await sha256Hex(token), purpose: "admin_login", expires_at: "2026-12-04T03:15:00Z" });
  });

  it("5 分鐘內最多寄 1 封，之後可再寄", async () => {
    await call("POST", "/api/admin/login-link", { email: ADMIN });
    now = new Date(T0.getTime() + 4 * MIN);
    expect((await call("POST", "/api/admin/login-link", { email: ADMIN })).status).toBe(202);
    expect(sent).toHaveLength(1);
    now = new Date(T0.getTime() + 5 * MIN + 1000);
    await call("POST", "/api/admin/login-link", { email: ADMIN });
    expect(sent).toHaveLength(2);
  });

  it("與確認信、管理連結信共用 5 分鐘限制", async () => {
    await env.DB.prepare("INSERT INTO mail_send_log (email, kind, sent_at) VALUES (?, 'manage_link', ?)").bind(ADMIN, "2026-12-04T02:58:00Z").run();
    await call("POST", "/api/admin/login-link", { email: ADMIN });
    expect(sent).toHaveLength(0);
  });

  it("登入連結換到 7 天 session：cookie HttpOnly、Secure、SameSite=Strict，資料庫只存雜湊", async () => {
    await call("POST", "/api/admin/login-link", { email: ADMIN });
    const res = await call("GET", `/api/admin/session?token=${loginToken(sent[0])}`);
    expect(res.status).toBe(200);
    const setCookie = res.headers.get("set-cookie")!;
    expect(setCookie).toMatch(/HttpOnly/);
    expect(setCookie).toMatch(/Secure/);
    expect(setCookie).toMatch(/SameSite=Strict/);
    expect(setCookie).toMatch(/Max-Age=604800/);
    const value = setCookie.split(";")[0].split("=")[1];
    const row = await env.DB.prepare("SELECT session_hash, expires_at FROM admin_sessions").first();
    expect(row).toEqual({ session_hash: await sha256Hex(value), expires_at: "2026-12-11T03:00:00Z" });
  });

  it("登入連結用過即失效", async () => {
    await call("POST", "/api/admin/login-link", { email: ADMIN });
    const token = loginToken(sent[0]);
    expect((await call("GET", `/api/admin/session?token=${token}`)).status).toBe(200);
    const again = await call("GET", `/api/admin/session?token=${token}`);
    expect(again.status).toBe(400);
    expect(again.headers.get("set-cookie")).toBeNull();
  });

  it("session 寫入失敗時不核銷登入連結，之後仍可用同一連結登入（Review B-2）", async () => {
    await call("POST", "/api/admin/login-link", { email: ADMIN });
    const token = loginToken(sent[0]);
    await env.DB.prepare("CREATE TRIGGER fail_session BEFORE INSERT ON admin_sessions BEGIN SELECT RAISE(ABORT, 'boom'); END").run();
    try {
      await expect(call("GET", `/api/admin/session?token=${token}`)).rejects.toThrow();
    } finally {
      await env.DB.prepare("DROP TRIGGER fail_session").run();
    }
    expect(await env.DB.prepare("SELECT used_at FROM one_time_tokens").first("used_at")).toBeNull();
    expect((await call("GET", `/api/admin/session?token=${token}`)).status).toBe(200);
  });

  it("同一登入連結並行兌換只建立一筆 session（Review B-2）", async () => {
    await call("POST", "/api/admin/login-link", { email: ADMIN });
    const token = loginToken(sent[0]);
    const results = await Promise.all([1, 2, 3].map(() => call("GET", `/api/admin/session?token=${token}`)));
    expect(results.map((r) => r.status).sort()).toEqual([200, 400, 400]);
    expect(await env.DB.prepare("SELECT COUNT(*) AS n FROM admin_sessions").first("n")).toBe(1);
  });

  it("登入連結 15 分鐘後失效", async () => {
    await call("POST", "/api/admin/login-link", { email: ADMIN });
    now = new Date(T0.getTime() + 15 * MIN);
    expect((await call("GET", `/api/admin/session?token=${loginToken(sent[0])}`)).status).toBe(400);
  });

  it("確認訂閱連結不能拿來登入後台", async () => {
    await call("POST", "/api/subscriptions", subscribeForm("friend@example.com"));
    const token = sent[0].text.match(/token=([A-Za-z0-9_-]+)/)![1];
    expect((await call("GET", `/api/admin/session?token=${token}`)).status).toBe(400);
  });

  it("session 7 天內有效，之後需重新登入", async () => {
    const cookie = await login();
    now = new Date(T0.getTime() + 7 * DAY - MIN);
    const ok = await call("GET", "/api/admin/settings", undefined, cookie);
    expect(ok.status).toBe(200);
    expect(ok.headers.get("cache-control")).toBe("no-store"); // 後台回應（含明文邀請碼）不留快取
    now = new Date(T0.getTime() + 7 * DAY);
    expect((await call("GET", "/api/admin/settings", undefined, cookie)).status).toBe(401);
  });

  it.each([
    ["GET", "/api/admin/settings"],
    ["PUT", "/api/admin/settings"],
    ["GET", "/api/admin/invite-code"],
    ["PUT", "/api/admin/invite-code"],
    ["GET", "/api/admin/subscribers"],
    ["POST", "/api/admin/subscribers/1/disable"],
    ["GET", "/api/admin/destinations"],
    ["PUT", "/api/admin/destinations"],
  ])("未登入或 cookie 錯誤：%s %s → 401", async (method, path) => {
    const body = method === "GET" ? undefined : {};
    expect((await call(method, path, body)).status).toBe(401);
    expect((await call(method, path, body, "cfa_admin=forged")).status).toBe(401);
  });
});

describe("設定", () => {
  it("讀取與修改後，訂閱頁的預設門檻與範圍跟著變", async () => {
    const cookie = await login();
    expect(await (await call("GET", "/api/admin/settings", undefined, cookie)).json()).toEqual({
      defaultThresholdPct: 20,
      thresholdMinPct: 10,
      thresholdMaxPct: 60,
      subscriberLimit: 50,
    });
    const next = { defaultThresholdPct: 30, thresholdMinPct: 15, thresholdMaxPct: 50, subscriberLimit: 50 };
    const res = await call("PUT", "/api/admin/settings", next, cookie);
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual(next);
    expect((await options()).threshold).toEqual({ default: 30, min: 15, max: 50 });
  });

  it.each([
    ["最小值大於最大值", { thresholdMinPct: 60, thresholdMaxPct: 50 }],
    ["預設值超出範圍", { defaultThresholdPct: 5 }],
    ["最大值超過 99", { thresholdMaxPct: 100 }],
    ["名額為 0", { subscriberLimit: 0 }],
    ["非整數", { subscriberLimit: 1.5 }],
  ])("不合理的設定：%s → 400，不寫入", async (_name, patch) => {
    const cookie = await login();
    const res = await call("PUT", "/api/admin/settings", { defaultThresholdPct: 20, thresholdMinPct: 10, thresholdMaxPct: 60, subscriberLimit: 50, ...patch }, cookie);
    expect(res.status).toBe(400);
    expect((await options()).threshold).toEqual({ default: 20, min: 10, max: 60 });
  });

  it("修改名額上限後，額滿判斷依新上限", async () => {
    const cookie = await login();
    await addSubscriber("a@example.com", "active");
    await addSubscriber("b@example.com", "active");
    expect((await options()).full).toBe(false);
    await call("PUT", "/api/admin/settings", { defaultThresholdPct: 20, thresholdMinPct: 10, thresholdMaxPct: 60, subscriberLimit: 2 }, cookie);
    expect((await options()).full).toBe(true);
    expect((await call("POST", "/api/subscriptions", subscribeForm("c@example.com"))).status).toBe(409);
  });
});

describe("邀請碼", () => {
  it("讀取目前邀請碼；更換後舊碼不能訂閱、新碼可以，已訂閱者不受影響", async () => {
    const cookie = await login();
    const existing = await addSubscriber("old@example.com", "active");
    expect(await (await call("GET", "/api/admin/invite-code", undefined, cookie)).json()).toEqual({ inviteCode: "test-invite" });

    const res = await call("PUT", "/api/admin/invite-code", { inviteCode: "  New-Code-2027 " }, cookie);
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ inviteCode: "New-Code-2027" });
    expect(await (await call("GET", "/api/admin/invite-code", undefined, cookie)).json()).toEqual({ inviteCode: "New-Code-2027" });

    expect((await call("POST", "/api/subscriptions", subscribeForm("x@example.com", "test-invite"))).status).toBe(403);
    await env.DB.prepare("DELETE FROM mail_send_log").run();
    expect((await call("POST", "/api/subscriptions", subscribeForm("y@example.com", "New-Code-2027"))).status).toBe(202);
    expect(await env.DB.prepare("SELECT status FROM subscribers WHERE id = ?").bind(existing).first("status")).toBe("active");
  });

  it("空白邀請碼 → 400，不更換", async () => {
    const cookie = await login();
    expect((await call("PUT", "/api/admin/invite-code", { inviteCode: "   " }, cookie)).status).toBe(400);
    expect(await env.DB.prepare("SELECT invite_code_hash FROM settings").first("invite_code_hash")).toBe(INVITE_HASH);
  });

  it("尚未存明文（只有雜湊的舊資料）時回傳 null", async () => {
    const cookie = await login();
    await env.DB.prepare("UPDATE settings SET invite_code = NULL").run();
    expect(await (await call("GET", "/api/admin/invite-code", undefined, cookie)).json()).toEqual({ inviteCode: null });
  });
});

describe("訂閱者名單", () => {
  it("顯示名單與目前人數／上限；停用後名額減 1、狀態為 disabled", async () => {
    const cookie = await login();
    const a = await addSubscriber("a@example.com", "active");
    await addSubscriber("b@example.com", "active");
    await addSubscriber("p@example.com", "pending");

    const list = await (await call("GET", "/api/admin/subscribers", undefined, cookie)).json<any>();
    expect(list.activeCount).toBe(2);
    expect(list.limit).toBe(50);
    expect(list.subscribers.map((s: any) => [s.email, s.status])).toEqual([
      ["a@example.com", "active"],
      ["b@example.com", "active"],
      ["p@example.com", "pending"],
    ]);
    expect(list.subscribers[0]).toEqual({ id: a, email: "a@example.com", status: "active", createdAt: "2026-12-01T00:00:00Z", confirmedAt: null });

    expect((await call("POST", `/api/admin/subscribers/${a}/disable`, {}, cookie)).status).toBe(200);
    const after = await (await call("GET", "/api/admin/subscribers", undefined, cookie)).json<any>();
    expect(after.activeCount).toBe(1);
    expect(after.subscribers[0].status).toBe("disabled");
  });

  it("停用後空出名額：原本額滿可再訂閱；被停用者再申請不會寄信", async () => {
    const cookie = await login();
    await call("PUT", "/api/admin/settings", { defaultThresholdPct: 20, thresholdMinPct: 10, thresholdMaxPct: 60, subscriberLimit: 1 }, cookie);
    const a = await addSubscriber("a@example.com", "active");
    expect((await options()).full).toBe(true);
    await call("POST", `/api/admin/subscribers/${a}/disable`, {}, cookie);
    expect((await options()).full).toBe(false);
    sent = [];
    expect((await call("POST", "/api/subscriptions", subscribeForm("a@example.com"))).status).toBe(202);
    expect(sent).toHaveLength(0);
  });

  it("不存在的 id → 404", async () => {
    const cookie = await login();
    expect((await call("POST", "/api/admin/subscribers/9999/disable", {}, cookie)).status).toBe(404);
  });
});

describe("目的地", () => {
  const getList = async (cookie: string) => (await (await call("GET", "/api/admin/destinations", undefined, cookie)).json<any>()).destinations;

  it("停用城市與新增城市後，訂閱頁選項跟著變", async () => {
    const cookie = await login();
    const list = await getList(cookie);
    expect(list).toHaveLength(47);
    expect(list[0]).toEqual({
      id: 1,
      countryCode: "JP",
      countryName: "日本",
      countrySort: 1,
      cityCode: "TYO",
      cityName: "東京",
      airportCodes: "NRT,HND",
      enabled: true,
      sortOrder: 1,
    });
    list[1].enabled = false; // 大阪
    list.push({ countryCode: "JP", countryName: "日本", countrySort: 1, cityCode: "SDJ", cityName: "仙台", airportCodes: "SDJ", enabled: true, sortOrder: 7 });

    const res = await call("PUT", "/api/admin/destinations", { destinations: list }, cookie);
    expect(res.status).toBe(200);
    expect((await res.json<any>()).destinations).toHaveLength(48);

    const names = (await options()).destinations.map((d: any) => d.cityName);
    expect(names).not.toContain("大阪");
    expect(names).toContain("仙台");
    expect(names.indexOf("仙台")).toBe(names.indexOf("沖繩") + 1);
    const row = await env.DB.prepare("SELECT enabled, airport_codes FROM destinations WHERE city_code = 'SDJ'").first();
    expect(row).toEqual({ enabled: 1, airport_codes: "SDJ" });
  });

  it("修改既有國家名稱（後台同步改該國每一列）後儲存成功（Review A-1）", async () => {
    const cookie = await login();
    const list = (await getList(cookie)).map((d: any) => (d.countryCode === "JP" ? { ...d, countryName: "日本國" } : d));
    expect((await call("PUT", "/api/admin/destinations", { destinations: list }, cookie)).status).toBe(200);
    const names = await env.DB.prepare("SELECT DISTINCT country_name_zh AS n FROM destinations WHERE country_code = 'JP'").all();
    expect(names.results).toEqual([{ n: "日本國" }]);
  });

  it.each([
    ["城市代碼重複", (l: any[]) => l.push({ ...l[0], id: undefined })],
    ["機場代碼格式錯誤", (l: any[]) => (l[0].airportCodes = "NRT HND")],
    ["城市名稱空白", (l: any[]) => (l[0].cityName = " ")],
    ["國家代碼格式錯誤", (l: any[]) => (l[0].countryCode = "jp")],
    ["同一國家名稱不一致", (l: any[]) => (l[0].countryName = "日本國")],
    ["少了既有城市（不可刪除）", (l: any[]) => l.pop()],
    ["不存在的 id", (l: any[]) => (l[0].id = 999)],
    ["修改既有城市代碼", (l: any[]) => (l[0].cityCode = "XXX")],
  ])("不合理的清單：%s → 400，不寫入", async (_name, mutate) => {
    const cookie = await login();
    const list = await getList(cookie);
    mutate(list);
    expect((await call("PUT", "/api/admin/destinations", { destinations: list }, cookie)).status).toBe(400);
    expect(await getList(cookie)).toHaveLength(47);
    expect((await getList(cookie))[0].airportCodes).toBe("NRT,HND");
  });
});
