import { useEffect, useState } from "react";
import { fetchConnectionContext, type ConnectionContext } from "../lib/api";

export function ConnectionStatusView({ context }: { context: ConnectionContext }) {
  return <div role="status" style={{ fontSize: 12, lineHeight: 1.5 }}>
    <strong>{context.message}</strong>
    <div>Connection selection only; live availability is checked when you query.</div>
    <div>{context.genie_message}</div>
  </div>;
}

export default function ConnectionStatus({ token }: { token: string }) {
  const [context, setContext] = useState<ConnectionContext | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    let sequence = 0;
    const load = () => {
      const request = ++sequence;
      setContext(null); setFailed(false);
      fetchConnectionContext(token).then(value => {
        if (active && request === sequence) setContext(value);
      }).catch(() => { if (active && request === sequence) setFailed(true); });
    };
    load();
    window.addEventListener("focus", load);
    window.addEventListener("analytix:access-changed", load);
    return () => { active = false; window.removeEventListener("focus", load); window.removeEventListener("analytix:access-changed", load); };
  }, [token]);
  return context ? <ConnectionStatusView context={context} /> : <small role="status">{failed ? "Connection selection could not be checked. Contact your Tenant Admin." : "Checking your connection selection…"}</small>;
}
