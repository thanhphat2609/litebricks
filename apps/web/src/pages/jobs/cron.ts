export const CRON_PRESETS: [string, string][] = [
  ["Every 15 minutes", "*/15 * * * *"],
  ["Hourly", "0 * * * *"],
  ["Daily at 02:00", "0 2 * * *"],
  ["Weekdays at 08:00", "0 8 * * 1-5"],
  ["Weekly (Mon 06:00)", "0 6 * * 1"],
];
const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

/** "0 2 * * *" -> "Daily at 02:00". An unusual schedule stays a cron expression. */
export function cronText(cron: string): string {
  const parts = cron.trim().split(/\s+/);
  const [min, hour, day, month, weekday] = parts;
  if (parts.length === 5 && month === "*" && /^\d+$/.test(min) && /^\d+$/.test(hour)) {
    const at = `${hour.padStart(2, "0")}:${min.padStart(2, "0")}`;
    if (day === "*" && weekday === "*") return `Daily at ${at}`;
    if (day === "*" && weekday === "1-5") return `Weekdays at ${at}`;
    if (day === "*" && /^[0-7]$/.test(weekday)) return `Every ${DAYS[Number(weekday)]} at ${at}`;
    if (/^\d+$/.test(day) && weekday === "*") return `Monthly on day ${day} at ${at}`;
  }
  return CRON_PRESETS.find(([, c]) => c === cron)?.[0] ?? `Cron ${cron}`;
}
