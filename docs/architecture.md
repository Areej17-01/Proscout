# Architecture

Proscout is organized around specialized agents connected by an A2A message bus. The FastAPI app receives webhooks and management requests, Celery workers run background tasks, and LangGraph will coordinate stateful pipeline execution.

Core runtime layers:

- API: webhook handlers and campaign/lead endpoints.
- Agents: one responsibility per agent.
- Orchestrator: graph, routing, scheduling, approval, and A2A messaging.
- Memory: Redis entity cache, Pinecone or Qdrant conversation memory, PostgreSQL pattern store.
- Integrations: external service adapters with narrow interfaces.

