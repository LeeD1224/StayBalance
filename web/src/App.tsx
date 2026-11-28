import { useQuery } from "@tanstack/react-query";
import { NavLink, Outlet, Route, Routes } from "react-router-dom";
import { api } from "./api";
import { Badge } from "./components";
import DashboardPage from "./pages/DashboardPage";
import EvaluationPage from "./pages/EvaluationPage";
import OperationsPage from "./pages/OperationsPage";
import RecommendPage from "./pages/RecommendPage";
import SettingsPage from "./pages/SettingsPage";

const links = [
  { to: "/", label: "状态", end: true },
  { to: "/recommend", label: "推荐" },
  { to: "/evaluation", label: "评估" },
  { to: "/operations", label: "运营" },
  { to: "/settings", label: "设置" },
];

function Layout() {
  const status = useQuery({ queryKey: ["status"], queryFn: api.status });
  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">宿</span>
          <div>
            <strong>StayBalance</strong>
            <small>纯预订记录 · 酒店排序控制台</small>
          </div>
        </div>
        <div className="top-status">
          {status.data ? (
            <>
              <Badge ok={status.data.provider.available}>
                provider {status.data.provider.kind}
              </Badge>
              <span className="counter">
                酒店 <strong>{status.data.counts.hotels}</strong>
              </span>
              <span className="counter">
                预订 <strong>{status.data.counts.bookings}</strong>
              </span>
            </>
          ) : (
            <Badge ok={false}>服务未连接</Badge>
          )}
        </div>
      </header>
      <nav className="tabs" aria-label="主导航">
        {links.map((link) => (
          <NavLink
            key={link.to}
            to={link.to}
            end={link.end}
            className={({ isActive }) => (isActive ? "tab tab-active" : "tab")}
          >
            {link.label}
          </NavLink>
        ))}
      </nav>
      <main className="content">
        <Outlet />
      </main>
      <footer className="footer">
        本地工具 · 参数与设置写入服务端 · 不读取浏览行为日志
      </footer>
    </div>
  );
}

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<DashboardPage />} />
        <Route path="recommend" element={<RecommendPage />} />
        <Route path="evaluation" element={<EvaluationPage />} />
        <Route path="operations" element={<OperationsPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="*" element={<DashboardPage />} />
      </Route>
    </Routes>
  );
}
