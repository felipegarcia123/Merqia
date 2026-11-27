import type { ReactNode } from "react";

function inline(value: string): ReactNode[] {
  return value.split(/(\*\*[^*]+\*\*)/g).filter(Boolean).map((part, index) =>
    part.startsWith("**") && part.endsWith("**")
      ? <strong key={index}>{part.slice(2, -2)}</strong> : part);
}

function cells(line: string): string[] {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(cell => cell.trim());
}

function isTableDivider(line: string): boolean {
  return /^\|[\s:|-]+\|$/.test(line.trim()) && cells(line).every(cell => /^:?-{3,}:?$/.test(cell));
}

/** Render a small, text-only Markdown subset; never interpret model output as HTML. */
export function BusinessAiAnswer({ answer }: { answer: string }) {
  const lines = answer.split(/\r?\n/);
  const blocks: ReactNode[] = [];
  for (let index = 0; index < lines.length;) {
    const line = lines[index].trim();
    if (!line) { index += 1; continue; }
    const heading = /^(#{1,3})\s+(.+)$/.exec(line);
    if (heading) {
      const title = inline(heading[2]);
      blocks.push(heading[1].length === 1 ? <h3 key={index}>{title}</h3>
        : heading[1].length === 2 ? <h4 key={index}>{title}</h4> : <h5 key={index}>{title}</h5>);
      index += 1;
      continue;
    }
    if (line.startsWith("|") && index + 1 < lines.length && isTableDivider(lines[index + 1])) {
      const headers = cells(line);
      const rows: string[][] = [];
      index += 2;
      while (index < lines.length && lines[index].trim().startsWith("|")) {
        rows.push(cells(lines[index]));
        index += 1;
      }
      blocks.push(<div className="ai-message__table-wrap" key={`table-${index}`}><table>
        <thead><tr>{headers.map((header, cell) => <th key={cell} scope="col">{inline(header)}</th>)}</tr></thead>
        <tbody>{rows.map((row, rowIndex) => <tr key={rowIndex}>{headers.map((_, cell) =>
          <td key={cell}>{inline(row[cell] || "")}</td>)}</tr>)}</tbody>
      </table></div>);
      continue;
    }
    if (/^[-*]\s+/.test(line)) {
      const items: string[] = [];
      while (index < lines.length && /^[-*]\s+/.test(lines[index].trim())) {
        items.push(lines[index].trim().slice(2));
        index += 1;
      }
      blocks.push(<ul key={`list-${index}`}>{items.map((item, itemIndex) =>
        <li key={itemIndex}>{inline(item)}</li>)}</ul>);
      continue;
    }
    const paragraph: string[] = [line];
    index += 1;
    while (index < lines.length && lines[index].trim()
        && !/^(#{1,3}\s|[-*]\s|\|)/.test(lines[index].trim())) {
      paragraph.push(lines[index].trim());
      index += 1;
    }
    blocks.push(<p key={`paragraph-${index}`}>{inline(paragraph.join(" "))}</p>);
  }
  return <div className="ai-message__answer">{blocks}</div>;
}
