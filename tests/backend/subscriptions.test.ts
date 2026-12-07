// Ticket 03：訂閱與確認。透過 Worker 路由入口 handleRequest 測公開 API，D1 為本機模擬，寄信用假的 sender。
import { env } from "cloudflare:test";
import { beforeEach, describe, expect, it } from "vitest";
import { handleRequest } from "../../backend/src/index";
import type { OutgoingMail } from "../../backend/src/integrations/gmail_smtp_sender";

const SITE = "https://cfa.example";
// AGENTS.md 測試向量：pepper test-pepper、邀請碼 "  test-invite " 的雜湊
const INVITE_HASH = "43d67068c5aa8b56712b9e4d4044cf79d3cb668ce7c858b0db179cb157527562";
const T0 = new Date("2026-12-04T03:00:00Z"); // 台灣 2026-12-04 11:00
const MIN = 60_000;

let sent: OutgoingMail[];
let now: Date;
let senderFails: boolean;
const deps = {
  sender: async (mail: OutgoingMail) => {
    if (senderFails) throw new Error("SMTP down");
    sent.push(mail);
  },
  now: () => now,
};

const call = (method: string, path: string, body?: unknown) =>
  handleRequest(
    new Request(`${SITE}${path}`, {
      method,
      headers: body === undefined ? {} : { "content-type": "application/json" },
      body: body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body),
    }),
    env,
    deps,
  );

const form = (patch: Record<string, unknown> = {}) => ({
  inviteCode: "test-invite",
  email: "friend@example.com",
  countries: ["JP"],
  cityIds: [7], // 首爾
  origins: ["taipei", "kaohsiung"],
  anyTime: false,
  dateRanges: [{ start: "2026-12-20", end: "2027-01-10" }],
  minDays: 4,
  maxDays: 6,
  stops: "nonstop",
  thresholdPct: 20,
  maxPriceTwd: 15000,
  ...patch,
});

const linkIn = (mail: OutgoingMail, path: string) => {
  const m = mail.text.match(new RegExp(`${SITE}${path}\\?token=([A-Za-z0-9_-]+)`));
  if (!m) throw new Error(`信中沒有 ${path} 連結：${mail.text}`);
  return m[1];
};

const sha256Hex = async (s: string) =>
  [...new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)))]
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");

const subscriber = (email: string) =>
  env.DB.prepare("SELECT * FROM subscribers WHERE email = ?").bind(email).first<Record<string, unknown>>();

async function subscribeAndConfirm(email: string) {
  await call("POST", "/api/subscriptions", form({ email }));
  const token = linkIn(sent.at(-1)!, "/confirm");
  expect((await call("GET", `/api/subscriptions/confirm?token=${token}`)).status).toBe(200);
}

beforeEach(async () => {
  sent = [];
  now = T0;
  senderFails = false;
  await env.DB.batch([
    env.DB.prepare("DELETE FROM mail_send_log"),
    env.DB.prepare("DELETE FROM manage_tokens"),
    env.DB.prepare("DELETE FROM one_time_tokens"),
    env.DB.prepare("DELETE FROM subscribers"),
    env.DB.prepare("UPDATE destinations SET enabled = 1"),
    env.DB.prepare(
      "UPDATE settings SET invite_code_hash = ?, subscriber_limit = 50, default_threshold_pct = 20, threshold_min_pct = 10, threshold_max_pct = 60",
    ).bind(INVITE_HASH),
  ]);
});

describe("GET /api/public/options", () => {
  it("回傳啟用的目的地、出發地、門檻設定、是否額滿與台灣今天日期", async () => {
    await env.DB.prepare("UPDATE destinations SET enabled = 0 WHERE city_code = 'ROM'").run();
    const res = await call("GET", "/api/public/options");
    expect(res.status).toBe(200);
    const body = await res.json<any>();
    expect(body.destinations).toHaveLength(46);
    expect(body.destinations[0]).toEqual({ id: 1, countryCode: "JP", countryName: "日本", cityName: "東京" });
    expect(body.destinations.some((d: any) => d.cityName === "羅馬")).toBe(false);
    expect(body.origins.map((o: any) => o.id)).toEqual(["taipei", "taichung", "kaohsiung"]);
    expect(body.origins[0]).toEqual({ id: "taipei", name: "台北" });
    expect(body.threshold).toEqual({ default: 20, min: 10, max: 60 });
    expect(body.full).toBe(false);
    expect(body.today).toBe("2026-12-04");
    expect(body.now).toBe("2026-12-04T03:00:00Z"); // 前端據此校正本機時鐘（Review A-2）
  });
});

