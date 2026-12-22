import Icon from "../../components/Icon";

export type Param = [name: string, value: string];
export const toParams = (o: Record<string, unknown>): Param[] =>
  Object.entries(o).map(([k, v]) => [k, typeof v === "string" ? v : JSON.stringify(v)]);
export const fromParams = (rows: Param[]): Record<string, string> =>
  Object.fromEntries(rows.filter(([k]) => k.trim()).map(([k, v]) => [k.trim(), v]));
export const today = () => {
  const d = new Date();
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
};

/** Edit parameters as rows of name and value. */
export default function ParamRows({ value, onChange }: { value: Param[]; onChange: (v: Param[]) => void }) {
  const set = (i: number, at: 0 | 1, text: string) =>
    onChange(value.map((p, k) => (k !== i ? p : at ? [p[0], text] : [text, p[1]])));
  return (
    <div className="params">
      {value.map(([k, v], i) => (
        <div className="row" key={i}>
          <input aria-label="Parameter name" placeholder="name" value={k} onChange={(e) => set(i, 0, e.target.value)} />
          <input
            aria-label="Parameter value"
            placeholder="value"
            className="grow"
            value={v}
            onChange={(e) => set(i, 1, e.target.value)}
          />
          <button
            className="icon-btn"
            title="Remove parameter"
            aria-label="Remove parameter"
            onClick={() => onChange(value.filter((_, n) => n !== i))}
          >
            <Icon name="x" size={15} />
          </button>
        </div>
      ))}
      <button onClick={() => onChange([...value, ["", ""]])}>
        <Icon name="plus" size={14} /> Add parameter
      </button>
    </div>
  );
}
