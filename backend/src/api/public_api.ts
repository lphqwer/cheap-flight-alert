// 公開 API：只解析輸入、呼叫 service、輸出
import type { Deps, Env } from "../index";
import { MailSendError } from "../services/mail_rate_limit_service";
import { confirmSubscription, getPublicOptions, subscribe } from "../services/subscription_service";

export const SUBSCRIBE_ACCEPTED_MESSAGE = "已收到申請，請到信箱收信並依信中說明完成（新訂閱請在 24 小時內點確認連結）。";
const QUOTA_FULL = { error: "quota_full", message: "名額已滿" };

export async function getOptions(_request: Request, env: Env, deps: Deps): Promise<Response> {
  return Response.json(await getPublicOptions(env.DB, deps.now()));
}

export async function postSubscription(request: Request, env: Env, deps: Deps): Promise<Response> {
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return Response.json({ error: "invalid_json", message: "送出的資料格式錯誤" }, { status: 400 });
  }
  try {
    const result = await subscribe(
      { db: env.DB, pepper: env.TOKEN_PEPPER, sender: deps.sender, now: deps.now(), siteUrl: new URL(request.url).origin },
      body,
    );
    switch (result.kind) {
      case "invalid":
        return Response.json({ error: "validation", message: "訂閱條件有誤", errors: result.errors }, { status: 400 });
      case "invalid_invite_code":
        return Response.json({ error: "invalid_invite_code", message: "邀請碼錯誤" }, { status: 403 });
      case "quota_full":
        return Response.json(QUOTA_FULL, { status: 409 });
      case "accepted":
        return Response.json({ ok: true, message: SUBSCRIBE_ACCEPTED_MESSAGE }, { status: 202 });
    }
  } catch (e) {
    if (!(e instanceof MailSendError)) throw e;
    console.error("寄信失敗", e.message);
    return Response.json({ error: "mail_failed", message: "寄信失敗，請稍後再試" }, { status: 502 });
  }
}

export async function getConfirm(request: Request, env: Env, deps: Deps): Promise<Response> {
  const token = new URL(request.url).searchParams.get("token") ?? "";
  const result = await confirmSubscription(env.DB, token, deps.now());
  if (result === "confirmed") return Response.json({ ok: true, message: "訂閱成功！有便宜機票時會寄信通知您。" });
  if (result === "quota_full") return Response.json(QUOTA_FULL, { status: 409 });
  return Response.json({ error: "invalid_token", message: "確認連結無效或已過期" }, { status: 400 });
}
