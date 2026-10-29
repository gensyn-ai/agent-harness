import { Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { ConfigureLaunch } from "./pages/ConfigureLaunch";
import { Credentials } from "./pages/Credentials";
import { FleetOverview } from "./pages/FleetOverview";
import { History } from "./pages/History";
import { Library } from "./pages/Library";
import { LivePanel } from "./pages/LivePanel";
import { RunDetail } from "./pages/RunDetail";

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Layout />}>
        <Route index element={<FleetOverview />} />
        <Route path="runs/:runId" element={<RunDetail />} />
        <Route path="live" element={<LivePanel />} />
        <Route path="configure" element={<ConfigureLaunch />} />
        <Route path="library" element={<Library />} />
        <Route path="history" element={<History />} />
        <Route path="credentials" element={<Credentials />} />
      </Route>
    </Routes>
  );
}
