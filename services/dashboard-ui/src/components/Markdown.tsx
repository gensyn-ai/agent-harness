import type { ReactNode } from "react";

/**
 * A tiny, dependency-free Markdown renderer for the small subset the guide actually emits:
 * **bold**, *italic*, `code`, and ordered/unordered lists. It builds React elements (never
 * dangerouslySetInnerHTML), so LLM output can't inject markup.
 *
 * Deliberately NOT supported: _underscore_ emphasis. The harness talks about snake_case names
 * constantly (single_market_analyst, plan_execute), and treating intraword underscores as italic
 * would mangle them — GitHub-flavored Markdown ignores them too.
 */

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  // Fresh regex per call: it carries lastIndex state and renderInline recurses (bold contents).
  const re = /(`[^`]+`)|(\*\*[\s\S]+?\*\*)|(\*[^*\n]+?\*)/g;
  const nodes: ReactNode[] = [];
  let last = 0;
  let n = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) nodes.push(text.slice(last, m.index));
    const key = `${keyPrefix}-${n++}`;
    if (m[1]) nodes.push(<code key={key}>{m[1].slice(1, -1)}</code>);
    else if (m[2]) nodes.push(<strong key={key}>{renderInline(m[2].slice(2, -2), key)}</strong>);
    else if (m[3]) nodes.push(<em key={key}>{m[3].slice(1, -1)}</em>);
    last = re.lastIndex;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

const OL_RE = /^\s*\d+\.\s+(.*)$/;
const UL_RE = /^\s*[-*]\s+(.*)$/;

export function Markdown({ text, className }: { text: string; className?: string }) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  let key = 0;

  while (i < lines.length) {
    const line = lines[i];

    if (OL_RE.test(line)) {
      const items: string[] = [];
      for (let m: RegExpMatchArray | null; i < lines.length && (m = lines[i].match(OL_RE)); i++) {
        items.push(m[1]);
      }
      const k = key++;
      blocks.push(
        <ol key={k}>
          {items.map((it, j) => (
            <li key={j}>{renderInline(it, `ol-${k}-${j}`)}</li>
          ))}
        </ol>,
      );
      continue;
    }

    if (UL_RE.test(line)) {
      const items: string[] = [];
      for (let m: RegExpMatchArray | null; i < lines.length && (m = lines[i].match(UL_RE)); i++) {
        items.push(m[1]);
      }
      const k = key++;
      blocks.push(
        <ul key={k}>
          {items.map((it, j) => (
            <li key={j}>{renderInline(it, `ul-${k}-${j}`)}</li>
          ))}
        </ul>,
      );
      continue;
    }

    if (line.trim() === "") {
      i++;
      continue;
    }

    // Run of consecutive plain lines → one paragraph, soft line breaks between them.
    const para: string[] = [];
    while (i < lines.length && lines[i].trim() !== "" && !OL_RE.test(lines[i]) && !UL_RE.test(lines[i])) {
      para.push(lines[i]);
      i++;
    }
    const k = key++;
    blocks.push(
      <p key={k}>
        {para.flatMap((l, j) => {
          const inline = renderInline(l, `p-${k}-${j}`);
          return j === 0 ? inline : [<br key={`br-${k}-${j}`} />, ...inline];
        })}
      </p>,
    );
  }

  return <div className={className}>{blocks}</div>;
}
