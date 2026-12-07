import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import ConfirmPage from "./pages/ConfirmPage";
import ManagePage from "./pages/ManagePage";
import SubscribePage from "./pages/SubscribePage";
import "./styles/global.css";

function Placeholder({ title }: { title: string }) {
  return (
    <main className="page">
      <h1>{title}</h1>
      <p>此頁面建置中。</p>
    </main>
  );
}

// 以路徑切換頁面；/manage（Ticket 04）與 /admin（Ticket 08、09）先預留
function App() {
  const path = location.pathname;
  if (path === "/") return <SubscribePage />;
  if (path === "/confirm") return <ConfirmPage />;
  if (path === "/manage") return <ManagePage />;
  if (path === "/admin" || path.startsWith("/admin/")) return <Placeholder title="後台" />;
  return <Placeholder title="找不到頁面" />;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