describe("POST /api/subscriptions 與確認", () => {
  it("正確邀請碼＋有效條件：建立 pending、寄確認信；點連結後為 active", async () => {
    const res = await call("POST", "/api/subscriptions", form({ email: " Friend@Example.com " }));
    expect(res.status).toBe(202);
    expect(sent).toHaveLength(1);
    expect(sent[0].to).toBe("friend@example.com");
    const sub = await subscriber("friend@example.com");
    expect(sub).toMatchObject({ status: "pending", threshold_pct: 20, max_price_twd: 15000, stops: "nonstop", min_days: 4, max_days: 6, any_time: 0 });

    const dests = await env.DB.prepare("SELECT country_code, destination_id FROM subscriber_destinations WHERE subscriber_id = ? ORDER BY country_code").bind(sub!.id).all();
    expect(dests.results).toEqual([{ country_code: "JP", destination_id: null }, { country_code: "KR", destination_id: 7 }]);
    const origins = await env.DB.prepare("SELECT origin_id FROM subscriber_origins WHERE subscriber_id = ? ORDER BY origin_id").bind(sub!.id).all();
    expect(origins.results.map((r) => r.origin_id)).toEqual(["kaohsiung", "taipei"]);
    const ranges = await env.DB.prepare("SELECT start_date, end_date FROM subscriber_date_ranges WHERE subscriber_id = ?").bind(sub!.id).all();
    expect(ranges.results).toEqual([{ start_date: "2026-12-20", end_date: "2027-01-10" }]);

    const token = linkIn(sent[0], "/confirm");
    const stored = await env.DB.prepare("SELECT token_hash, expires_at FROM one_time_tokens").all();
    expect(stored.results).toEqual([{ token_hash: await sha256Hex(token), expires_at: "2026-12-05T03:00:00Z" }]);

    const confirm = await call("GET", `/api/subscriptions/confirm?token=${token}`);
    expect(confirm.status).toBe(200);
    expect(await confirm.json()).toMatchObject({ ok: true });
    expect(await subscriber("friend@example.com")).toMatchObject({ status: "active", confirmed_at: "2026-12-04T03:00:00Z" });
  });

  it("隨時都行：any_time=1 且不存日期區間", async () => {
    await call("POST", "/api/subscriptions", form({ anyTime: true, dateRanges: [] }));
    const sub = await subscriber("friend@example.com");
    expect(sub!.any_time).toBe(1);
    const n = await env.DB.prepare("SELECT count(*) AS n FROM subscriber_date_ranges").first("n");
    expect(n).toBe(0);
  });

  it("21 段日期區間可送出並全部寫入（Review A-1）", async () => {
    const ranges = Array.from({ length: 21 }, (_, i) => ({ start: `2027-02-${String(i + 1).padStart(2, "0")}`, end: `2027-02-${String(i + 1).padStart(2, "0")}` }));
    expect((await call("POST", "/api/subscriptions", form({ dateRanges: ranges }))).status).toBe(202);
    expect(await env.DB.prepare("SELECT count(*) AS n FROM subscriber_date_ranges").first("n")).toBe(21);
  });

  it("錯誤邀請碼：403 並說明原因，不寄信、不建立訂閱", async () => {
    const res = await call("POST", "/api/subscriptions", form({ inviteCode: "wrong" }));
    expect(res.status).toBe(403);
    expect(await res.json()).toEqual({ error: "invalid_invite_code", message: "邀請碼錯誤" });
    expect(sent).toHaveLength(0);
    expect(await subscriber("friend@example.com")).toBeNull();
  });

  it("邀請碼區分大小寫，前後空白不影響", async () => {
    expect((await call("POST", "/api/subscriptions", form({ inviteCode: "TEST-INVITE" }))).status).toBe(403);
    expect((await call("POST", "/api/subscriptions", form({ inviteCode: "  test-invite  " }))).status).toBe(202);
  });

  it("尚未設定邀請碼時一律拒絕", async () => {
    await env.DB.prepare("UPDATE settings SET invite_code_hash = NULL").run();
    expect((await call("POST", "/api/subscriptions", form())).status).toBe(403);
  });

  it.each([
    ["沒有目的地", { countries: [], cityIds: [] }, "destinations"],
    ["沒有出發地", { origins: [] }, "origins"],
    ["沒有日期", { dateRanges: [] }, "dateRanges"],
    ["日期早於今天", { dateRanges: [{ start: "2026-12-03", end: "2026-12-10" }] }, "dateRanges"],
    ["日期超過 12 個月", { dateRanges: [{ start: "2027-12-01", end: "2027-12-05" }] }, "dateRanges"],
    ["天數顛倒", { minDays: 6, maxDays: 4 }, "days"],
    ["天數超過 30", { maxDays: 31 }, "days"],
    ["門檻超出範圍", { thresholdPct: 61 }, "thresholdPct"],
    ["價格上限非正整數", { maxPriceTwd: -1 }, "maxPriceTwd"],
    ["email 錯誤", { email: "nope" }, "email"],
    ["停用的城市", { cityIds: [47] }, "destinations"],
  ])("驗證規則：%s → 400，不寄信", async (_name, patch, field) => {
    await env.DB.prepare("UPDATE destinations SET enabled = 0 WHERE id = 47").run();
    const res = await call("POST", "/api/subscriptions", form(patch));
    expect(res.status).toBe(400);
    const body = await res.json<any>();
    expect(body.error).toBe("validation");
    expect(body.errors.map((e: any) => e.field)).toEqual([field]);
    expect(sent).toHaveLength(0);
    expect(await subscriber("friend@example.com")).toBeNull();
  });

  it("門檻範圍取自 settings", async () => {
    await env.DB.prepare("UPDATE settings SET threshold_min_pct = 30, default_threshold_pct = 30").run();
    expect((await call("POST", "/api/subscriptions", form({ thresholdPct: 20 }))).status).toBe(400);
  });

  it("非 JSON 內容 → 400", async () => {
    const res = await call("POST", "/api/subscriptions", "{not json");
    expect(res.status).toBe(400);
    expect(sent).toHaveLength(0);
  });

  it("確認連結 24 小時內有效，超過即失效", async () => {
    await call("POST", "/api/subscriptions", form());
    const token = linkIn(sent[0], "/confirm");
    now = new Date(T0.getTime() + 24 * 60 * MIN + 1000);
    const res = await call("GET", `/api/subscriptions/confirm?token=${token}`);
    expect(res.status).toBe(400);
    expect(await res.json()).toEqual({ error: "invalid_token", message: "確認連結無效或已過期" });
    expect((await subscriber("friend@example.com"))!.status).toBe("pending");

    now = new Date(T0.getTime() + 24 * 60 * MIN - 1000);
    expect((await call("GET", `/api/subscriptions/confirm?token=${token}`)).status).toBe(200);
  });

  it("確認連結只能用一次", async () => {
    await call("POST", "/api/subscriptions", form());
    const token = linkIn(sent[0], "/confirm");
    expect((await call("GET", `/api/subscriptions/confirm?token=${token}`)).status).toBe(200);
    expect((await call("GET", `/api/subscriptions/confirm?token=${token}`)).status).toBe(400);
  });

  it("無效或空白 token → 400", async () => {
    expect((await call("GET", "/api/subscriptions/confirm?token=forged")).status).toBe(400);
    expect((await call("GET", "/api/subscriptions/confirm")).status).toBe(400);
  });

  it("已是 active 的 email 再送出：只寄管理連結信、不重複建立、回應與新訂閱相同", async () => {
    const fresh = await call("POST", "/api/subscriptions", form({ email: "other@example.com" }));
    const freshBody = await fresh.json();

    await subscribeAndConfirm("friend@example.com");
    now = new Date(T0.getTime() + 5 * MIN);
    sent = [];
    const res = await call("POST", "/api/subscriptions", form({ email: "FRIEND@example.com", thresholdPct: 50 }));
    expect(res.status).toBe(fresh.status);
    expect(await res.json()).toEqual(freshBody);

    expect(sent).toHaveLength(1);
    const mail = sent[0];
    expect(mail.to).toBe("friend@example.com");
    const token = linkIn(mail, "/manage");
    expect(mail.text).toContain(`${SITE}/manage?token=${token}&action=unsubscribe`);
    expect(mail.headers?.["List-Unsubscribe"]).toBe(`<${SITE}/manage?token=${token}&action=unsubscribe>`);
    expect(mail.text).not.toContain("/confirm");

    const rows = await env.DB.prepare("SELECT id, status, threshold_pct FROM subscribers WHERE email = 'friend@example.com'").all();
    expect(rows.results).toHaveLength(1);
    expect(rows.results[0]).toMatchObject({ status: "active", threshold_pct: 20 });
    // 管理 token 只存 SHA-256 雜湊（跨 Ticket 約定，見 AGENTS.md）
    const mt = await env.DB.prepare("SELECT subscriber_id FROM manage_tokens WHERE token_hash = ?").bind(await sha256Hex(token)).first("subscriber_id");
    expect(mt).toBe(rows.results[0].id);
  });

  it("同一 email 5 分鐘內重複送出只寄 1 封，回應相同；滿 5 分鐘後可再寄", async () => {
    const first = await call("POST", "/api/subscriptions", form());
    now = new Date(T0.getTime() + 4 * MIN);
    const second = await call("POST", "/api/subscriptions", form());
    expect(second.status).toBe(first.status);
    expect(await second.json()).toEqual(await first.json());
    expect(sent).toHaveLength(1);

    now = new Date(T0.getTime() + 5 * MIN);
    await call("POST", "/api/subscriptions", form());
    expect(sent).toHaveLength(2);
    expect((await call("POST", "/api/subscriptions", form({ email: "other@example.com" }))).status).toBe(202);
    expect(sent).toHaveLength(3); // 頻率限制以 email 為單位
  });

  it("確認信與管理連結信合計 5 分鐘內最多 1 封", async () => {
    await subscribeAndConfirm("friend@example.com");
    now = new Date(T0.getTime() + 2 * MIN);
    await call("POST", "/api/subscriptions", form());
    expect(sent).toHaveLength(1);
  });

  it("寄信失敗 → 502，且不佔用 5 分鐘額度", async () => {
    senderFails = true;
    const res = await call("POST", "/api/subscriptions", form());
    expect(res.status).toBe(502);
    senderFails = false;
    expect((await call("POST", "/api/subscriptions", form())).status).toBe(202);
    expect(sent).toHaveLength(1);
  });

  it("被管理者停用的 email：回應相同，但不寄信、不改狀態", async () => {
    await subscribeAndConfirm("friend@example.com");
    await env.DB.prepare("UPDATE subscribers SET status = 'disabled'").run();
    now = new Date(T0.getTime() + 10 * MIN);
    sent = [];
    expect((await call("POST", "/api/subscriptions", form())).status).toBe(202);
    expect(sent).toHaveLength(0);
    expect((await subscriber("friend@example.com"))!.status).toBe("disabled");
  });

  it("已取消訂閱的 email 可重新訂閱：回到 pending 並寄確認信，條件更新", async () => {
    await subscribeAndConfirm("friend@example.com");
    await env.DB.prepare("UPDATE subscribers SET status = 'unsubscribed'").run();
    now = new Date(T0.getTime() + 10 * MIN);
    await call("POST", "/api/subscriptions", form({ thresholdPct: 40, origins: ["taichung"] }));
    expect(await subscriber("friend@example.com")).toMatchObject({ status: "pending", threshold_pct: 40, confirmed_at: null });
    const origins = await env.DB.prepare("SELECT origin_id FROM subscriber_origins").all();
    expect(origins.results).toEqual([{ origin_id: "taichung" }]);
    expect((await call("GET", `/api/subscriptions/confirm?token=${linkIn(sent.at(-1)!, "/confirm")}`)).status).toBe(200);
  });
});

