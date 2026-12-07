// Ticket 04：管理訂閱。透過 Worker 路由入口 handleRequest 測 /api/manage，D1 為本機模擬，寄信用假的 sender。
import { env } from "cloudflare:test";
import { beforeEach, describe, expect, it } from "vitest";
import { handleRequest } from "../../backend/src/index";
import type { OutgoingMail } from "../../backend/src/integrations/gmail_smtp_sender";

const SITE = "https://cfa.example";
const INVITE_HASH = "43d67068c5aa8b56712b9e4d4044cf79d3cb668ce7c858b0db179cb157527562"; // AGENTS.md 測試向量
const T0 = new Date("2026-12-04T03:00:00Z"); // 台灣 2026-12-04 11:00
const EMAIL = "friend@example.com";

let sent: OutgoingMail[];
let now: Date;
const deps = { sender: async (mail: OutgoingMail) => void sent.push(mail), now: () => now };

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

const conditions = {
  countries: ["JP"],
  cityIds: [7], // 首爾
  origins: ["kaohsiung", "taipei"],
  anyTime: false,
  dateRanges: [{ start: "2026-12-20", end: "2027-01-10" }],
  minDays: 4,
  maxDays: 6,
  stops: "nonstop",
  thresholdPct: 20,
  maxPriceTwd: 15000,
};

const linkIn = (mail: OutgoingMail, path: string) => {
  const m = mail.text.match(new RegExp(`${SITE}${path}\\?token=([A-Za-z0-9_-]+)`));
  if (!m) throw new Error(`信中沒有 ${path} 連結：${mail.text}`);
  return m[1];
};

const subscriber = (email: string) => env.DB.prepare("SELECT * FROM subscribers WHERE email = ?").bind(email).first<Record<string, unknown>>();

/** 訂閱→確認→5 分鐘後再送出一次取得管理連結信；回傳信中的管理 token */
async function activeSubscriberToken(email = EMAIL): Promise<string> {
  await call("POST", "/api/subscriptions", { ...conditions, inviteCode: "test-invite", email });
  expect((await call("GET", `/api/subscriptions/confirm?token=${linkIn(sent.at(-1)!, "/confirm")}`)).status).toBe(200);
  now = new Date(now.getTime() + 5 * 60_000);
  await call("POST", "/api/subscriptions", { ...conditions, inviteCode: "test-invite", email });
  return linkIn(sent.at(-1)!, "/manage");
}

const manage = (method: string, token: string, body?: unknown) => call(method, `/api/manage?token=${encodeURIComponent(token)}`, body);

beforeEach(async () => {
  sent = [];
  now = T0;
  await env.DB.batch([
    env.DB.prepare("DELETE FROM mail_send_log"),
    env.DB.prepare("DELETE FROM manage_tokens"),
    env.DB.prepare("DELETE FROM one_time_tokens"),
    env.DB.prepare("DELETE FROM subscribers"),
    env.DB.prepare("UPDATE destinations SET enabled = 1"),
    env.DB.prepare("UPDATE settings SET invite_code_hash = ?, subscriber_limit = 50, threshold_min_pct = 10, threshold_max_pct = 60").bind(INVITE_HASH),
  ]);
});

describe("GET /api/manage", () => {
  it("有效的管理連結：回傳 email、狀態與全部條件", async () => {
    const token = await activeSubscriberToken();
    const res = await manage("GET", token);
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ email: EMAIL, status: "active", conditions, unavailableDestinations: [] });
  });

  it("隨時都行、無價格上限、最多轉機 1 次也原樣讀回", async () => {
    const token = await activeSubscriberToken();
    const next = { ...conditions, anyTime: true, dateRanges: [], maxPriceTwd: null, stops: "one_stop" };
    expect((await manage("PUT", token, next)).status).toBe(200);
    expect((await (await manage("GET", token)).json<any>()).conditions).toEqual(next);
  });

  it("同一訂閱者的多個管理連結都有效（舊信連結不失效）", async () => {
    const first = await activeSubscriberToken();
    now = new Date(now.getTime() + 5 * 60_000);
    await call("POST", "/api/subscriptions", { ...conditions, inviteCode: "test-invite", email: EMAIL });
    const second = linkIn(sent.at(-1)!, "/manage");
    expect(second).not.toBe(first);
    expect((await manage("GET", first)).status).toBe(200);
    expect((await manage("GET", second)).status).toBe(200);
  });
});

