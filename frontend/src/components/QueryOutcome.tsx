interface Props {
  status?: string;
  events?: string[];
}

const labels: Record<string, string> = {
  response_only: "Genie response — no data query confirmed",
  query_completed: "Governed query completed",
  no_results: "Query completed — no matching records",
  access_denied: "Data access denied — no analysis completed",
  connection_unavailable: "Data source unavailable — no analysis completed",
  query_failed: "Query failed — no analysis completed",
  general_explanation: "General explanation — no governed query executed",
  review_required: "Query completed — explanation pending review",
  not_executed: "No governed query executed",
};

export default function QueryOutcome({ status, events }: Props) {
  return (
    <div role="status" style={{ padding: "10px 12px", marginBottom: 10, border: "1px solid var(--line)", borderRadius: 8, fontSize: 12 }}>
      <strong>{labels[status || ""] || "Historical answer — execution status not recorded"}</strong>
      {!!events?.length && (
        <details style={{ marginTop: 6 }}>
          <summary>Recorded execution events</summary>
          <ul>{events.map((event, index) => <li key={index}>{event}</li>)}</ul>
        </details>
      )}
    </div>
  );
}
