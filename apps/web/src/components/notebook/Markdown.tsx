import { ReactNode } from "react";

/** Bold, italic, code and links inside one line. Builds elements, so no HTML from the text is ever used. */
function inline(text: string): ReactNode[] {
  return text.split(/(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*|\[[^\]]+\]\(https?:\/\/[^)\s]+\))/g).map((t, i) => {
    if (/^`.+`$/.test(t)) return <code key={i}>{t.slice(1, -1)}</code>;
    if (/^\*\*.+\*\*$/.test(t)) return <strong key={i}>{t.slice(2, -2)}</strong>;
    if (/^\*.+\*$/.test(t)) return <em key={i}>{t.slice(1, -1)}</em>;
    const link = t.match(/^\[(.+)\]\((.+)\)$/);
    return link ? (
      <a key={i} href={link[2]} target="_blank" rel="noreferrer">
        {link[1]}
      </a>
    ) : (
      t
    );
  });
}

/** The small part of Markdown that notes need: headings, lists, code blocks and paragraphs. */
export default function Markdown({ text }: { text: string }) {
  const blocks = text.split(/(```[\s\S]*?```)/).flatMap((b) => (b.startsWith("```") ? [b] : b.split(/\n\s*\n/)));
  return (
    <>
      {blocks
        .filter((b) => b.trim())
        .map((block, i) => {
          if (block.startsWith("```")) return <pre key={i}>{block.replace(/^```\w*\n?|\n?```$/g, "")}</pre>;
          return block
            .trim()
            .split(/\n(?=#{1,4} )|(?<=^#{1,4} .*)\n/m)
            .map((part, j) => {
              const h = part.match(/^(#{1,4}) (.*)$/);
              if (h) {
                const H = `h${h[1].length}` as "h1";
                return <H key={`${i}.${j}`}>{inline(h[2])}</H>;
              }
              const lines = part.split("\n");
              if (lines.every((l) => /^\s*[-*] /.test(l))) {
                return (
                  <ul key={`${i}.${j}`}>
                    {lines.map((l, k) => (
                      <li key={k}>{inline(l.replace(/^\s*[-*] /, ""))}</li>
                    ))}
                  </ul>
                );
              }
              return <p key={`${i}.${j}`}>{inline(lines.join(" "))}</p>;
            });
        })}
    </>
  );
}
