from dataclasses import dataclass


@dataclass(frozen=True)
class ApprovalDecision:
    approved: bool
    reason: str = "auto-approved"


class ApprovalPolicy:
    def __init__(self, require_human_approval: bool = False) -> None:
        self.require_human_approval = require_human_approval

    def evaluate(self, payload: dict) -> ApprovalDecision:
        if self.require_human_approval:
            return ApprovalDecision(approved=False, reason="human approval required")
        return ApprovalDecision(approved=True)

