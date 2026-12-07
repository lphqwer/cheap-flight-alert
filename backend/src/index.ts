import * as admin from "./api/admin_api";
import { deleteManage, getManage, putManage } from "./api/manage_api";
import { getConfirm, getOptions, postSubscription } from "./api/public_api";
import { consoleMailSender, gmailSmtpSender, type MailSender } from "./integrations/gmail_smtp_sender";

export interface Env {
  ASSETS: Fetcher;
  DB: D1Database;
  GMAIL_USER: string;
  GMAIL_APP_PASSWORD: string;
  ADMIN_EMAIL: string;
  TOKEN_PEPPER: string;
  MAIL_LOG_ONLY?: string; // 只給本機 wrangler dev：設 "1" 時不寄信，信件印到 console
}

/** 可替換的外部依賴：測試注入假的 sender 與時鐘 */
export interface Deps {
  sender: MailSender;
  now: () => Date;
}

type Handler = (request: Request, env: Env, deps: Deps) => Promise<Response>;

// API 路由表：key 為「方法 路徑」，路徑中的數字段以 {id} 比對；04、08、09 在此加入各自的路由
const routes: Record<string, Handler> = {
  "GET /api/public/options": getOptions,
  "POST /api/subscriptions": postSubscription,
  "GET /api/subscriptions/confirm": getConfirm,
  "GET /api/manage": getManage,
  "PUT /api/manage": putManage,
  "DELETE /api/manage": deleteManage,
  "POST /api/admin/login-link": admin.postLoginLink,
  "GET /api/admin/session": admin.getSession,
  "GET /api/admin/settings": admin.getSettings,
  "PUT /api/admin/settings": admin.putSettings,
  "GET /api/admin/invite-code": admin.getInviteCodeHandler,
  "PUT /api/admin/invite-code": admin.putInviteCode,
  "GET /api/admin/subscribers": admin.getSubscribers,
  "POST /api/admin/subscribers/{id}/disable": admin.postDisableSubscriber,
  "GET /api/admin/destinations": admin.getDestinations,
  "PUT /api/admin/destinations": admin.putDestinations,
  "GET /api/admin/runs": admin.getRuns,
  "GET /api/admin/notifications": admin.getNotifications,
  "GET /api/admin/price-trends": admin.getPriceTrends,
};

export async function handleRequest(request: Request, env: Env, deps: Deps): Promise<Response> {
  const { pathname } = new URL(request.url);
  if (pathname === "/api" || pathname.startsWith("/api/")) {
    const handler = routes[`${request.method} ${pathname.replace(/\/\d+(?=\/|$)/g, "/{id}")}`];
    return handler ? handler(request, env, deps) : Response.json({ error: "not_found" }, { status: 404 });
  }
  return env.ASSETS.fetch(request);
}

export default {
  fetch(request: Request, env: Env): Promise<Response> {
    const sender = env.MAIL_LOG_ONLY === "1" ? consoleMailSender : gmailSmtpSender(env);
    return handleRequest(request, env, { sender, now: () => new Date() });
  },
} satisfies ExportedHandler<Env>;
