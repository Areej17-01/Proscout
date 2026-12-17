# Memory

Proscout uses a three-layer memory design:

- Redis for entity cache and TTL-backed enrichment reuse.
- Pinecone (cloud) or Qdrant (local) for semantic conversation memory across email and WhatsApp.
- PostgreSQL for structured outcomes, loss reports, and message performance.

Agents should use `MemoryManager` instead of talking to storage backends directly.

## Conversation memory setup (Pinecone or Qdrant)

PostgreSQL keeps every email, reply, note and outcome. The vector store is only a search index on top, so it can be deleted, swapped or rebuilt without losing anything. With no vector store set, search uses keywords.

Run `pip install -r requirements.txt`, choose one option in `.env`, then restart the app.

### Option 1: Pinecone (cloud)

```env
PINECONE_API_KEY=your key
```

Pinecone embeds the text on its side, so email, reply and note text is sent to it. The first indexing creates the index, which can take a minute or two.

### Option 2: embedded Qdrant (local, quickest)

```env
QDRANT_PATH=qdrant_data
```

Nothing else to install. Data is saved in that folder. Only one process can open it, so use option 3 for several app workers.

### Option 3: Qdrant in Docker (local)

```bash
docker compose up -d qdrant
```

```env
QDRANT_URL=http://localhost:6333
```

Browse the stored vectors at http://localhost:6333/dashboard.

### Option 4: Qdrant Cloud

```env
QDRANT_URL=https://your-cluster.cloud.qdrant.io:6333
QDRANT_API_KEY=your key
```

### When more than one is filled in

`MEMORY_STORE=pinecone` or `MEMORY_STORE=qdrant` decides. When it is blank, Pinecone is used if it has a key, otherwise Qdrant (`QDRANT_URL` before `QDRANT_PATH`).

### Then index what you already have

In the console, open Settings > Integrations, find the memory card and click **Index existing messages**. Do this again after switching options or models: it finds whatever the new store is missing and adds it.

### Embedding model with Qdrant

Text is embedded on your machine with FastEmbed. The first use downloads the model (about 70 MB) to `~/.cache/fastembed`; set `FASTEMBED_CACHE_PATH` to change that. Qdrant receives only vectors, ids and categories, never the text, names or email addresses.

The default, `BAAI/bge-small-en-v1.5`, is for English. For other languages:

```env
QDRANT_EMBED_MODEL=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
```

Each model gets its own collection, so you can switch back and forth. Models read only the first few hundred words of a long email.
