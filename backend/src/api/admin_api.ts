// 後台 API：除了要登入連結與換 session 外，一律先檢查 session cookie
import type { Deps, Env } from "../index";
import {
  getAdminSettings,
  getInviteCode,
  listAllDestinations,
  listSubscribers,
  disableSubscriber,
  listRuns,
  listNotifications,
  listTrendRoutes,
} from "../repositories/admin_repository";
import { countActiveSubscribers } from "../repositories/subscriber_repository";
import { MailSendError } from "../services/mail_rate_limit_service";
import {
  ADMIN_SESSION_TTL_MS,
  changeInviteCode,
  createSession,
  isAdmin,
  priceTrend,
  replaceDestinations,
  requestLoginLink,
  saveSettings,
  type Saved,
} from "../services/admin_service";
import { utcIso } from "../services/token_crypto";

type Handler = (request: Request, env: Env, deps: Deps) => Promise<Response>;

const COOKIE = "cfa_admin";

const readJson = (request: Request) => request.json().catch(() => null);

function sessionCookie(request: Request): string | null {
  for (const part of (request.headers.get("cookie") ?? "").split(";")) {
    const [k, v] = part.trim().split("=");
    if (k === COOKIE && v) return v;
  }
  return null;
}

/** 未登入或 session 過期 → 401；回應（含明文邀請碼、訂閱者 email）一律不留快取 */
const requireAdmin =
  (handler: Handler): Handler =>
  async (request, env, deps) => {
    const res = (await isAdmin(env.DB, sessionCookie(request), deps.now()))
      ? await handler(request, env, deps)
      : Response.json({ error: "unauthorized", message: "請先登入" }, { status: 401 });
    res.headers.set("cache-control", "no-store");
    return res;
  };

const savedResponse = <T>(r: Saved<T>, body: (v: T) => unknown) =>
  r.ok ? Response.json(body(r.value)) : Response.json({ error: "validation", message: r.message }, { status: 400 });

export async function postLoginLink(request: Request, env: Env, deps: Deps): Promise<Response> {
  const body = (await readJson(request)) as { email?: unknown } | null;
  try {
    await requestLoginLink(
      { db: env.DB, sender: deps.sender, now: deps.now(), siteUrl: new URL(request.url).origin, adminEmail: env.ADMIN_EMAIL },
      body?.email,
    );
  } catch (e) {
    // 寄信失敗也回同一個回應，不透露輸入的是否為管理者 email
    if (!(e instanceof MailSendError)) throw e;
    console.error("後台登入信寄送失敗", e.message);
  }
  return Response.json({ ok: true, message: "如果這是管理者的 email，登入連結已寄出（15 分鐘內有效）。" }, { status: 202 });
}

export async function getSession(request: Request, env: Env, deps: Deps): Promise<Response> {
  const token = new URL(request.url).searchParams.get("token") ?? "";
  const session = await createSession(env.DB, token, deps.now());
  if (!session) return Response.json({ error: "invalid_token", message: "登入連結無效或已過期，請重新索取。" }, { status: 400 });
  const cookie = `${COOKIE}=${session}; Path=/api/admin; Max-Age=${ADMIN_SESSION_TTL_MS / 1000}; HttpOnly; Secure; SameSite=Strict`;
  return Response.json({ ok: true }, { headers: { "set-cookie": cookie, "cache-control": "no-store" } });
}

export const getSettings = requireAdmin(async (_request, env) => Response.json(await getAdminSettings(env.DB)));

export const putSettings = requireAdmin(async (request, env, deps) =>
  savedResponse(await saveSettings(env.DB, await readJson(request), deps.now()), (v) => v),
);

export const getInviteCodeHandler = requireAdmin(async (_request, env) => Response.json({ inviteCode: await getInviteCode(env.DB) }));

export const putInviteCode = requireAdmin(async (request, env, deps) =>
  savedResponse(await changeInviteCode(env.DB, env.TOKEN_PEPPER, await readJson(request), deps.now()), (inviteCode) => ({ inviteCode })),
);

export const getSubscribers = requireAdmin(async (_request, env) => {
  const [subscribers, activeCount, settings] = await Promise.all([listSubscribers(env.DB), countActiveSubscribers(env.DB), getAdminSettings(env.DB)]);
  return Response.json({ activeCount, limit: settings.subscriberLimit, subscribers });
});

export const postDisableSubscriber = requireAdmin(async (request, env, deps) => {
  const id = Number(new URL(request.url).pathname.split("/").at(-2));
  if (!(await disableSubscriber(env.DB, id, utcIso(deps.now())))) return Response.json({ error: "not_found", message: "找不到這位訂閱者" }, { status: 404 });
  return Response.json({ ok: true });
});

export const getDestinations = requireAdmin(async (_request, env) => Response.json({ destinations: await listAllDestinations(env.DB) }));

export const putDestinations = requireAdmin(async (request, env) =>
  savedResponse(await replaceDestinations(env.DB, await readJson(request)), (destinations) => ({ destinations })),
);

// 只讀頁：顯示最近一段（約 30 天 × 2 時段含重試；寄信紀錄最近 200 封）
export const getRuns = requireAdmin(async (_request, env) => Response.json(await listRuns(env.DB, 120)));

export const getNotifications = requireAdmin(async (_request, env) => Response.json({ notifications: await listNotifications(env.DB, 200) }));

/** 不帶參數：可選的航線；帶 direction、originId、destinationId、stops：該航線每日最低價 */
export const getPriceTrends = requireAdmin(async (request, env) => {
  const q = new URL(request.url).searchParams;
  if (q.toString() === "") return Response.json({ routes: await listTrendRoutes(env.DB) });
  return savedResponse(await priceTrend(env.DB, q), (points) => ({ points }));
});
