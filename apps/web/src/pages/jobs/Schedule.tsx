import { CRON_PRESETS } from "./cron";

const TIMEZONES = [
  "UTC",
  "Asia/Ho_Chi_Minh",
  "Asia/Singapore",
  "Asia/Tokyo",
  "Europe/London",
  "Europe/Berlin",
  "America/New_York",
  "America/Chicago",
  "America/Los_Angeles",
  "Australia/Sydney",
];
export const browserTz = () => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
};

export interface ScheduleValue {
  cron: string;
  timezone: string;
  paused: boolean;
}

/** Pick a common schedule from the list, or write a cron expression. */
export default function Schedule({
  value,
  onChange,
  fallback,
}: {
  value: ScheduleValue | null;
  onChange: (v: ScheduleValue | null) => void;
  fallback: ScheduleValue;
}) {
  const known = CRON_PRESETS.some(([, c]) => c === value?.cron);
  const set = (p: Partial<ScheduleValue>) => onChange({ ...(value ?? fallback), ...p });
  return (
    <div className="row wrap schedule">
      <label className="field">
        Run
        <select
          aria-label="Schedule"
          value={!value ? "" : known ? value.cron : "other"}
          onChange={(e) =>
            e.target.value ? set({ cron: e.target.value === "other" ? "30 1 * * *" : e.target.value }) : onChange(null)
          }
        >
          <option value="">Only by hand</option>
          {CRON_PRESETS.map(([label, c]) => (
            <option key={c} value={c}>
              {label}
            </option>
          ))}
          <option value="other">Other times (cron)</option>
        </select>
      </label>
      {value && (
        <>
          {!known && (
            <label className="field">
              Cron (min hour day month weekday)
              <input value={value.cron} onChange={(e) => set({ cron: e.target.value })} />
            </label>
          )}
          <label className="field">
            Time zone
            <input list="tzlist" value={value.timezone} onChange={(e) => set({ timezone: e.target.value })} />
            <datalist id="tzlist">
              {TIMEZONES.map((z) => (
                <option key={z} value={z} />
              ))}
            </datalist>
          </label>
          <label className="check">
            <input type="checkbox" checked={value.paused} onChange={(e) => set({ paused: e.target.checked })} /> Paused
          </label>
        </>
      )}
    </div>
  );
}
