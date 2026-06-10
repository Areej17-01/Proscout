def score_message_quality(message: str) -> dict[str, int | list[str]]:
    forbidden_phrases = [
        "i hope this email finds you well",
        "touching base",
        "i wanted to reach out",
    ]
    lowered = message.lower()
    violations = [phrase for phrase in forbidden_phrases if phrase in lowered]
    score = max(0, 100 - (len(violations) * 25))
    return {"score": score, "violations": violations}

