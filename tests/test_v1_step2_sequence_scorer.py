from backend.app.sequence_scorer import DEFAULT_WEIGHTS, load_weights, reset_weights, update_pairwise


def test_scorer_fallback_reset_and_pairwise_update(tmp_path):
    fallback = load_weights(tmp_path, "generic")
    assert fallback["weights"] == DEFAULT_WEIGHTS["weights"]
    assert fallback["updates_count"] == 0

    updated = update_pairwise(tmp_path, {"travel": 1.0}, {"travel": 0.0})
    assert updated["updates_count"] == 1
    assert load_weights(tmp_path)["updates_count"] == 1

    reset = reset_weights(tmp_path)
    assert reset == DEFAULT_WEIGHTS
    assert reset["weights"] == DEFAULT_WEIGHTS["weights"]