describe("重送與確認交錯（Review B-3）", () => {
  it("重送讀到 pending 後、寫入前被確認為 active：改寄管理連結信、回應相同、不覆寫已確認條件", async () => {
    const fresh = await call("POST", "/api/subscriptions", form({ email: "other@example.com" }));
    const freshBody = await fresh.json();
    await call("POST", "/api/subscriptions", form());
    const token = linkIn(sent.at(-1)!, "/confirm");
    now = new Date(T0.getTime() + 6 * MIN);
    sent = [];

    // 重送的第一個 batch（寫入條件）執行前，插入一次確認請求
    let raced = false;
    const db = new Proxy(env.DB, {
      get(target, prop) {
        if (prop === "batch")
          return async (statements: D1PreparedStatement[]) => {
            if (!raced) {
              raced = true;
              expect((await call("GET", `/api/subscriptions/confirm?token=${token}`)).status).toBe(200);
            }
            return target.batch(statements);
          };
        const value = Reflect.get(target, prop);
        return typeof value === "function" ? value.bind(target) : value;
      },
    });
    const req = new Request(`${SITE}/api/subscriptions`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(form({ thresholdPct: 50, origins: ["taichung"] })),
    });
    const res = await handleRequest(req, { ...env, DB: db }, deps);

    expect(raced).toBe(true);
    expect(res.status).toBe(fresh.status);
    expect(await res.json()).toEqual(freshBody);
    expect(sent).toHaveLength(1);
    expect(sent[0].text).toContain(`${SITE}/manage?token=`);
    expect(await subscriber("friend@example.com")).toMatchObject({ status: "active", threshold_pct: 20 });
    const origins = await env.DB.prepare("SELECT origin_id FROM subscriber_origins s JOIN subscribers u ON u.id = s.subscriber_id WHERE u.email = 'friend@example.com' ORDER BY origin_id").all();
    expect(origins.results.map((r) => r.origin_id)).toEqual(["kaohsiung", "taipei"]);
  });
});

