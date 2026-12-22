import { Badge, KeyValues } from "../../components/ui";

export interface Engine {
  name: string;
  role: string;
  version: string;
  threads?: number;
  memory_limit?: string;
  query_timeout_seconds?: number;
  isolated?: boolean;
}

export default function Engines({ engines }: { engines: Engine[] }) {
  return (
    <div className="cards">
      {engines.map((e) => (
        <div className="card" key={e.name}>
          <h3>
            {e.name} <small>{e.version}</small>
          </h3>
          <p className="muted">{e.role}</p>
          <KeyValues
            items={[
              ...(e.threads ? [["Threads", e.threads] as [string, React.ReactNode]] : []),
              ...(e.memory_limit
                ? [[`Memory limit / ${e.isolated ? "notebook" : "query"}`, e.memory_limit] as [string, React.ReactNode]]
                : []),
              ...(e.isolated !== undefined
                ? [
                    ["Runs in", e.isolated ? "a container of its own" : "a process of the server"] as [
                      string,
                      React.ReactNode,
                    ],
                  ]
                : []),
              ...(e.query_timeout_seconds
                ? [["Query timeout", `${e.query_timeout_seconds}s`] as [string, React.ReactNode]]
                : []),
              ["Status", <Badge status="SUCCESS" label="Ready" />],
            ]}
          />
        </div>
      ))}
    </div>
  );
}
