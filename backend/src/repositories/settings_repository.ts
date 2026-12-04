// settings、destinations、origins 的讀取（D1）

export interface SettingsRow {
  default_threshold_pct: number;
  threshold_min_pct: number;
  threshold_max_pct: number;
  subscriber_limit: number;
  invite_code_hash: string | null;
}

export interface DestinationOption {
  id: number;
  countryCode: string;
  countryName: string;
  cityName: string;
}

export interface OriginOption {
  id: string;
  name: string;
}

export async function getSettings(db: D1Database): Promise<SettingsRow> {
  const row = await db
    .prepare("SELECT default_threshold_pct, threshold_min_pct, threshold_max_pct, subscriber_limit, invite_code_hash FROM settings WHERE id = 1")
    .first<SettingsRow>();
  if (!row) throw new Error("settings 沒有資料（migrations 未套用？）");
  return row;
}

export async function listEnabledDestinations(db: D1Database): Promise<DestinationOption[]> {
  const { results } = await db
    .prepare(
      `SELECT id, country_code AS countryCode, country_name_zh AS countryName, city_name_zh AS cityName
       FROM destinations WHERE enabled = 1 ORDER BY country_sort, sort_order, id`,
    )
    .all<DestinationOption>();
  return results;
}

export async function listOrigins(db: D1Database): Promise<OriginOption[]> {
  const { results } = await db.prepare("SELECT id, name_zh AS name FROM origins ORDER BY sort_order").all<OriginOption>();
  return results;
}
