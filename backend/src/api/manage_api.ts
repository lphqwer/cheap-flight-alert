// 管理訂閱 API：GET／PUT／DELETE /api/manage?token=；只解析輸入、呼叫 service、輸出
import type { Deps, Env } from "../index";
import { cancelSubscription, readSubscription, resolveManageToken, updateConditions } from "../services/manage_service";

// 無效 token 一律同一回應，不透露原因
const INVALID = () => Response.json({ error: "invalid_token", message: "管理連結無效，請使用信中最新的連結。" }, { status: 404 });
const NOT_ACTIVE = () => Response.json({ error: "not_active", message: "此訂閱目前不是有效狀態，無法變更。" }, { status: 409 });

const subscriberOf = (request: Request, env: Env) => resolveManageToken(env.DB, new URL(request.url).searchParams.get("token") ?? "");

export async function getManage(request: Request, env: Env): Promise<Response> {
  const id = await subscriberOf(request, env);
  const sub = id === null ? null : await readSubscription(env.DB, id);
  return sub ? Response.json(sub) : INVALID();
}

export async function putManage(request: Request, env: Env, deps: Deps): Promise<Response> {
  const id = await subscriberOf(request, env);
  if (id === null) return INVALID();
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return Response.json({ error: "invalid_json", message: "送出的資料格式錯誤" }, { status: 400 });
  }
  const result = await updateConditions(env.DB, id, body, deps.now());
  if (result.kind === "invalid") return Response.json({ error: "validation", message: "訂閱條件有誤", errors: result.errors }, { status: 400 });
  if (result.kind === "not_active") return NOT_ACTIVE();
  return Response.json({ ok: true, message: "已儲存新的訂閱條件。" });
}

export async function deleteManage(request: Request, env: Env, deps: Deps): Promise<Response> {
  const id = await subscriberOf(request, env);
  if (id === null) return INVALID();
  return (await cancelSubscription(env.DB, id, deps.now())) ? Response.json({ ok: true, message: "已取消訂閱，之後不會再收到通知信。" }) : NOT_ACTIVE();
}
