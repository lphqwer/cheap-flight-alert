// 一段或多段日期區間（瀏覽器內建行事曆），或「隨時都行」
import { MAX_DATE_RANGES, maxBookableDate } from "../../../shared/subscription_validation";

interface Props {
  today: string;
  anyTime: boolean;
  ranges: { start: string; end: string }[];
  onChange: (anyTime: boolean, ranges: { start: string; end: string }[]) => void;
}

export default function DateRangesPicker({ today, anyTime, ranges, onChange }: Props) {
  const last = maxBookableDate(today);
  const set = (i: number, key: "start" | "end", value: string) => onChange(anyTime, ranges.map((r, j) => (j === i ? { ...r, [key]: value } : r)));

  return (
    <div>
      <label className="check">
        <input type="checkbox" checked={anyTime} onChange={(e) => onChange(e.target.checked, ranges)} />
        隨時都行（未來 12 個月）
      </label>
      {!anyTime && (
        <>
          {ranges.map((r, i) => (
            <div className="range" key={i}>
              <input type="date" aria-label={`第 ${i + 1} 段開始日期`} min={today} max={last} value={r.start} onChange={(e) => set(i, "start", e.target.value)} />
              <span>至</span>
              <input type="date" aria-label={`第 ${i + 1} 段結束日期`} min={r.start || today} max={last} value={r.end} onChange={(e) => set(i, "end", e.target.value)} />
              {ranges.length > 1 && (
                <button type="button" className="link" onClick={() => onChange(anyTime, ranges.filter((_, j) => j !== i))}>
                  移除
                </button>
              )}
            </div>
          ))}
          {ranges.length < MAX_DATE_RANGES && (
            <button type="button" className="link" onClick={() => onChange(anyTime, [...ranges, { start: "", end: "" }])}>
              ＋ 再加一段日期
            </button>
          )}
          <p className="hint">去程與回程都要落在同一段日期內。</p>
        </>
      )}
    </div>
  );
}
