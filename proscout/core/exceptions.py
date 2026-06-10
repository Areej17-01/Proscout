class ProscoutError(Exception):
    """Base exception for application-specific failures."""


class IntegrationNotConfiguredError(ProscoutError):
    """Raised when an integration is used without required credentials."""


class AgentExecutionError(ProscoutError):
    """Raised when an agent cannot complete its assigned step."""

