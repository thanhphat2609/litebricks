// One consistent icon set: 24x24 grid, 1.8px rounded stroke, inherits text colour.
const P: Record<string, string> = {
  home: "M3 11l9-8 9 8 M5 9.5V20a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9.5 M10 21v-6h4v6",
  menu: "M4 6h16 M4 12h16 M4 18h16",
  more: "M5 12h.01 M12 12h.01 M19 12h.01",
  workspace: "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z",
  catalog: [
    "M4 5c0 1.7 3.6 3 8 3s8-1.3 8-3-3.6-3-8-3-8 1.3-8 3z M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5",
    "M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
  ].join(" "),
  schema: "M12 3l9 5-9 5-9-5z M3 13l9 5 9-5",
  table: "M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z M3 10h18 M3 15h18 M9 4v16",
  view: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z",
  volume: "M3 8h18v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z M2 3h20v5H2z M10 12.5h4",
  connection: "M9 2v6 M15 2v6 M6 8h12v4a6 6 0 0 1-12 0z M12 18v4",
  sql: "M8 8l-4 4 4 4 M16 8l4 4-4 4 M13.5 5l-3 14",
  history: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z M12 7v5l3 2",
  jobs: [
    "M4 3h6a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z",
    "M14 14h6a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1h-6a1 1 0 0 1-1-1v-5a1 1 0 0 1 1-1z",
    "M10.5 6.5H14a3 3 0 0 1 3 3V14",
  ].join(" "),
  runs: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z M10 8.5l6 3.5-6 3.5z",
  compute: [
    "M7 5h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z M9.5 9.5h5v5h-5z M9 2v3",
    "M15 2v3 M9 19v3 M15 19v3 M2 9h3 M2 15h3 M19 9h3 M19 15h3",
  ].join(" "),
  admin: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z M9 12l2 2 4-4",
  file: "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z M14 3v5h5",
  python: "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z M14 3v5h5 M10 12.5l-2 2 2 2 M14 12.5l2 2-2 2",
  notebook: [
    "M6 3h12a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z M9 3v18 M3 7h3 M3 12h3",
    "M3 17h3 M12 8h4 M12 12h4",
  ].join(" "),
  filePlus: "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z M14 3v5h5 M12 11.5v6 M9 14.5h6",
  folderPlus: "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M12 10.5v5 M9.5 13h5",
  plus: "M12 5v14 M5 12h14",
  refresh: "M20.5 12a8.5 8.5 0 1 1-2.5-6 M20.5 3.5v5h-5",
  play: "M7 4.5l12 7.5-12 7.5z",
  trash: "M4 7h16 M10 11v6 M14 11v6 M6 7l1 13h10l1-13 M9 7V4h6v3",
  edit: "M4 20h4l11-11-4-4L4 16z M13.5 6.5l4 4",
  chevronRight: "M9 6l6 6-6 6",
  chevronDown: "M6 9l6 6 6-6",
  arrowUp: "M12 19V5 M6 11l6-6 6 6",
  arrowLeft: "M19 12H5 M11 18l-6-6 6-6",
  download: "M12 3v12 M7 11l5 5 5-5 M4 21h16",
  upload: "M12 17V5 M7 9l5-5 5 5 M4 21h16",
  check: "M5 12.5l4.5 4.5L19 7",
  x: "M6 6l12 12 M18 6L6 18",
  alert: "M12 3l10 18H2z M12 10v5 M12 18v.5",
  logout: "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4 M16 17l5-5-5-5 M21 12H9",
  sun: [
    "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z M12 2v2 M12 20v2 M4.9 4.9l1.4 1.4 M17.7 17.7l1.4 1.4 M2 12h2",
    "M20 12h2 M4.9 19.1l1.4-1.4 M17.7 6.3l1.4-1.4",
  ].join(" "),
  moon: "M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z",
  system: "M4 4h16a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1z M8 21h8 M12 17v4",
  lineage: "M5 5h4v4H5z M15 15h4v4h-4z M5 15h4v4H5z M9 7h3a3 3 0 0 1 3 3v5 M9 17h6",
  grip: "M9 6h.01 M15 6h.01 M9 12h.01 M15 12h.01 M9 18h.01 M15 18h.01",
  key: "M14 10a4 4 0 1 0-7.5 2L3 15.5V19h3.5l.5-1.5h2l.5-2 1-1 .5.5",
};

export type IconName = keyof typeof P;

export default function Icon({
  name,
  size = 18,
  className = "",
}: {
  name: IconName;
  size?: number;
  className?: string;
}) {
  return (
    <svg
      className={`icon ${className}`}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d={P[name]} />
    </svg>
  );
}

export function Logo({ size = 22 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
      <rect width="32" height="32" rx="7" fill="#ff3621" />
      <path d="M8 19.5l8-11.5 8 11.5-8 4.5z" fill="#fff" />
    </svg>
  );
}
