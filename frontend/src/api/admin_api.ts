// 呼叫後台 API（/api/admin/*）；session 在 HttpOnly cookie，同源 fetch 會自動帶上

export interface AdminSettings {
  defaultThresholdPct: number;
  thresholdMinPct: number;
  thresholdMaxPct: number;
  subscriberLimit: number;
}

export interface AdminSubscriber {
  id: number;
  email: string;
  status: "pending" | "active" | "disabled" | "unsubscribed";
  createdAt: string;
  confirmedAt: string | null;
}

export interface AdminDestination {
  id?: number;
  countryCode: string;
  countryName: string;
  countrySort: number;
  cityCode: string;
  cityName: string;
  airportCodes: string;
  enabled: boolean;
  sortOrder: number;
}

export interface AdminRun {
  id: number;
  slot: "morning" | "evening";
  slotDate: string;
  attempt: number;
  status: "running" | "success" | "failed" | "skipped";
  source: "google" | "kiwi" | null;
  startedAt: string;
  finishedAt: string | null;
}

export interface AdminNotification {
  id: number;
  email: string;
  itineraryKey: string;
  originName: string | null;
  cityName: string | null;
  returnOriginName: string | null;
  departDate: string | null;
  returnDate: string | null;
  stops: "nonstop" | "one_stop" | null;
  priceTwd: number;
  sentAt: string;
}

export interface TrendRoute {
  direction: "outbound" | "return";
  originId: string;
  originName: string;
  destinationId: number;
  cityName: string;
  stops: "nonstop" | "one_stop";
}

export interface TrendPoint {
  scanDate: string;
  minPriceTwd: number | null;
}

export interface AdminResult<T> {
  status: number;
  body: T & { error?: string; message?: string };
}

export async function adminCall<T = object>(method: string, path: string, body?: unknown): Promise<AdminResult<T>> {
  const res = await fetch(`/api/admin/${path}`, {
    method,
    headers: body === undefined ? {} : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const json = await res.json().catch(() => ({ error: "bad_response", message: `伺服器回應錯誤（${res.status}）` }));
  return { status: res.status, body: json };
}
