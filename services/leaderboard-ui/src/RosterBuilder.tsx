import { useState } from "react";
import { ApiError, api, getToken, setToken } from "./api";
import { ErrorBox } from "./components/common";
import { useAsync } from "./hooks";

/**
 * The roster builder 
 */

interface AgentForm {
  id: number;
  name: string;
  model: string;
  archetype: string;
  mode: string;          // paper | live
  edgeThreshold: number;
  maxTradeUsdc: number;
  maxPosUsdc: number;    // max position per market
  maxBuys: number;
  maxSells: number;
  open: boolean;         // advanced section expanded
}

// Fleet-level choices shared by every agent, so the competition is a fair single-chain race.
interface FleetForm {
  network: string;          // testnet | mainnet
  mainnetAck: boolean;
  startingCapital: number;
  durationDays: number;     // 1-60; the server turns it into each agent's time and cycle limits
  agentSpendCap: number;    // USD of model spend each agent may use over the competition
}

const MODELS = [
  "anthropic/claude-opus-4.8",
  "anthropic/claude-sonnet-4.6",
  "openai/gpt-5.5",
  "google/gemini-3.5-flash",
  "google/gemini-2.5-pro",
  "deepseek/deepseek-v4-flash",
  "x-ai/grok-4.3",
];

let _seq = 0;
function blankAgent(model = "", name = ""): AgentForm {
  _seq += 1;
  return {
    id: _seq,
    name: name || `agent-${_seq}`,
    model,
    archetype: "single_market_analyst",
    mode: "paper",
    edgeThreshold: 0.08,
    maxTradeUsdc: 100,
    maxPosUsdc: 500,
    maxBuys: 3,
    maxSells: -1,
    open: false,
  };
}

// network / mainnet_ack / starting capital come from the fleet, not the agent — the server
// re-stamps them authoritatively on launch, but we bake them in so the payload is self-describing.
function buildConfig(f: AgentForm, fleet: FleetForm): Record<string, unknown> {
  return {
    agent: { name: f.name.trim() },
    network: fleet.network,
    mode: f.mode,
    mainnet_ack: fleet.network === "mainnet" && fleet.mainnetAck,
    model: {
      provider: "openrouter",
      model_identifier: f.model.trim() || null,
      temperature: 0.2,
      max_tokens: 16000,
      api_key_env: "OPENROUTER_API_KEY",
      web_search: true,
    },
    scaffold: {
      archetype: f.archetype,
      params: { max_steps: 20, edge_threshold: f.edgeThreshold },
    },
    market_selection: {
      mode: "filter",
      status: "open",
      categories: [],
      keywords: [],
      order_by: "liquidity",
      verifiable: true,
      limit: 20,
      market_ids: [],
    },
    risk: {
      max_trade_usdc: f.maxTradeUsdc,
      max_position_per_market_usdc: f.maxPosUsdc,
      max_buys: f.maxBuys,
      max_sells: f.maxSells,
      slippage_pct: 2,
      starting_capital_usdc: fleet.startingCapital,
    },
    paper: { starting_cash_usdc: fleet.startingCapital },
    logging: { backend: "sqlite", sqlite_path: "./data/leaderboard.db", export_jsonl: false, tags: ["leaderboard"] },
    memory: { enabled: true },
    // Competitions run continuously — each agent is a long-lived watch daemon.
    watch: {
      poll_interval_seconds: 60,
      price_move_points: 0.05,
      timer_seconds: 3600,
      evaluate_on_start: true,
      max_cycles: null,
    },
  };
}

function num(v: string, d: number): number {
  const n = Number(v);
  return Number.isFinite(n) ? n : d;
}

