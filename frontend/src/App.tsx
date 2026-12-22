import { useEffect, useState } from 'react'
import { BrowserRouter, Navigate, NavLink, Route, Routes } from 'react-router-dom'
import { api, ApiError, getToken, Me, setToken } from './api'
import Icon, { IconName, Logo } from './components/Icon'
import CatalogPage from './pages/Catalog'
import ConnectionsPage from './pages/Connections'
import JobDetailPage from './pages/jobs/JobDetailPage'
import JobEditorPage from './pages/jobs/JobEditorPage'
import JobsPage from './pages/jobs/JobsPage'
import RunDetailPage from './pages/jobs/RunDetailPage'
import RunsPage from './pages/jobs/RunsPage'
import { AdminPage, ComputePage, HistoryPage, LoginPage } from './pages/Misc'
import SqlEditorPage from './pages/SqlEditor'
import WorkspacePage from './pages/Workspace'
import { ThemePref, useTheme } from './theme'

interface NavItem { to: string; icon: IconName; label: string }
interface NavSection { title?: string; adminOnly?: boolean; items: NavItem[] }

// Grouped like Databricks: one category per kind of work, instead of one long flat list.
const SECTIONS: NavSection[] = [
  { items: [{ to: '/workspace', icon: 'workspace', label: 'Workspace' }] },
  { title: 'Data', items: [
    { to: '/catalog', icon: 'catalog', label: 'Catalog' },
    { to: '/connections', icon: 'connection', label: 'Connections' }] },
  { title: 'SQL', items: [
    { to: '/sql', icon: 'sql', label: 'SQL Editor' },
    { to: '/history', icon: 'history', label: 'Query history' }] },
  { title: 'Data Engineering', items: [
    { to: '/jobs', icon: 'jobs', label: 'Jobs & Pipelines' },
    { to: '/runs', icon: 'runs', label: 'Job runs' }] },
  { title: 'Compute', items: [{ to: '/compute', icon: 'compute', label: 'Compute' }] },
  { title: 'Settings', adminOnly: true, items: [{ to: '/admin', icon: 'admin', label: 'Admin' }] },
]

const THEMES: { pref: ThemePref; icon: IconName; label: string }[] = [
  { pref: 'light', icon: 'sun', label: 'Light' }, { pref: 'dark', icon: 'moon', label: 'Dark' }, { pref: 'system', icon: 'system', label: 'Match system' },
]

export default function App() {
  const [me, setMe] = useState<Me | null>(null)
  const [state, setState] = useState<'loading' | 'login' | 'ready' | 'down'>('loading')
  const { pref, setPref } = useTheme()

  useEffect(() => {
    api.get<Me>('/api/2.0/me').then((m) => { setMe(m); setState('ready') })
      .catch((e) => setState(e instanceof ApiError && e.status === 401 ? 'login' : 'down'))
    const h = () => { setToken(null); setMe(null); setState('login') }
    window.addEventListener('lb-unauth', h)
    return () => window.removeEventListener('lb-unauth', h)
  }, [])

  if (state === 'loading') return <div className="empty">Loading…</div>
  if (state === 'down') return <div className="empty">Cannot reach the LiteBricks server. Is it running?</div>
  if (state === 'login' || !me) return <LoginPage onLoggedIn={(m) => { setMe(m); setState('ready') }} />

  return (
    <BrowserRouter>
      <div className="app">
        <nav className="sidebar" aria-label="Main">
          <div className="brand"><Logo /> LiteBricks</div>
          {SECTIONS.filter((s) => !s.adminOnly || me.is_admin).map((s, i) => (
            <div className="nav-section" key={s.title ?? i} role="group" aria-label={s.title ?? 'General'}>
              {s.title && <div className="nav-title">{s.title}</div>}
              {s.items.map((n) => (
                <NavLink key={n.to} to={n.to} className={({ isActive }) => (isActive ? 'nav active' : 'nav')}>
                  <Icon name={n.icon} />{n.label}
                </NavLink>
              ))}
            </div>
          ))}
          <div className="sidebar-foot">
            <div className="user"><span title={me.email ?? me.name}>{me.display_name || me.name}{me.is_admin && <small> · admin</small>}</span></div>
            <div className="theme-switch" role="group" aria-label="Theme">
              {THEMES.map((t) => (
                <button key={t.pref} aria-pressed={pref === t.pref} title={t.label} aria-label={t.label} onClick={() => setPref(t.pref)}><Icon name={t.icon} size={16} /></button>
              ))}
            </div>
            {getToken() && <button className="signout" onClick={() => { setToken(null); setMe(null); setState('login') }}><Icon name="logout" size={16} /> Sign out</button>}
          </div>
        </nav>
        <main className="content">
          <Routes>
            <Route path="/" element={<Navigate to="/catalog" replace />} />
            <Route path="/workspace" element={<WorkspacePage me={me} />} />
            <Route path="/catalog" element={<CatalogPage me={me} />} />
            <Route path="/connections" element={<ConnectionsPage isAdmin={me.is_admin} />} />
            <Route path="/sql" element={<SqlEditorPage me={me} />} />
            <Route path="/jobs" element={<JobsPage />} />
            <Route path="/runs" element={<RunsPage />} />
            <Route path="/jobs/runs/:rid" element={<RunDetailPage />} />
            <Route path="/jobs/new" element={<JobEditorPage key="new" me={me} />} />
            <Route path="/jobs/:id/edit" element={<JobEditorPage key="edit" me={me} />} />
            <Route path="/jobs/:id" element={<JobDetailPage />} />
            <Route path="/history" element={<HistoryPage />} />
            <Route path="/compute" element={<ComputePage />} />
            {me.is_admin && <Route path="/admin" element={<AdminPage />} />}
            <Route path="*" element={<div className="empty">Page not found</div>} />
          </Routes>
        </main>
      </div>
    </BrowserRouter>
  )
}
