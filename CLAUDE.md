# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

Semantic book search engine: a FastAPI backend that embeds text with MiniLM (via `fastembed`/ONNX Runtime, no PyTorch) and stores/searches vectors in Qdrant, plus a minimal React (Vite) frontend with a single search box. Comments, docstrings, and CLI help text throughout the backend are written in Spanish.

## Running the stack

```
docker compose up --build
```

- Frontend: http://localhost:5173
- Backend: http://localhost:8000
- Qdrant: http://localhost:6333 (dashboard at `/dashboard`)

Both `frontend/` and `backend/` are bind-mounted into their containers, so code edits are picked up live (Vite HMR; `uvicorn --reload` for the backend). The exception is dependencies: `frontend/node_modules` lives in an anonymous volume and backend packages are baked into the image, so after changing `package.json` or `requirements.txt` rebuild with `docker compose up --build -V` (`-V` recreates the anonymous `node_modules` volume). There are no lint or test scripts configured in either service.

Qdrant data persists in the `qdrant_storage` named volume; the embedding model is cached in the `model_cache` volume so it isn't re-downloaded on every rebuild.

The offline data scripts below run outside Docker, in a host venv:

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install "qdrant-client[fastembed]==1.19.1"
```

GPU embedding (`--gpu` flag) needs a *separate* venv, since `onnxruntime` and `onnxruntime-gpu` conflict:

```bash
python3 -m venv .venv-gpu
source .venv-gpu/bin/activate
pip install "qdrant-client==1.19.1" fastembed-gpu "onnxruntime-gpu[cuda,cudnn]"
```

Typical data commands (run from the repo root with the stack, or at least `docker compose up -d qdrant`, running):

```bash
python backend/parse_amazon.py meta_Books.jsonl.gz amazon.jsonl     # filter/normalize the Amazon dump
python backend/index_books.py amazon.jsonl --limit 10000           # quick test: top 10k books by review count
python backend/index_books.py amazon.jsonl --recreate [--gpu]      # full (re)index
```

The offline scripts default to `QDRANT_HOST=localhost`, while `main.py` defaults to `qdrant` (the compose service name), so the same env var means different things depending on where the code runs.

## Backend architecture (`backend/`)

- `main.py` — the FastAPI app. On startup it loads the MiniLM embedding model, connects to Qdrant with retries, creates the `documentos_minilm` collection (384-dim, cosine distance) if missing, and ensures payload indexes exist on `genres` (keyword), `year` (integer), and `rating` (float) so filtered searches run fast. Exposes `POST /index` (embed + upsert one document), `POST /search` (embed query + `query_points`, optionally filtered by `genres`/`min_year`/`max_year`/`min_rating` via `build_filter`), `GET /genres` (facet query listing the genres present in the corpus, used by the frontend to populate the filter chips), and `GET /year-range` (oldest/newest plausible `year` in the corpus, via `scroll` with `order_by`, used to bound the frontend's year filter — capped to `[1000, today]` because a handful of records have a garbage year like 9999 from a mis-parsed Amazon seller field). `schemas.py` has the Pydantic request models (`DocumentItem`, `SearchQuery`).
- Configuration is via env vars: `QDRANT_HOST`, `QDRANT_PORT`, `MODEL_NAME`, `CORS_ORIGINS` (comma-separated).
- The collection name (`documentos_minilm`) and vector size (384) are duplicated between `main.py` and `index_books.py` and must stay in sync — there's no shared constants module between the live API and the offline scripts.

### Bulk data pipeline (offline scripts, not part of the running API)

`index_books.py` embeds a `books.jsonl` file in batches with the same MiniLM model `main.py` uses and upserts straight into Qdrant via the client (not the HTTP API, for speed). Point IDs are a UUIDv5 derived from each book's `id` field, so either source pipeline below works. Other key behaviors:
- Embedding text (`embedding_text`) is `"{title}. Genre: {genres}. {description}"`, truncated to 1000 chars (`MAX_EMBED_CHARS`) since MiniLM only reads ~256 tokens.
- Books are read in chunks of 5000 and sorted by text length before embedding so batches pad less and run faster.
- Qdrant's HNSW indexing threshold is disabled (`indexing_threshold=0`) during the bulk load and restored at the end, since building the index incrementally while loading millions of points is slow.
- Supports `--skip`/`--limit` to resume an interrupted run, `--recreate` to drop and rebuild the collection, and `--gpu` to embed with CUDA (needs the separate GPU venv above).
- The full book payload (title, authors, genres, year, isbn13, rating, rating_count, cover_url, etc.) is stored on the point and is what the frontend renders — see `App.jsx` below.

There are two ways to produce the `books.jsonl` that `index_books.py` reads:

**Amazon Reviews 2023 (current/primary source — see `README.md`)**
1. **`parse_amazon.py`** — streams `meta_Books.jsonl.gz` from the [Amazon Reviews 2023](https://amazon-reviews-2023.github.io/) dataset (gzip, no need to decompress). Keeps English books with a synopsis, at least `--min-ratings` reviews (default 10), and outside a fixed set of non-fiction/technical categories. Strips marketing boilerplate out of synopses (review pull-quotes, "#1 NEW YORK TIMES BESTSELLER", calls to buy, etc.) and merges multiple Amazon editions of the same book (matched by normalized title + author) into one record, preferring the non-derived (not audio/comic/abridged) edition with the most reviews. Output is sorted by review count, with `id` set to the Amazon `parent_asin`.
2. `index_books.py amazon.jsonl --recreate` (optionally `--gpu`).

**Open Library (legacy/alternate source)**
1. **`parse_dump.py`** — streams Open Library's `ol_dump_works_*.txt` (tab-separated: `type key revision last_modified json`), keeps only works with a usable description, cleans markdown link cruft out of it, and writes one JSON object per line. `id` is the OL work key (`OL1000755W`).
2. **`filter_books.py`** (optional) — filters that `books.jsonl` down to books whose description is under a max length, for a smaller/faster dataset.
3. `index_books.py books.jsonl`.

Other scripts:
- **`bench_embeddings.py`** — measures embeddings/sec for different providers/batch sizes on the current machine (no Qdrant needed), used to pick `--batch-size`/`--gpu` for `index_books.py`. Imports `MODEL_NAME`/`embedding_text` from `index_books.py`.
- **`eval_reviews.py`** — offline evaluation of search quality (known-item search). `build` samples random books from the collection (Qdrant random `SampleQuery`), picks each one's most-helpful review from Amazon's `Books.jsonl.gz` reviews dump, masks title/author names, and writes a queries JSONL; optional `bm25-index` scrolls every book out of Qdrant, tokenizes the same `embedding_text` with `bm25s` (+ `PyStemmer`, extra pip deps not needed by the API) and saves a lexical baseline index to disk; optional `paraphrase` takes the same books and asks an LLM to turn each synopsis into a vague, proper-noun-free query, written to a second queries JSONL with the same schema — by default a local model through Ollama's HTTP API (`qwen2.5:7b`, writes incrementally and resumes by skipping ASINs already in the output), or with `--provider claude` the Anthropic Message Batches API (`claude-opus-5-5`, effort low; needs `pip install anthropic` and credentials, resumable with `--batch-id`); `run` takes one or more queries files, embeds each query, searches Qdrant directly, and reports Recall@k, MRR, nDCG@10 (overall, by `rating_count` bucket, and by word-overlap bucket — the share of the query's stemmed content words that appear verbatim in the book's indexed text, a proxy for how "vague" the query is) per file — with `--bm25-index` it also evaluates BM25 and a hybrid (Reciprocal Rank Fusion of both rankings) side by side. This is the only place the project calls an LLM. Split into steps so different variants are compared on the same query set. Imports `COLLECTION_NAME`/`MODEL_NAME`/`MAX_EMBED_CHARS` from `index_books.py`.
- **`seed_books.py`** — indexes ~50 hardcoded example books through the live `/index` HTTP endpoint (not the bulk Qdrant path), useful for a quick demo dataset without downloading either dump. Run with `docker compose exec backend python seed_books.py` or `python backend/seed_books.py <api_url>`.

Indexing the full Amazon corpus takes a while even with GPU, so instead of every teammate re-running the pipeline, whoever already indexed it can export a Qdrant collection snapshot (`POST /collections/documentos_minilm/snapshots`, then download it) and everyone else restores it directly (`POST .../snapshots/upload`, which creates the collection if it doesn't exist) — no Python/venv needed on their end. Exact commands are in `README.md` ("Usar un snapshot ya indexado"). The snapshot file itself is multi-GB and is never committed to the repo.

## Frontend architecture (`frontend/`)

Single-component app (`src/App.jsx`): on mount it fetches `${VITE_API_URL}/genres` (to render genre filter chips) and `${VITE_API_URL}/year-range` (to bound the year filter inputs to years actually present in the corpus). The search form posts `{ query, limit, genres?, min_year?, max_year?, min_rating? }` to `${VITE_API_URL}/search` (the optional fields are only included when the user set that filter) and renders the returned hits — title, authors, year, rating (★, from `metadata.rating`), rating count, genres, and cover image from `metadata` (populated by whichever bulk pipeline indexed the data), description from `text`, and cosine score. `VITE_API_URL` is injected via docker-compose env and falls back to `http://localhost:8000`. No router, no state management library, no component library — keep additions consistent with that minimalism unless asked to expand scope.
