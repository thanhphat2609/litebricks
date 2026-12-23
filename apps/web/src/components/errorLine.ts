/** The line of the code that an error is about, from 1; null when the message does not say. */
export function errorLine(message: string, code: string, python = false): number | null {
  if (python) {
    // the last place in the cell itself; places in libraries have a path instead of <cell n>
    const places = [...message.matchAll(/File "<cell \d+>", line (\d+)/g)];
    return places.length ? Number(places[places.length - 1][1]) : null;
  }
  // SQL: a line of text, and below it ^^^ under the part that is wrong
  const m = message.match(/\n([^\n]*)\n( *)(\^+)/);
  if (!m) return null;
  const lines = code.split("\n");
  const shown = m[1].trim();
  const same = lines.findIndex((l) => l.trim() === shown);
  if (same >= 0) return same + 1;
  // DuckDB shows its own version of the statement on one line: look for the word
  const word = m[1].slice(m[2].length, m[2].length + m[3].length).match(/^\w+/)?.[0];
  const at = word ? lines.findIndex((l) => new RegExp(`\\b${word}\\b`).test(l.replace(/--.*$/, ""))) : -1;
  return at >= 0 ? at + 1 : null;
}
