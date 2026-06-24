import { useEffect, useRef, useState } from "react";
import type { KeyboardEvent as ReactKeyboardEvent } from "react";
import { useLocation } from "react-router-dom";
import { ApiError, api } from "../api";
import type { GuideMessage } from "../types";
import { Markdown } from "./Markdown";

/**
 * Optional, non-invasive in-dashboard guide. A floating "? Guide" button (bottom-right)
 * toggles a panel that floats over the corner WITHOUT a backdrop, so the rest of the
 * dashboard stays fully usable while chatting. It is closed by default and never auto-opens.
 *
 * Request/response only (no streaming). The guide is read-only: it explains and points, it
 * cannot act for the user. If the backend has no LLM key it returns 503 — we then hide the
 * launcher for the rest of the session so the feature simply isn't there for that deployment.
 */
const OPEN_KEY = "guideOpen";
const MSGS_KEY = "guideMessages";
const UNAVAILABLE_KEY = "guideUnavailable"; // sessionStorage — reset on a fresh session
const MAX_STORED = 40;

function loadOpen(): boolean {
  try {
    return localStorage.getItem(OPEN_KEY) === "1";
  } catch {
    return false;
  }
}

function loadMessages(): GuideMessage[] {
  try {
    const raw = localStorage.getItem(MSGS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (Array.isArray(parsed)) {
      return (parsed as GuideMessage[])
        .filter(
          (m) =>
            m &&
            (m.role === "user" || m.role === "assistant") &&
            typeof m.content === "string",
        )
        .slice(-MAX_STORED);
    }
  } catch {
    /* ignore corrupt/blocked storage */
  }
  return [];
}

export function GuideChat() {
  const location = useLocation();
  const [unavailable, setUnavailable] = useState<boolean>(() => {
    try {
      return sessionStorage.getItem(UNAVAILABLE_KEY) === "1";
    } catch {
      return false;
    }
  });
  const [open, setOpen] = useState<boolean>(loadOpen);
  const [messages, setMessages] = useState<GuideMessage[]>(loadMessages);
  const [input, setInput] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const inputRef = useRef<HTMLTextAreaElement>(null);
  const fabRef = useRef<HTMLButtonElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    try {
      localStorage.setItem(OPEN_KEY, open ? "1" : "0");
    } catch {
      /* ignore */
    }
  }, [open]);

  useEffect(() => {
    try {
      localStorage.setItem(MSGS_KEY, JSON.stringify(messages.slice(-MAX_STORED)));
    } catch {
      /* ignore */
    }
  }, [messages]);

  // Focus the input on open; Esc closes. Deliberately NO focus trap — this is a
  // complementary widget, not a modal, so the user must be able to Tab back to the page.
  useEffect(() => {
    if (!open) return;
    inputRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight });
  }, [messages, pending]);

  if (unavailable) return null;

  function closePanel() {
    setOpen(false);
    fabRef.current?.focus();
  }

  async function ask(history: GuideMessage[]) {
    setError(null);
    setPending(true);
    try {
      const res = await api.guideChat(history, location.pathname);
      setMessages([...history, { role: "assistant" as const, content: res.reply }]);
    } catch (e) {
      if (e instanceof ApiError && e.status === 503) {
        try {
          sessionStorage.setItem(UNAVAILABLE_KEY, "1");
        } catch {
          /* ignore */
        }
        setUnavailable(true);
      } else {
        setError(
          e instanceof ApiError ? e.message : "Something went wrong. Please try again.",
        );
      }
    } finally {
      setPending(false);
    }
  }

  function send() {
    const text = input.trim();
    if (!text || pending) return;
    const next: GuideMessage[] = [...messages, { role: "user", content: text }];
    setMessages(next);
    setInput("");
    void ask(next);
  }

  function onKeyDown(e: ReactKeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  }

  return (
    <>
      <button
        ref={fabRef}
        type="button"
        className="guide-fab"
        aria-label={open ? "Close dashboard guide" : "Open dashboard guide"}
        aria-expanded={open}
        aria-controls="guide-panel"
        onClick={() => (open ? closePanel() : setOpen(true))}
      >
        {open ? "✕ Guide" : "? Guide"}
      </button>

      {open && (
        <div id="guide-panel" className="guide-panel" role="dialog" aria-label="Dashboard guide">
          <div className="guide-head">
            <span className="guide-title">Guide</span>
            <button
              type="button"
              className="guide-close"
              aria-label="Close guide"
              onClick={closePanel}
            >
              ✕
            </button>
          </div>

          <div className="guide-messages" ref={scrollRef} aria-live="polite">
            {messages.length === 0 && !pending && (
              <div className="guide-msg assistant guide-intro">
                Hi! I can explain anything on this dashboard — what the metrics mean, what each
                page does, or how to launch an agent. Try “what is a Brier score?” or “how do I
                start a run?”
              </div>
            )}
            {messages.map((m, i) =>
              m.role === "assistant" ? (
                <Markdown key={i} className="guide-msg assistant guide-md" text={m.content} />
              ) : (
                <div key={i} className={`guide-msg ${m.role}`}>
                  {m.content}
                </div>
              ),
            )}
            {pending && <div className="guide-msg assistant guide-typing">thinking…</div>}
            {error && (
              <div className="guide-error">
                {error}{" "}
                <button type="button" className="guide-retry" onClick={() => void ask(messages)}>
                  Retry
                </button>
              </div>
            )}
          </div>

          <div className="guide-input-row">
            <textarea
              ref={inputRef}
              className="guide-input"
              rows={2}
              placeholder="Ask about the dashboard…"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={onKeyDown}
              disabled={pending}
            />
            <button
              type="button"
              className="btn btn-primary guide-send"
              onClick={send}
              disabled={pending || !input.trim()}
            >
              Send
            </button>
          </div>
        </div>
      )}
    </>
  );
}
