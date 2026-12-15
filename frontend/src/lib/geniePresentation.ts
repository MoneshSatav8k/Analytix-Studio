import type { GenieResult } from "./api";
import { isNumeric } from "./visualizationEngine";

export function geniePresentation(result: GenieResult | null) {
  const queryConfirmed = result?.query_executed === true;
  const hasRows = Boolean(queryConfirmed && result?.columns.length && result.rows.length);
  const hasNumeric = Boolean(hasRows && result?.columns.some((_, index) => isNumeric(result.rows, index)));
  const outcome = !queryConfirmed ? "response_only" : result?.execution_status === "review_required" ? "review_required" : hasRows ? "query_completed" : "no_results";
  return { queryConfirmed, hasRows, hasNumeric, outcome };
}
