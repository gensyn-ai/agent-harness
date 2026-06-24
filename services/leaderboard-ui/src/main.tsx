import React from "react";
import ReactDOM from "react-dom/client";
import { Leaderboard } from "./Leaderboard";
import "./styles.css";

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <Leaderboard />
  </React.StrictMode>,
);
