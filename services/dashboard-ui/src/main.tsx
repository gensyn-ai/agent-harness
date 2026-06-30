import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import { LaunchGate } from "./LaunchGate";
import "./index.css";

// Apply the saved theme (default dark) before first paint, so the launch gate — which
// renders ABOVE the Layout that normally owns the toggle — is themed too, with no flash.
try {
  const saved = localStorage.getItem("dashboardTheme");
  document.documentElement.setAttribute("data-theme", saved === "light" ? "light" : "dark");
} catch {
  document.documentElement.setAttribute("data-theme", "dark");
}

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <LaunchGate>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </LaunchGate>
  </React.StrictMode>,
);
