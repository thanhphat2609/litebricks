import { Suspense, useEffect, useState } from "react";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { api, ApiError, Me, setToken } from "./api";
import Sidebar from "./components/Sidebar";
import { lazyPage } from "./lazyPage";
import AdminPage from "./pages/Admin";
import CatalogPage from "./pages/Catalog";
import ComputePage from "./pages/Compute";
import ConnectionsPage from "./pages/Connections";
import HistoryPage from "./pages/History";
import HomePage from "./pages/Home";
import JobDetailPage from "./pages/jobs/JobDetailPage";
import JobEditorPage from "./pages/jobs/JobEditorPage";
import JobsPage from "./pages/jobs/JobsPage";
import RunDetailPage from "./pages/jobs/RunDetailPage";
import RunsPage from "./pages/jobs/RunsPage";
import LoginPage from "./pages/Login";
import { useTheme } from "./theme";

// these two contain the code editor, which is most of the app's size
const loadSql = () => import("./pages/SqlEditor");
const loadWorkspace = () => import("./pages/Workspace");
const SqlEditorPage = lazyPage(loadSql);
const WorkspacePage = lazyPage(loadWorkspace);

export default function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [state, setState] = useState<"loading" | "login" | "ready" | "down">("loading");
  const { pref, setPref } = useTheme();
  const signOut = () => {
    setToken(null);
    setMe(null);
    setState("login");
  };

  useEffect(() => {
    api
      .get<Me>("/api/2.0/me")
      .then((m) => {
        setMe(m);
        setState("ready");
      })
      .catch((e) => setState(e instanceof ApiError && e.status === 401 ? "login" : "down"));
    window.addEventListener("lb-unauth", signOut);
    return () => window.removeEventListener("lb-unauth", signOut);
  }, []);
  useEffect(() => {
    if (state !== "ready") return;
    const t = setTimeout(() => {
      loadWorkspace().catch(() => {});
    }, 1500); // the first page is shown: get the editor ready
    return () => clearTimeout(t);
  }, [state]);

  if (state === "loading") return <div className="empty">Loading…</div>;
  if (state === "down") return <div className="empty">Cannot reach the LiteBricks server. Is it running?</div>;
  if (state === "login" || !me)
    return (
      <LoginPage
        onLoggedIn={(m) => {
          setMe(m);
          setState("ready");
        }}
      />
    );

  return (
    <BrowserRouter>
      <div className="app">
        <Sidebar me={me} pref={pref} setPref={setPref} onSignOut={signOut} />
        <main className="content">
          <Suspense fallback={<div className="empty">Loading…</div>}>
            <Routes>
              <Route path="/" element={<HomePage me={me} />} />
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
          </Suspense>
        </main>
      </div>
    </BrowserRouter>
  );
}
