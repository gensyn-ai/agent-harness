import { useState, type ReactNode } from "react";

// Always-visible one-line explanation under a form field. The hover `title`
// tooltips stay for a shorter version, but first-time users shouldn't have to
// discover hover to learn what "max steps" or "slippage" mean.
export function FieldHint({ children }: { children: ReactNode }) {
  return <p className="field-hint">{children}</p>;
}

// Numeric input that edits as text but commits a number
export function NumberField({
  value,
  onChange,
  step,
  min,
  disabled,
  title,
}: {
  value: number;
  onChange: (n: number) => void;
  step?: string;
  min?: string;
  disabled?: boolean;
  title?: string;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <input
      type="number"
      step={step}
      min={min}
      disabled={disabled}
      title={title}
      value={draft ?? String(value)}
      onFocus={() => setDraft(String(value))}
      onChange={(e) => {
        const raw = e.target.value;
        setDraft(raw);
        if (raw !== "" && Number.isFinite(Number(raw))) onChange(Number(raw));
      }}
      onBlur={() => {
        if (draft !== null && (draft === "" || !Number.isFinite(Number(draft)))) onChange(0);
        setDraft(null);
      }}
    />
  );
}

/** Rarely-changed knobs for a step, collapsed by default. */
export function MoreOptions({ summary, children }: { summary: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        className="advanced-toggle"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        {open ? "▾" : "▸"} More options{open ? "" : ` — ${summary}`}
      </button>
      {open ? <div className="form-grid">{children}</div> : null}
    </>
  );
}

export function CheckboxLabel({
  checked,
  onChange,
  children,
  title,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  children: ReactNode;
  title?: string;
}) {
  return (
    <label
      className="muted"
      style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 400 }}
      title={title}
    >
      <input
        type="checkbox"
        style={{ width: "auto", boxShadow: "none" }}
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
      />
      {children}
    </label>
  );
}
