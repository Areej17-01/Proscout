# Memory

Proscout uses a three-layer memory design:

- Redis for entity cache and TTL-backed enrichment reuse.
- Pinecone for semantic conversation memory across email and WhatsApp.
- PostgreSQL for structured outcomes, loss reports, and message performance.

Agents should use `MemoryManager` instead of talking to storage backends directly.

