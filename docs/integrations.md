# Integrations

Adapters live in `proscout/integrations`. Keep each adapter narrow and explicit:

- Validate configuration at the boundary.
- Return normalized dictionaries or Pydantic models.
- Avoid leaking vendor-specific payloads into agents.
- Prefer webhook handlers for inbound events.

