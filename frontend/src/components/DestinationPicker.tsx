// 國家可複選；勾國家＝該國全部城市，或展開只勾特定城市
import type { PublicOptions } from "../api/public_api";

interface Props {
  destinations: PublicOptions["destinations"];
  countries: string[];
  cityIds: number[];
  onChange: (countries: string[], cityIds: number[]) => void;
}

export default function DestinationPicker({ destinations, countries, cityIds, onChange }: Props) {
  const groups = new Map<string, { name: string; cities: PublicOptions["destinations"] }>();
  for (const d of destinations) {
    const g = groups.get(d.countryCode) ?? { name: d.countryName, cities: [] };
    g.cities.push(d);
    groups.set(d.countryCode, g);
  }

  const toggleCountry = (code: string, cities: PublicOptions["destinations"], on: boolean) => {
    const ids = new Set(cities.map((c) => c.id));
    onChange(on ? [...countries, code] : countries.filter((c) => c !== code), cityIds.filter((id) => !ids.has(id)));
  };
  const toggleCity = (id: number, on: boolean) => onChange(countries, on ? [...cityIds, id] : cityIds.filter((c) => c !== id));

  return (
    <div className="destinations">
      {[...groups].map(([code, g]) => {
        const whole = countries.includes(code);
        const picked = g.cities.filter((c) => cityIds.includes(c.id)).map((c) => c.cityName);
        return (
          <div className="country" key={code}>
            <label className="check">
              <input type="checkbox" checked={whole} onChange={(e) => toggleCountry(code, g.cities, e.target.checked)} />
              {g.name}
              <span className="hint">{whole ? "（全部城市）" : picked.length ? `（${picked.join("、")}）` : ""}</span>
            </label>
            {/* 只剩一座城市時，已個別選取的城市仍要可見可取消（與「整國」不同：日後新增的城市不含在內） */}
            {(g.cities.length > 1 || picked.length > 0) && (
              <details>
                <summary>只選特定城市</summary>
                {g.cities.map((c) => (
                  <label className="check" key={c.id}>
                    <input type="checkbox" disabled={whole} checked={whole || cityIds.includes(c.id)} onChange={(e) => toggleCity(c.id, e.target.checked)} />
                    {c.cityName}
                  </label>
                ))}
              </details>
            )}
          </div>
        );
      })}
    </div>
  );
}