describe("名額", () => {
  it("額滿時 options 顯示額滿、送出被拒、確認連結回應名額已滿；空出名額後原連結仍可確認", async () => {
    await call("POST", "/api/subscriptions", form({ email: "late@example.com" }));
    const lateToken = linkIn(sent[0], "/confirm");
    await subscribeAndConfirm("first@example.com");
    await env.DB.prepare("UPDATE settings SET subscriber_limit = 1").run();

    expect((await (await call("GET", "/api/public/options")).json<any>()).full).toBe(true);

    sent = [];
    const rejected = await call("POST", "/api/subscriptions", form({ email: "new@example.com" }));
    expect(rejected.status).toBe(409);
    expect(await rejected.json()).toEqual({ error: "quota_full", message: "名額已滿" });
    expect(sent).toHaveLength(0);
    expect(await subscriber("new@example.com")).toBeNull();

    const confirm = await call("GET", `/api/subscriptions/confirm?token=${lateToken}`);
    expect(confirm.status).toBe(409);
    expect(await confirm.json()).toEqual({ error: "quota_full", message: "名額已滿" });
    expect((await subscriber("late@example.com"))!.status).toBe("pending");

    await env.DB.prepare("UPDATE subscribers SET status = 'unsubscribed' WHERE email = 'first@example.com'").run();
    expect((await (await call("GET", "/api/public/options")).json<any>()).full).toBe(false);
    expect((await call("GET", `/api/subscriptions/confirm?token=${lateToken}`)).status).toBe(200);
  });

  it("pending 不佔名額", async () => {
    await env.DB.prepare("UPDATE settings SET subscriber_limit = 1").run();
    await call("POST", "/api/subscriptions", form({ email: "a@example.com" }));
    await call("POST", "/api/subscriptions", form({ email: "b@example.com" }));
    expect(sent).toHaveLength(2);
    expect((await call("GET", `/api/subscriptions/confirm?token=${linkIn(sent[1], "/confirm")}`)).status).toBe(200);
    expect((await call("GET", `/api/subscriptions/confirm?token=${linkIn(sent[0], "/confirm")}`)).status).toBe(409);
  });
});

describe("路由", () => {
  it("未知的 /api 路徑 → 404", async () => {
    expect((await call("GET", "/api/nope")).status).toBe(404);
    expect((await call("DELETE", "/api/subscriptions")).status).toBe(404);
  });
});
