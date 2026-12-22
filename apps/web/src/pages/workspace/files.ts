/** Small facts about workspace paths. */
export const langOf = (p: string) => {
  const ext = p.slice(p.lastIndexOf(".") + 1).toLowerCase();
  return (
    ({ py: "python", sql: "sql", md: "markdown", yml: "yaml", yaml: "yaml", json: "json" } as Record<string, string>)[
      ext
    ] ?? "plaintext"
  );
};
export const isYaml = (p: string | null) => !!p && /\.ya?ml$/i.test(p);
export const parentOf = (p: string) => (p.includes("/") ? p.slice(0, p.lastIndexOf("/")) : "");
export const yamlTemplate = (
  home: string,
) => `# A pipeline: this file is the source of truth for the job. Save, then press "Sync as job".
name: my_pipeline
description: What this pipeline does
# schedule:
#   cron: "0 2 * * *"
#   timezone: UTC
#   paused: true
tasks:
  - key: first_task
    file: ${home}/first_task.py
  - key: second_task
    file: ${home}/second_task.py
    depends_on: [first_task]
    retries: 1
`;
export const nameOf = (p: string) => p.slice(p.lastIndexOf("/") + 1);
