export interface DashboardTab {
  id: string;
  name: string;
}

const DEFAULT_DASHBOARD: DashboardTab = { id: "main", name: "Main Dashboard" };
const DASHBOARD_KEY = "ryze.infinity.dashboard.tabs.v2";
const ACTIVE_KEY = "ryze.infinity.dashboard.active.v2";

function readTabs(): DashboardTab[] {
  try {
    const raw = localStorage.getItem(DASHBOARD_KEY);
    const parsed = raw ? JSON.parse(raw) : null;
    if (Array.isArray(parsed) && parsed.length) return parsed.filter(x => x?.id && x?.name);
  } catch { /* use default */ }
  return [DEFAULT_DASHBOARD];
}

export function getDashboardTabs(): DashboardTab[] {
  return readTabs();
}

export function saveDashboardTabs(tabs: DashboardTab[]) {
  localStorage.setItem(DASHBOARD_KEY, JSON.stringify(tabs));
}

export function getActiveDashboard(): DashboardTab {
  const tabs = readTabs();
  const activeId = localStorage.getItem(ACTIVE_KEY) || tabs[0].id;
  return tabs.find(t => t.id === activeId) || tabs[0];
}

export function setActiveDashboard(id: string) {
  localStorage.setItem(ACTIVE_KEY, id);
}

export function newDashboard(): DashboardTab {
  const tabs = readTabs();
  let n = tabs.length + 1;
  let name = `Dashboard ${n}`;
  while (tabs.some(t => t.name.toLowerCase() === name.toLowerCase())) {
    n += 1;
    name = `Dashboard ${n}`;
  }
  return { id: `dashboard-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`, name };
}

export function dashboardPayload<T extends Record<string, any>>(payload: T) {
  const active = getActiveDashboard();
  return { ...payload, dashboardId: active.id, dashboardName: active.name };
}
