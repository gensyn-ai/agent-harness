import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import { LaunchGate } from "./LaunchGate";
import "./index.css";

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <LaunchGate>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </LaunchGate>
  </React.StrictMode>,
);
