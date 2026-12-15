import { useEffect, useState } from "react";
import { ApiError, fetchMyReviews, type MyReview } from "../lib/api";

const statusLabels = { pending: "Waiting for review", hold: "On hold", approved: "Approved", rejected: "Rejected" };

export function MyReviewList({ reviews }: { reviews: MyReview[] }) {
  if (!reviews.length) return <p>No review requests to show.</p>;
  return <div>{reviews.map(review => <article key={review.id} style={{ border: "1px solid var(--line)", borderRadius: 8, padding: 14, marginBottom: 12 }}>
    <strong>{statusLabels[review.status]}</strong>
    <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{review.question}</p>
    <small>Submitted: {new Date(review.created_at).toLocaleString()}</small>
    {review.reviewed_at && <div><small>Last reviewed: {new Date(review.reviewed_at).toLocaleString()}</small></div>}
    {review.decision_note && <p><strong>Reviewer note:</strong> {review.decision_note}</p>}
  </article>)}</div>;
}

export default function MyGovernance({ token, onSessionExpired }: { token: string; onSessionExpired?: () => void }) {
  const [reviews, setReviews] = useState<MyReview[] | null>(null);
  const [status, setStatus] = useState("");
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    setReviews(null); setError("");
    fetchMyReviews(token, status).then(rows => { if (active) setReviews(rows); }).catch(e => {
      if (!active) return;
      if (e instanceof ApiError && e.status === 401) onSessionExpired?.();
      setError(e instanceof Error ? e.message : "Could not load your reviews.");
    });
    return () => { active = false; };
  }, [token, status, revision, onSessionExpired]);
  return <section>
    <p>You can see your own requests here. A reviewer records the decision; approval does not automatically run a query or change your data access.</p>
    <label htmlFor="my-review-status">Show </label>
    <select id="my-review-status" value={status} onChange={e => setStatus(e.target.value)}>
      <option value="">All my requests</option>
      {Object.entries(statusLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
    </select>
    <button style={{ marginLeft: 8 }} onClick={() => setRevision(v => v + 1)}>Refresh</button>
    {error ? <p role="alert">{error}</p> : reviews ? <MyReviewList reviews={reviews} /> : <p role="status">Loading your requests…</p>}
  </section>;
}
