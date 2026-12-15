from __future__ import annotations

from dataclasses import dataclass


@dataclass
class GovernedPipelineError(Exception):
    stage: str
    message: str
    status_code: int = 400
    retryable: bool = False

    def public(self, analysis_id: str) -> dict:
        return {
            "message": self.message,
            "analysis_id": analysis_id,
            "stage": self.stage,
            "retryable": self.retryable,
        }


def classify_runtime_error(exc: Exception) -> GovernedPipelineError:
    text = str(exc).lower()
    if "permission" in text or "not authorized" in text:
        return GovernedPipelineError("authorization", "You are not authorized to use the requested data.", 403)
    if "timeout" in text:
        return GovernedPipelineError("execution", "The data query timed out. Please retry or narrow the question.", 504, True)
    if "databricks" in text or "warehouse" in text:
        return GovernedPipelineError("execution", "The governed data source is temporarily unavailable.", 502, True)
    if "semantic" in text or "metadata" in text:
        return GovernedPipelineError("semantic_resolution", "The question could not be mapped safely to the governed semantic model.", 422)
    return GovernedPipelineError("runtime", "The analysis could not be completed.", 500, True)
