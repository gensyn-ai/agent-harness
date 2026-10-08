import type { ReactNode } from "react";

/**
 * A tiny, dependency-free Markdown renderer for the subset the guide and the agent journal
 * emit: # headings, --- rules, **bold**, *italic*, `code`, and ordered/unordered lists (with
 * indented sub-items). It builds React elements (never dangerouslySetInnerHTML), so LLM
 * output can't inject markup.
 *
 * Deliberately NOT supported: _underscore_ emphasis. The harness talks about snake_case names
 * constantly (single_market_analyst, plan_execute), and treating intraword underscores as italic
 * would mangle them — GitHub-flavored Markdown ignores them too.
 */

function renderInline(text: string, keyPrefix: string, outcomes: boolean): ReactNode[] {
  // Fresh regex per call: it carries lastIndex state and renderInline recurses (bold contents).
  const re = outcomes
    ? /(`[^`]+`)|(\*\*[\s\S]+?\*\*)|(\*[^*\n]+?\*)|\b(LOST|WON)\b/g
    : /(`[^`]+`)|(\*\*[\s\S]+?\*\*)|(\*[^*\n]+?\*)/g;
  const nodes: ReactNode[] = [];
  let last = 0;
  let n = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) nodes.push(text.slice(last, m.index));
    const key = `${keyPrefix}-${n++}`;
    if (m[1]) nodes.push(<code key={key}>{m[1].slice(1, -1)}</code>);
    else if (m[2]) nodes.push(<strong key={key}>{renderInline(m[2].slice(2, -2), key, outcomes)}</strong>);
    else if (m[3]) nodes.push(<em key={key}>{m[3].slice(1, -1)}</em>);
    else if (m[4]) nodes.push(<span key={key} className={m[4] === "WON" ? "md-won" : "md-lost"}>{m[4]}</span>);
    last = re.lastIndex;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

const HEADING_RE = /^\s*(#{1,4})\s+(.*)$/;
const RULE_RE = /^\s*([-*_])(\s*\1){2,}\s*$/;
const OL_RE = /^(\s*)\d+[.)]\s+(.*)$/;
const UL_RE = /^(\s*)[-*+]\s+(.*)$/;
const CONTINUATION_RE = /^\s{2,}\S/;

function depthOf(indent: string): number {
  return Math.min(3, Math.floor(indent.replace(/\t/g, "  ").length / 2));
}

export function Markdown({
  text,
  className,
  highlightOutcomes = false,
}: {
  text: string;
  className?: string;
  /** Color the words LOST / WON (trade outcomes in the journal). */
  highlightOutcomes?: boolean;
}) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  const inline = (s: string, k: string) => renderInline(s, k, highlightOutcomes);
  const isBlockStart = (l: string) =>
    HEADING_RE.test(l) || RULE_RE.test(l) || OL_RE.test(l) || UL_RE.test(l);
  let i = 0;
  let key = 0;

  while (i < lines.length) {
    const line = lines[i];

    const h = line.match(HEADING_RE);
    if (h) {
      const k = key++;
      const level = h[1].length;
      const Tag = `h${level + 2}` as "h3" | "h4" | "h5" | "h6";
      blocks.push(
        <Tag key={k} className={`md-h md-h${level}`}>
          {inline(h[2], `h-${k}`)}
        </Tag>,
      );
      i++;
      continue;
    }

    if (RULE_RE.test(line)) {
      blocks.push(<hr key={key++} />);
      i++;
      continue;
    }

    const listRe = OL_RE.test(line) ? OL_RE : UL_RE.test(line) ? UL_RE : null;
    if (listRe) {
      const items: { text: string; depth: number }[] = [];
      const otherRe = listRe === OL_RE ? UL_RE : OL_RE;
      while (i < lines.length) {
        const same = lines[i].match(listRe);
        const nested = same ? null : lines[i].match(otherRe); // e.g. "- note" under "1. step"
        const m = same ?? (nested && depthOf(nested[1]) > 0 ? nested : null);
        if (m) {
          items.push({ text: m[2], depth: depthOf(m[1]) });
        } else if (items.length && CONTINUATION_RE.test(lines[i]) && !isBlockStart(lines[i])) {
          items[items.length - 1].text += " " + lines[i].trim(); // wrapped list item
        } else break;
        i++;
      }
      const k = key++;
      const Tag = listRe === OL_RE ? "ol" : "ul";
      blocks.push(
        <Tag key={k}>
          {items.map((it, j) => (
            <li key={j} className={it.depth ? `md-d${it.depth}` : undefined}>
              {inline(it.text, `li-${k}-${j}`)}
            </li>
          ))}
        </Tag>,
      );
      continue;
    }

    if (line.trim() === "") {
      i++;
      continue;
    }

    // Run of consecutive plain lines → one paragraph, soft line breaks between them.
    const para: string[] = [];
    while (i < lines.length && lines[i].trim() !== "" && !isBlockStart(lines[i])) {
      para.push(lines[i]);
      i++;
    }
    const k = key++;
    blocks.push(
      <p key={k}>
        {para.flatMap((l, j) => {
          const nodes = inline(l, `p-${k}-${j}`);
          return j === 0 ? nodes : [<br key={`br-${k}-${j}`} />, ...nodes];
        })}
      </p>,
    );
  }

  return <div className={className}>{blocks}</div>;
}