describe("PUT /api/manage", () => {
  it("修改後重新讀取得到新條件，舊條件明細被取代", async () => {
    const token = await activeSubscriberToken();
    const next = {
      countries: [],
      cityIds: [1, 7],
      origins: ["taichung"],
      anyTime: false,
      dateRanges: [
        { start: "2027-02-01", end: "2027-02-10" },
        { start: "2027-03-01", end: "2027-03-05" },
      ],
      minDays: 2,
      maxDays: 3,
      stops: "one_stop",
      thresholdPct: 35,
      maxPriceTwd: 9000,
    };
    const res = await manage("PUT", token, next);
    expect(res.status).toBe(200);
    expect(await res.json()).toMatchObject({ ok: true });
    expect(await (await manage("GET", token)).json()).toEqual({ email: EMAIL, status: "active", conditions: next, unavailableDestinations: [] });

    const sub = await subscriber(EMAIL);
    expect(sub).toMatchObject({ status: "active", threshold_pct: 35, max_price_twd: 9000, stops: "one_stop", min_days: 2, max_days: 3, updated_at: "2026-12-04T03:05:00Z" });
    const n = await env.DB.prepare("SELECT count(*) AS n FROM subscriber_destinations WHERE subscriber_id = ?").bind(sub!.id).first("n");
    expect(n).toBe(2);
  });

  it("違反驗證規則的修改被拒絕（400 附欄位錯誤），資料不變", async () => {
    const token = await activeSubscriberToken();
    const bad = [
      { ...conditions, countries: [], cityIds: [] },
      { ...conditions, origins: [] },
      { ...conditions, dateRanges: [] },
      { ...conditions, dateRanges: [{ start: "2026-12-03", end: "2026-12-10" }] }, // 早於今天
      { ...conditions, dateRanges: [{ start: "2027-12-01", end: "2027-12-10" }] }, // 超過 12 個月
      { ...conditions, minDays: 7, maxDays: 6 },
      { ...conditions, maxDays: 31 },
      { ...conditions, thresholdPct: 61 },
      { ...conditions, maxPriceTwd: 0 },
      { ...conditions, stops: "two_stops" },
    ];
    for (const body of bad) {
      const res = await manage("PUT", token, body);
      expect(res.status, JSON.stringify(body)).toBe(400);
      expect((await res.json<any>()).errors.length).toBeGreaterThan(0);
    }
    expect((await call("PUT", `/api/manage?token=${token}`, "{not json")).status).toBe(400);
    expect((await (await manage("GET", token)).json<any>()).conditions).toEqual(conditions);
  });

  it("門檻範圍取自 settings", async () => {
    const token = await activeSubscriberToken();
    await env.DB.prepare("UPDATE settings SET threshold_max_pct = 30, default_threshold_pct = 20").run();
    expect((await manage("PUT", token, { ...conditions, thresholdPct: 31 })).status).toBe(400);
    expect((await manage("PUT", token, { ...conditions, thresholdPct: 30 })).status).toBe(200);
  });

  it("已存的目的地被下架：GET 仍回傳原 ID；原樣送回被拒，移除該 ID 後可儲存（Review B-2，前端載入時移除）", async () => {
    const token = await activeSubscriberToken();
    await env.DB.prepare("UPDATE destinations SET enabled = 0 WHERE id = 7").run();
    const stored = (await (await manage("GET", token)).json<any>()).conditions;
    expect(stored.cityIds).toEqual([7]);
    expect((await manage("PUT", token, stored)).status).toBe(400);
    expect((await manage("PUT", token, { ...stored, cityIds: [], thresholdPct: 30 })).status).toBe(200);
    expect((await (await manage("GET", token)).json<any>()).conditions).toMatchObject({ countries: ["JP"], cityIds: [], thresholdPct: 30 });
  });

  it("GET 列出已選但已下架的目的地名稱：個別城市、以及已無啟用城市的整國（Review A-1）", async () => {
    const token = await activeSubscriberToken(); // 日本全國＋首爾
    expect((await (await manage("GET", token)).json<any>()).unavailableDestinations).toEqual([]);
    await env.DB.prepare("UPDATE destinations SET enabled = 0 WHERE id = 7").run();
    expect((await (await manage("GET", token)).json<any>()).unavailableDestinations).toEqual(["首爾"]);
    const jpName = await env.DB.prepare("SELECT country_name_zh FROM destinations WHERE country_code = 'JP' LIMIT 1").first("country_name_zh");
    await env.DB.prepare("UPDATE destinations SET enabled = 0 WHERE country_code = 'JP'").run();
    const body = await (await manage("GET", token)).json<any>();
    expect(body.unavailableDestinations).toEqual([`${jpName}（全部城市）`, "首爾"]);
    expect(body.conditions).toEqual(conditions); // 已存條件仍原樣回傳
  });

  it("不是 active（被停用或已取消）時不能修改：409，資料不變", async () => {
    const token = await activeSubscriberToken();
    await env.DB.prepare("UPDATE subscribers SET status = 'disabled'").run();
    expect((await manage("PUT", token, { ...conditions, thresholdPct: 40 })).status).toBe(409);
    expect((await subscriber(EMAIL))!.threshold_pct).toBe(20);
  });
});

