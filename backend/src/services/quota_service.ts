// 名額：只計算 active；pending、disabled、unsubscribed 不佔名額
import { getSettings } from "../repositories/settings_repository";
import { countActiveSubscribers } from "../repositories/subscriber_repository";

export async function isQuotaFull(db: D1Database): Promise<boolean> {
  const [settings, active] = await Promise.all([getSettings(db), countActiveSubscribers(db)]);
  return active >= settings.subscriber_limit;
}
