from app.services.intent_context import extract_analytical_intent, build_follow_up_context


def test_extract_analytical_intent_for_comparison():
    intent = extract_analytical_intent(
        "Show the total claim amount in Maharashtra for the last three years and compare it with the previous period."
    )

    assert intent["intent"] == "comparison"
    assert intent["metric"] == "claim_amount"
    assert intent["aggregation"] == "sum"
    assert "Maharashtra" in str(intent["filters"]) or intent["filters"].get("state") == "Maharashtra"
    assert intent["time_range"] == "last_3_years"
    assert intent["comparison"] == "previous_period"
    assert intent["suggested_visualization"] in {"line", "bar"}


def test_build_follow_up_context_keeps_previous_metric_and_filters():
    ctx = build_follow_up_context(
        "Only Maharashtra.",
        {
            "active_metric": "claim_amount",
            "active_dimensions": ["state"],
            "active_filters": {"state": "All states"},
            "active_time_range": "2026",
            "last_visualization": "bar",
            "last_result_schema": ["state", "claim_amount"],
        },
    )

    assert ctx["active_metric"] == "claim_amount"
    assert ctx["active_dimensions"] == ["state"]
    assert ctx["active_filters"]["state"] == "Maharashtra"
    assert ctx["active_time_range"] == "2026"
    assert ctx["last_visualization"] == "bar"