describe("DELETE /api/manage（取消訂閱）", () => {
  it("狀態改為 unsubscribed、名額人數減 1；查價只展開 active，因此不再比對此人", async () => {
    await activeSubscriberToken("other@example.com");
    const token = await activeSubscriberToken();
    await env.DB.prepare("UPDATE settings SET subscriber_limit = 2").run();
    expect((await (await call("GET", "/api/public/options")).json<any>()).full).toBe(true);

    const res = await manage("DELETE", token);
    expect(res.status).toBe(200);
    expect(await res.json()).toMatchObject({ ok: true });
    expect(await subscriber(EMAIL)).toMatchObject({ status: "unsubscribed", updated_at: "2026-12-04T03:10:00Z" });
    expect((await (await call("GET", "/api/public/options")).json<any>()).full).toBe(false);
    // 查價程式（route_planner）只展開 status = 'active' 的訂閱
    const active = await env.DB.prepare("SELECT email FROM subscribers WHERE status = 'active'").all();
    expect(active.results).toEqual([{ email: "other@example.com" }]);

    // 再按一次取消連結仍顯示成功；管理頁可看到已取消、但不能再修改
    expect((await manage("DELETE", token)).status).toBe(200);
    expect(await (await manage("GET", token)).json()).toMatchObject({ status: "unsubscribed" });
    expect((await manage("PUT", token, conditions)).status).toBe(409);
  });

  it("取消後可重新訂閱，舊管理連結也回到可用", async () => {
    const token = await activeSubscriberToken();
    await manage("DELETE", token);
    now = new Date(now.getTime() + 5 * 60_000);
    await call("POST", "/api/subscriptions", { ...conditions, inviteCode: "test-invite", email: EMAIL });
    expect((await call("GET", `/api/subscriptions/confirm?token=${linkIn(sent.at(-1)!, "/confirm")}`)).status).toBe(200);
    expect(await (await manage("GET", token)).json()).toMatchObject({ status: "active" });
  });

  it("取消 pending 訂閱後，之前寄出的確認連結失效；之後重新申請的新連結仍可確認（Review B-1）", async () => {
    const token = await activeSubscriberToken();
    await manage("DELETE", token);
    now = new Date(now.getTime() + 5 * 60_000);
    await call("POST", "/api/subscriptions", { ...conditions, inviteCode: "test-invite", email: EMAIL });
    const oldConfirm = linkIn(sent.at(-1)!, "/confirm");
    expect(await subscriber(EMAIL)).toMatchObject({ status: "pending" });

    expect((await manage("DELETE", token)).status).toBe(200); // 以舊管理連結取消 pending
    now = new Date(now.getTime() + 5 * 60_000);
    await call("POST", "/api/subscriptions", { ...conditions, thresholdPct: 40, inviteCode: "test-invite", email: EMAIL });
    const newConfirm = linkIn(sent.at(-1)!, "/confirm");

    expect((await call("GET", `/api/subscriptions/confirm?token=${oldConfirm}`)).status).not.toBe(200);
    expect(await subscriber(EMAIL)).toMatchObject({ status: "pending" });
    expect((await call("GET", `/api/subscriptions/confirm?token=${newConfirm}`)).status).toBe(200);
    expect(await subscriber(EMAIL)).toMatchObject({ status: "active", threshold_pct: 40 });
  });

  it("被管理者停用的訂閱不能用取消改變狀態（避免繞過停用重新訂閱）", async () => {
    const token = await activeSubscriberToken();
    await env.DB.prepare("UPDATE subscribers SET status = 'disabled'").run();
    expect((await manage("DELETE", token)).status).toBe(409);
    expect((await subscriber(EMAIL))!.status).toBe("disabled");
  });
});

describe("無效或被竄改的 token", () => {
  it("缺少、亂造、改一個字元、其他用途的 token：一律 404 同一回應，不讀寫任何資料", async () => {
    const token = await activeSubscriberToken();
    const confirmToken = linkIn(sent[0], "/confirm");
    const tampered = token.slice(0, -1) + (token.endsWith("A") ? "B" : "A");
    const before = await subscriber(EMAIL);
    const paths = ["/api/manage", "/api/manage?token=", `/api/manage?token=${tampered}`, `/api/manage?token=${"x".repeat(43)}`, `/api/manage?token=${confirmToken}`];
    const bodies = new Set<string>();
    for (const path of paths) {
      for (const method of ["GET", "PUT", "DELETE"]) {
        const res = await call(method, path, method === "PUT" ? { ...conditions, thresholdPct: 50 } : undefined);
        expect(res.status, `${method} ${path}`).toBe(404);
        const text = await res.text();
        expect(text).not.toContain(EMAIL);
        bodies.add(text);
      }
    }
    expect(bodies.size).toBe(1);
    expect(await subscriber(EMAIL)).toEqual(before);
  });

  it("無效 token 送出不合規的 PUT 也是 404（不透露驗證規則以外的資訊，也不先驗證內容）", async () => {
    expect((await call("PUT", "/api/manage?token=nope", "{not json")).status).toBe(404);
  });
});
