"""A completed conversation turn is not evidence that a data query ran."""
import re


def normalize_genie_result(result):
    result = dict(result)
    confirmed = result.get("query_executed") is True
    if not confirmed:
        # Some adapters put clarification prose in a synthetic one-cell table.
        # Without execution evidence those cells must not look like real data.
        result.update(query_executed=False, execution_status="response_only",
                      columns=[], rows=[], row_count=0)
    else:
        result["execution_status"] = "query_completed" if result.get("rows") else "no_results"
        result["row_count"] = len(result.get("rows") or [])
    return result


def has_numeric_result(result):
    if result.get("query_executed") is not True:
        return False
    for row in result.get("rows") or []:
        for value in row:
            if value is None or isinstance(value, bool):
                continue
            cleaned = re.sub(r"[$,%\s]", "", str(value))
            if re.fullmatch(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", cleaned):
                return True
    return False
