import { STEPS, type StepId } from "./form";

/** Numbered section bar: click any step; the fill shows progress; ⚠ marks steps with issues. */
export function Stepper({
  current,
  issues,
  onSelect,
}: {
  current: number;
  issues: Partial<Record<StepId, string[]>>;
  onSelect: (i: number) => void;
}) {
  const fill = (current / (STEPS.length - 1)) * 100;
  return (
    <nav className="stepper" aria-label="Configuration steps">
      <div className="stepper-track" aria-hidden>
        <div className="stepper-fill" style={{ width: `${fill}%` }} />
      </div>
      <ol>
        {STEPS.map((s, i) => {
          const issue = !!issues[s.id]?.length;
          const state = i === current ? "current" : i < current ? "done" : "todo";
          return (
            <li key={s.id} className={`stepper-${state}${issue ? " stepper-issue" : ""}`}>
              <button
                type="button"
                onClick={() => onSelect(i)}
                aria-current={i === current ? "step" : undefined}
                title={issue ? issues[s.id]!.join("\n") : s.label}
              >
                <span className="stepper-num">{issue ? "!" : i + 1}</span>
                <span className="stepper-label">{s.label}</span>
              </button>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
