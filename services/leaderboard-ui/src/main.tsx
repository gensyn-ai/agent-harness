import React from "react";
import ReactDOM from "react-dom/client";
import { SetupGate } from "./SetupGate";
import "./styles.css";

try {
  const saved = localStorage.getItem("leaderboardTheme");
  document.documentElement.setAttribute("data-theme", saved === "light" ? "light" : "dark");
} catch {
  document.documentElement.setAttribute("data-theme", "dark");
}

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <SetupGate />
  </React.StrictMode>,
);
