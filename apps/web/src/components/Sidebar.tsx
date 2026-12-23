import { useEffect, useState } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { getToken, Me } from "../api";
import { ThemePref } from "../theme";
import { useAttention } from "../attention";
import Icon, { IconName, Logo } from "./Icon";

interface NavItem {
  to: string;
  icon: IconName;
  label: string;
  also?: string;
}
interface NavSection {
  title?: string;
  adminOnly?: boolean;
  items: NavItem[];
}

const SECTIONS: NavSection[] = [
  {
    items: [
      { to: "/", icon: "home", label: "Home" },
      { to: "/workspace", icon: "workspace", label: "Workspace" },
      { to: "/jobs", icon: "jobs", label: "Jobs", also: "/runs" },
    ],
  },
  {
    title: "Data",
    items: [
      { to: "/catalog", icon: "catalog", label: "Catalog" },
      { to: "/connections", icon: "connection", label: "Connections" },
    ],
  },
  {
    title: "SQL",
    items: [
      { to: "/sql", icon: "sql", label: "SQL Editor" },
      { to: "/history", icon: "history", label: "Query history" },
    ],
  },
  { title: "System", items: [{ to: "/compute", icon: "compute", label: "Compute" }] },
  { title: "Settings", adminOnly: true, items: [{ to: "/admin", icon: "admin", label: "Admin" }] },
];

const THEMES: { pref: ThemePref; icon: IconName; label: string }[] = [
  { pref: "light", icon: "sun", label: "Light" },
  { pref: "dark", icon: "moon", label: "Dark" },
  { pref: "system", icon: "system", label: "Match system" },
];

interface Props {
  me: Me;
  pref: ThemePref;
  setPref: (p: ThemePref) => void;
  onSignOut: () => void;
}

/** The main menu. On a small screen it is closed behind a button at the top. */
export default function Sidebar({ me, pref, setPref, onSignOut }: Props) {
  const { pathname } = useLocation();
  const [open, setOpen] = useState(false);
  const failed = useAttention()?.failed_runs.length ?? 0;
  useEffect(() => setOpen(false), [pathname]);
  useEffect(() => {
    if (!open) return;
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [open]);
  return (
    <>
      <div className="topbar">
        <button className="icon-btn" aria-label="Menu" aria-expanded={open} onClick={() => setOpen(!open)}>
          <Icon name={open ? "x" : "menu"} size={22} />
        </button>
        <Logo /> LiteBricks
      </div>
      {open && <div className="nav-backdrop" onClick={() => setOpen(false)} />}
      <nav className={`sidebar ${open ? "open" : ""}`} aria-label="Main">
        <div className="brand">
          <Logo /> LiteBricks
        </div>
        {SECTIONS.filter((s) => !s.adminOnly || me.is_admin).map((s, i) => (
          <div className="nav-section" key={s.title ?? i} role="group" aria-label={s.title ?? "General"}>
            {s.title && <div className="nav-title">{s.title}</div>}
            {s.items.map((n) => (
              <NavLink
                key={n.to}
                to={n.to}
                end={n.to === "/"}
                onClick={() => setOpen(false)}
                className={({ isActive }) => (isActive || pathname === n.also ? "nav active" : "nav")}
              >
                <Icon name={n.icon} />
                {n.label}
                {n.to === "/jobs" && failed > 0 && (
                  <span className="nav-count" title={`${failed} failed run${failed === 1 ? "" : "s"} to look at`}>
                    {failed}
                  </span>
                )}
              </NavLink>
            ))}
          </div>
        ))}
        <div className="sidebar-foot">
          <div className="user">
            <span title={me.email ?? me.name}>
              {me.display_name || me.name}
              {me.is_admin && <small> · admin</small>}
            </span>
          </div>
          <div className="theme-switch" role="group" aria-label="Theme">
            {THEMES.map((t) => (
              <button
                key={t.pref}
                aria-pressed={pref === t.pref}
                title={t.label}
                aria-label={t.label}
                onClick={() => setPref(t.pref)}
              >
                <Icon name={t.icon} size={16} />
              </button>
            ))}
          </div>
          {getToken() && (
            <button className="signout" onClick={onSignOut}>
              <Icon name="logout" size={16} /> Sign out
            </button>
          )}
        </div>
      </nav>
    </>
  );
}
