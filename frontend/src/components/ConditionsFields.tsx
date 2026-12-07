// 訂閱條件欄位（目的地、出發地、日期、天數、轉機、門檻、價格上限）：訂閱頁與管理頁共用
import type { FieldError, Stops, SubscriptionConditions, ValidationContext } from "../../../shared/subscription_validation";
import type { PublicOptions } from "../api/public_api";
import DateRangesPicker from "./DateRangesPicker";
import DestinationPicker from "./DestinationPicker";

/** 表單狀態：數字欄位保留輸入框的字串，送出時才轉換 */
export interface ConditionsForm {
  countries: string[];
  cityIds: number[];
  origins: string[];
  anyTime: boolean;
  dateRanges: { start: string; end: string }[];
  minDays: string;
  maxDays: string;
  stops: Stops;
  thresholdPct: string;
  maxPrice: string;
}

export const newConditionsForm = (thresholdDefault: number): ConditionsForm => ({
  countries: [],
  cityIds: [],
  origins: [],
  anyTime: false,
  dateRanges: [{ start: "", end: "" }],
  minDays: "3",
  maxDays: "5",
  stops: "nonstop",
  thresholdPct: String(thresholdDefault),
  maxPrice: "",
});

export const formFromConditions = (c: SubscriptionConditions): ConditionsForm => ({
  ...c,
  dateRanges: c.dateRanges.length ? c.dateRanges : [{ start: "", end: "" }],
  minDays: String(c.minDays),
  maxDays: String(c.maxDays),
  thresholdPct: String(c.thresholdPct),
  maxPrice: c.maxPriceTwd === null ? "" : String(c.maxPriceTwd),
});

const int = (s: string) => (s.trim() === "" ? NaN : Number(s));

/** 轉成送給共用驗證函式與 API 的條件 */
export const conditionsInput = ({ maxPrice, minDays, maxDays, thresholdPct, ...rest }: ConditionsForm) => ({
  ...rest,
  minDays: int(minDays),
  maxDays: int(maxDays),
  thresholdPct: int(thresholdPct),
  maxPriceTwd: maxPrice.trim() === "" ? null : int(maxPrice),
});

export const validationContext = (options: PublicOptions, today: string): ValidationContext => ({
  today,
  thresholdMin: options.threshold.min,
  thresholdMax: options.threshold.max,
  destinations: options.destinations,
  originIds: options.origins.map((o) => o.id),
});

interface Props {
  options: PublicOptions;
  today: string;
  form: ConditionsForm;
  onChange: (patch: Partial<ConditionsForm>) => void;
  errors: FieldError[];
}

export default function ConditionsFields({ options, today, form, onChange, errors }: Props) {
  const errorOf = (field: string) => errors.find((e) => e.field === field)?.message;
  const err = (field: string) => (errorOf(field) ? <p className="error" role="alert">{errorOf(field)}</p> : null);
  const { origins } = form;

  return (
    <>
      <fieldset>
        <legend>想去哪裡</legend>
        <DestinationPicker
          destinations={options.destinations}
          countries={form.countries}
          cityIds={form.cityIds}
          onChange={(countries, cityIds) => onChange({ countries, cityIds })}
        />
        {err("destinations")}
      </fieldset>

      <fieldset>
        <legend>從哪裡出發</legend>
        {options.origins.map((o) => (
          <label className="check" key={o.id}>
            <input
              type="checkbox"
              checked={origins.includes(o.id)}
              onChange={(e) => onChange({ origins: e.target.checked ? [...origins, o.id] : origins.filter((x) => x !== o.id) })}
            />
            {o.name}
          </label>
        ))}
        <p className="hint">勾兩個以上時，也會找「A 出 B 回」的行程。</p>
        {err("origins")}
      </fieldset>

      <fieldset>
        <legend>有空的日期</legend>
        <DateRangesPicker today={today} anyTime={form.anyTime} ranges={form.dateRanges} onChange={(anyTime, dateRanges) => onChange({ anyTime, dateRanges })} />
        {err("dateRanges")}
      </fieldset>

      <fieldset>
        <legend>想玩幾天</legend>
        <div className="range">
          <input type="number" inputMode="numeric" min={1} max={30} aria-label="最少天數" value={form.minDays} onChange={(e) => onChange({ minDays: e.target.value })} />
          <span>到</span>
          <input type="number" inputMode="numeric" min={1} max={30} aria-label="最多天數" value={form.maxDays} onChange={(e) => onChange({ maxDays: e.target.value })} />
          <span>天</span>
        </div>
        {err("days")}
      </fieldset>

      <fieldset>
        <legend>轉機</legend>
        <label className="check">
          <input type="radio" name="stops" checked={form.stops === "nonstop"} onChange={() => onChange({ stops: "nonstop" })} />
          只要直飛
        </label>
        <label className="check">
          <input type="radio" name="stops" checked={form.stops === "one_stop"} onChange={() => onChange({ stops: "one_stop" })} />
          最多轉機 1 次（含直飛）
        </label>
        {err("stops")}
      </fieldset>

      <fieldset>
        <legend>多便宜才通知</legend>
        <div className="range">
          <span>比一般價格便宜</span>
          <input
            type="number"
            inputMode="numeric"
            min={options.threshold.min}
            max={options.threshold.max}
            aria-label="便宜門檻（%）"
            value={form.thresholdPct}
            onChange={(e) => onChange({ thresholdPct: e.target.value })}
          />
          <span>
            % 以上（可設 {options.threshold.min}–{options.threshold.max}）
          </span>
        </div>
        {err("thresholdPct")}
        <label className="field">
          價格上限（新台幣，選填，留空＝不限）
          <input type="number" inputMode="numeric" min={1} value={form.maxPrice} onChange={(e) => onChange({ maxPrice: e.target.value })} />
        </label>
        {err("maxPriceTwd")}
      </fieldset>
    </>
  );
}
