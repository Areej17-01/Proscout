def compare_persona_fields(predicted: dict, expected: dict) -> dict[str, float]:
    expected_keys = set(expected)
    if not expected_keys:
        return {"field_match_rate": 0.0}
    matches = sum(1 for key in expected_keys if predicted.get(key) == expected.get(key))
    return {"field_match_rate": matches / len(expected_keys)}