export function RosterBuilder({ onLaunched }: { onLaunched: () => void }) {
  const archetypes = useAsync(() => api.archetypes(), []);
  const [agents, setAgents] = useState<AgentForm[]>(() => [
    blankAgent("deepseek/deepseek-v4-flash", "deepseek"),
    blankAgent("google/gemini-3.5-flash", "gemini"),
  ]);
  const [fleet, setFleet] = useState<FleetForm>({
    network: "testnet",
    mainnetAck: false,
    startingCapital: 10000,
    durationDays: 3,
    agentSpendCap: 100,
  });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [confirmText, setConfirmText] = useState("");
  const [tokenOpen, setTokenOpen] = useState(false);
  const [token, setTok] = useState(getToken());

  const archetypeList = archetypes.data?.archetypes ?? ["single_market_analyst"];

  const liveCount = agents.filter((a) => a.mode === "live").length;
  const anyLive = liveCount > 0;
  const anyMainnetLive = anyLive && fleet.network === "mainnet";
  const confirmWord = anyMainnetLive ? "MAINNET" : "LIVE";

  function patch(id: number, p: Partial<AgentForm>) {
    setAgents((xs) => xs.map((a) => (a.id === id ? { ...a, ...p } : a)));
  }
  function patchFleet(p: Partial<FleetForm>) {
    setFleet((f) => ({ ...f, ...p }));
  }
  function addAgent() {
    setAgents((xs) => [...xs, blankAgent()]);
  }
  function removeAgent(id: number) {
    setAgents((xs) => (xs.length > 1 ? xs.filter((a) => a.id !== id) : xs));
  }

  function preflightClient(): string | null {
    const names = agents.map((a) => a.name.trim());
    if (names.some((n) => !n)) return "Every agent needs a name.";
    if (new Set(names).size !== names.length) return "Agent names must be unique.";
    if (anyMainnetLive && !fleet.mainnetAck)
      return "Tick “acknowledge real money” to run live agents on mainnet.";
    if (!Number.isInteger(fleet.durationDays) || fleet.durationDays < 1 || fleet.durationDays > 60)
      return "Run for must be a whole number of days from 1 to 60.";
    if (!(fleet.agentSpendCap > 0 && fleet.agentSpendCap <= 5000))
      return "Model spend cap per agent must be more than 0 and at most $5,000.";
    return null;
  }

  function onLaunchClick() {
    setErr(null);
    const problem = preflightClient();
    if (problem) {
      setErr(problem);
      return;
    }
    if (anyLive) {
      setConfirming(true);
      return;
    }
    void doLaunch();
  }

  async function doLaunch() {
    setBusy(true);
    setErr(null);
    setToken(token); // persist any entered access token
    try {
      await api.launchCompetition(
        agents.map((a) => buildConfig(a, fleet)),
        {
          network: fleet.network,
          mainnet_ack: fleet.network === "mainnet" && fleet.mainnetAck,
          starting_capital_usdc: fleet.startingCapital,
          duration_days: fleet.durationDays,
          agent_spend_cap_usd: fleet.agentSpendCap,
        },
      );
      onLaunched();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        setTokenOpen(true);
        setErr("This server requires an access token to launch — enter it below and retry.");
      } else if (e instanceof ApiError) {
        setErr(typeof e.detail === "string" ? e.detail : JSON.stringify(e.detail));
      } else {
        setErr(e instanceof Error ? e.message : String(e));
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card" style={{ width: "min(820px, 100%)", textAlign: "left" }}>
      <h3 style={{ margin: 0 }}>Build your competition</h3>
      <p className="subtitle">
        Add the agents that will race on Delphi markets. Each runs in the <b>background</b> as its own
        process until you stop it, trading <b>paper</b> (simulated) or <b>live</b>. Launching also
        starts the chain connection and the settle/mark loop that keeps the chart moving.
      </p>

      <div className="banner">
        ⓘ Agents keep running in the background after you close this tab. Stop them anytime from the
        leaderboard (per-agent or “Stop all”). At most <b>one</b> live trader is allowed for now; the
        rest run paper.
      </div>

      <div className="card" style={{ marginBottom: 8 }}>
        <strong>Competition settings</strong>
        <div className="grid3" style={{ marginTop: 6 }}>
          <div className="field">
            <label>Network</label>
            <select value={fleet.network} onChange={(e) => patchFleet({ network: e.target.value })}>
              <option value="testnet">testnet</option>
              <option value="mainnet">mainnet (real money)</option>
            </select>
          </div>
          <div className="field">
            <label>Starting capital (USDC)</label>
            <input
              type="number"
              value={fleet.startingCapital}
              onChange={(e) => patchFleet({ startingCapital: num(e.target.value, 10000) })}
            />
          </div>
          <div className="field">
            <label>Run for (days)</label>
            <input
              type="number"
              min={1}
              max={60}
              step={1}
              value={fleet.durationDays}
              onChange={(e) => patchFleet({ durationDays: num(e.target.value, 3) })}
            />
          </div>
          <div className="field">
            <label>Model spend cap per agent (USD)</label>
            <input
              type="number"
              min={1}
              max={5000}
              step={1}
              value={fleet.agentSpendCap}
              onChange={(e) => patchFleet({ agentSpendCap: num(e.target.value, 100) })}
            />
          </div>
        </div>
        {anyMainnetLive ? (
          <label className="neg" style={{ display: "flex", alignItems: "center", gap: 6, marginTop: 6 }}>
            <input
              type="checkbox"
              style={{ width: "auto" }}
              checked={fleet.mainnetAck}
              onChange={(e) => patchFleet({ mainnetAck: e.target.checked })}
            />
            I acknowledge the live agent trades <b>REAL money</b> on mainnet
          </label>
        ) : null}
      </div>

      {agents.map((a, i) => (
        <div className="card agent-row" key={a.id}>
          <div className="toolbar">
            <strong>Agent {i + 1}</strong>
            <span className="spacer" />
            <button className="btn" disabled={agents.length <= 1} onClick={() => removeAgent(a.id)}>
              Remove
            </button>
          </div>

          <div className="grid3">
            <div className="field">
              <label>Name</label>
              <input value={a.name} onChange={(e) => patch(a.id, { name: e.target.value })} />
            </div>
            <div className="field">
              <label>Model</label>
              <input
                list="model-options"
                value={a.model}
                placeholder="provider/model"
                onChange={(e) => patch(a.id, { model: e.target.value })}
              />
            </div>
            <div className="field">
              <label>Archetype</label>
              <select value={a.archetype} onChange={(e) => patch(a.id, { archetype: e.target.value })}>
                {archetypeList.map((x) => (
                  <option key={x} value={x}>
                    {x}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="grid3">
            <div className="field">
              <label>Mode</label>
              <select value={a.mode} onChange={(e) => patch(a.id, { mode: e.target.value })}>
                <option value="paper">paper (simulated)</option>
                <option value="live">live (real trades)</option>
              </select>
            </div>
            <div className="field">
              <label>Max trade (USDC)</label>
              <input
                type="number"
                value={a.maxTradeUsdc}
                onChange={(e) => patch(a.id, { maxTradeUsdc: num(e.target.value, 100) })}
              />
            </div>
            <div className="field">
              <label>Max position / market (USDC)</label>
              <input
                type="number"
                value={a.maxPosUsdc}
                onChange={(e) => patch(a.id, { maxPosUsdc: num(e.target.value, 500) })}
              />
            </div>
          </div>

          <button className="advanced-toggle" onClick={() => patch(a.id, { open: !a.open })}>
            {a.open ? "▾" : "▸"} Advanced (edge, buy/sell caps)
          </button>
          {a.open ? (
            <div className="grid3">
              <div className="field">
                <label>Edge threshold</label>
                <input
                  type="number"
                  step="0.01"
                  value={a.edgeThreshold}
                  onChange={(e) => patch(a.id, { edgeThreshold: num(e.target.value, 0.08) })}
                />
              </div>
              <div className="field">
                <label>Max buys (−1 = ∞)</label>
                <input
                  type="number"
                  value={a.maxBuys}
                  onChange={(e) => patch(a.id, { maxBuys: num(e.target.value, 3) })}
                />
              </div>
              <div className="field">
                <label>Max sells (−1 = ∞)</label>
                <input
                  type="number"
                  value={a.maxSells}
                  onChange={(e) => patch(a.id, { maxSells: num(e.target.value, -1) })}
                />
              </div>
            </div>
          ) : null}
        </div>
      ))}

      <datalist id="model-options">
        {MODELS.map((m) => (
          <option key={m} value={m} />
        ))}
      </datalist>

      <div className="toolbar" style={{ marginTop: 4 }}>
        <button className="btn" onClick={addAgent}>
          + Add agent
        </button>
        <span className="spacer" />
        <button className="btn btn-primary" disabled={busy} onClick={onLaunchClick}>
          {busy ? "Launching…" : `Launch competition (${agents.length})`}
        </button>
      </div>

      <button className="advanced-toggle" onClick={() => setTokenOpen((o) => !o)}>
        {tokenOpen ? "▾" : "▸"} Access token (only if the server requires one)
      </button>
      {tokenOpen ? (
        <div className="field">
          <input
            type="password"
            value={token}
            placeholder="X-Dashboard-Token"
            onChange={(e) => setTok(e.target.value)}
          />
        </div>
      ) : null}

      {err ? <ErrorBox message={err} /> : null}

      {confirming ? (
        <div className="modal-backdrop" onClick={() => setConfirming(false)}>
          <div className="card modal" onClick={(e) => e.stopPropagation()}>
            <h3 className={anyMainnetLive ? "neg" : ""}>
              {anyMainnetLive ? "⚠ Launch with REAL-money mainnet agents" : "Launch with live trading"}
            </h3>
            <p>
              {agents.filter((a) => a.mode === "live").length} agent(s) will place{" "}
              {anyMainnetLive ? <b>real on-chain trades that spend real USDC</b> : "real on-chain testnet trades"}.
            </p>
            <p>
              Type <b>{confirmWord}</b> to confirm:
            </p>
            <input value={confirmText} onChange={(e) => setConfirmText(e.target.value)} autoFocus />
            <div className="toolbar" style={{ marginTop: 10 }}>
              <button className="btn" onClick={() => setConfirming(false)}>
                Cancel
              </button>
              <span className="spacer" />
              <button
                className={anyMainnetLive ? "btn btn-danger" : "btn btn-primary"}
                disabled={confirmText !== confirmWord || busy}
                onClick={() => {
                  setConfirming(false);
                  setConfirmText("");
                  void doLaunch();
                }}
              >
                Launch
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
