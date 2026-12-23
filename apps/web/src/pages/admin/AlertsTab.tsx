import { useState } from "react";
import { api } from "../../api";
import { errMsg, ErrorBox, Spinner, Time, useAsync } from "../../components/ui";

interface Channel {
  host: string | null;
  since: string | null;
  error: string | null;
}
const URL = "/api/2.0/alerts/channel";

/** Admin: the chat channel that hears about failed runs. */
export default function AlertsTab() {
  const channel = useAsync(() => api.get<Channel>(URL), []);
  const [address, setAddress] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const act = async (fn: () => Promise<unknown>, done: string) => {
    setErr(null);
    setMsg(null);
    try {
      await fn();
      setMsg(done);
      channel.reload();
    } catch (e) {
      setErr(errMsg(e));
    }
  };
  const c = channel.data;
  return (
    <>
      <p>
        When a run fails, the owner of the job sees it on Home and next to <em>Jobs</em> in the menu. It can also go to
        a channel in Teams, Slack or Discord.
      </p>
      <ErrorBox error={err ?? channel.error} />
      {!c && !channel.error && <Spinner />}
      {c && (
        <>
          <p>
            {c.host ? (
              <>
                Alerts go to <strong>{c.host}</strong>, set <Time at={c.since} />.
              </>
            ) : (
              "No channel is set."
            )}
          </p>
          {c.error && <ErrorBox error={`The last alert was not sent: ${c.error}`} />}
          <form
            className="row wrap"
            onSubmit={(e) => {
              e.preventDefault();
              act(async () => {
                await api.put(URL, { url: address });
                setAddress("");
              }, "Saved. Send a test to be sure that it works.");
            }}
          >
            <input
              type="password"
              autoComplete="off"
              aria-label="Webhook address"
              placeholder="https://… (the webhook address of the channel)"
              className="wide-input"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
            />
            <button className="primary" disabled={!address.trim()}>
              Save
            </button>
            {c.host && (
              <>
                <button type="button" onClick={() => act(() => api.post(`${URL}/test`), `Test sent to ${c.host}`)}>
                  Send a test
                </button>
                <button type="button" onClick={() => act(() => api.put(URL, { url: null }), "Alerts stay here now")}>
                  Stop sending
                </button>
              </>
            )}
          </form>
          {msg && <p className="ok-text">{msg}</p>}
          <p className="hint">
            The channel gives you the address: in Slack an <em>incoming webhook</em>, in Teams a <em>workflow</em> for
            webhook requests, in Discord <em>Integrations &gt; Webhooks</em>. It is stored encrypted and not shown
            again. A message has the names of the job, its owner and the failed tasks, never data or error texts.
          </p>
        </>
      )}
    </>
  );
}
