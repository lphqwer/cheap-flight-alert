// 呼叫公開 API（/api/public/options、/api/subscriptions、/api/subscriptions/confirm）
import type { FieldError, SubscriptionInput } from "../../../shared/subscription_validation";

export interface PublicOptions {
  destinations: { id: number; countryCode: string; countryName: string; cityName: string }[];
  origins: { id: string; name: string }[];
  threshold: { default: number; min: number; max: number };
  full: boolean;
  today: string; // 回應當下的台灣日期
  now: string; // 回應當下的伺服器時間（UTC），用來算出本機時鐘的偏差
}

export interface ApiResult {
  status: number;
  body: { ok?: boolean; error?: string; message?: string; errors?: FieldError[] };
}

export async function call(path: string, init?: RequestInit): Promise<ApiResult> {
  const res = await fetch(path, init);
  const body = await res.json().catch(() => ({ error: "bad_response", message: `伺服器回應錯誤（${res.status}）` }));
  return { status: res.status, body };
}

export async function getOptions(): Promise<PublicOptions> {
  const res = await fetch("/api/public/options");
  if (!res.ok) throw new Error(`讀取選項失敗（${res.status}）`);
  return res.json();
}

export const postSubscription = (input: SubscriptionInput) =>
  call("/api/subscriptions", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(input) });

export const confirmSubscription = (token: string) => call(`/api/subscriptions/confirm?token=${encodeURIComponent(token)}`);
