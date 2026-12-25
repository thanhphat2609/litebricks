import { useSearchParams } from "react-router-dom";
import { Tabs } from "../components/ui";
import AlertsTab from "./admin/AlertsTab";
import CleanUpTab from "./admin/CleanUpTab";
import LineageTab from "./admin/LineageTab";
import RoutingTab from "./admin/RoutingTab";
import UsersTab from "./admin/UsersTab";

const TABS = ["Users & audit", "Lineage", "Routing", "Alerts", "Clean-up"];

export default function AdminPage() {
  const [params, setParams] = useSearchParams(); // Home links to a tab
  const tab = TABS.find((t) => t === params.get("tab")) ?? TABS[0];
  return (
    <div className="page">
      <header className="page-head">
        <h1>Admin</h1>
      </header>
      <Tabs tabs={TABS} active={tab} onChange={(t) => setParams({ tab: t }, { replace: true })} />
      {tab === TABS[0] && <UsersTab />}
      {tab === "Lineage" && <LineageTab />}
      {tab === "Routing" && <RoutingTab />}
      {tab === "Alerts" && <AlertsTab />}
      {tab === "Clean-up" && <CleanUpTab />}
    </div>
  );
}
