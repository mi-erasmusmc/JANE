Journal / Author Name Estimator (JANE)
======================================

This repository contains the source code for [JANE](http://jane.biosemantics.org/).
Paste the text of an abstract (or any biomedical text) and JANE finds the journals
most likely to publish it, the authors who write about it, and similar articles.

This is the **modernized** stack: Python 3.12 + [FastAPI](https://fastapi.tiangolo.com/) +
[Tantivy](https://github.com/quickwit-oss/tantivy-py) (an embeddable, Lucene-like search
engine). It replaces the legacy PHP + Java/SOAP + Lucene 3 implementation. Two functional
changes versus the legacy app: **Article Influence has been removed**, and an **MCP endpoint**
(for AI assistants) has been added. The legacy sources are kept under `legacy/` for reference.

See `MODERNIZATION_PLAN.md` for the design rationale and `IMPLEMENTATION_NOTES.md` for the
exact constants and algorithms.


Architecture
============

JANE runs on two kinds of machine, backed by one shared library:

- **`jane_core`** (shared) — the analyzer, Tantivy schema, MoreLikeThis term extractor,
  `SearchService`, and response models. Used by both the indexer and the server.
- **`jane_indexer`** (heavy box) — the `jane-index` command. Reads `PubMed.sqlite` plus
  freshly downloaded journal metadata, applies inclusion rules, and builds a **portable
  Tantivy index directory**. Optionally tars it (`jane-index.tar`) and uploads it via SFTP.
- **`jane_server`** (lightweight box) — a FastAPI app that opens a local copy of the index
  and serves three faces over the same port: a **web UI**, a **REST API**, and an **MCP
  endpoint**. It runs as a single Uvicorn worker, typically in a Docker container.

The index is a plain directory, so building (expensive, monthly) and serving (cheap, always
on) are fully decoupled: the heavy box builds and uploads `jane-index.tar`; a deploy (webhook) unpacks it on the
lightweight box and restarts the container.


Repository layout
==================

```
packages/
  jane_core/      # shared search library
  jane_indexer/   # `jane-index` CLI (build the index)
  jane_server/    # FastAPI web UI + REST + MCP
Dockerfile        # container image for the server
.env.example      # example settings (server and indexer upload)
tests/parity/     # legacy-vs-modern parity harness (cutover gate)
legacy/           # original PHP/Java sources (reference only)
MODERNIZATION_PLAN.md
IMPLEMENTATION_NOTES.md
```

This is a [`uv`](https://docs.astral.sh/uv/) workspace: the three packages live under
`packages/*` and each declares its own dependencies, so a lightweight server can install only
what it needs (`uv sync --package jane-server`) without pulling in the heavy indexer stack.


Prerequisites
=============

- **Python 3.12+**
- **[uv](https://docs.astral.sh/uv/)** — install with `curl -LsSf https://astral.sh/uv/install.sh | sh`
- For building a full index: a **`PubMed.sqlite`** database (see Step 1) and outbound internet
  access to download journal metadata.
- For production deploy: SFTP credentials for the index upload, and Docker on the server.


Quick start (local, end to end)
===============================

This builds a small index from a `PubMed.sqlite` in the repo root and runs the server locally.

```bash
# 1. Install the toolchain and all workspace dependencies.
uv sync

# 2. Build a small index (first 50k rows is plenty to try it out).
#    --offline skips the metadata downloads (journals are marked not-OA / not-indexed).
uv run jane-index --sqlite PubMed.sqlite --out ./index --limit 50000 --offline

# 3. Run the server against that index.
JANE_INDEX_PATH=./index \
  uv run python -m jane_server   # host/port from JANE_HOST / JANE_PORT (default 127.0.0.1:8000)

# 4. In another terminal, try the REST API:
curl -s localhost:8000/api/suggest_journals \
  -H 'content-type: application/json' \
  -d '{"text":"We measured left ventricular ejection fraction after myocardial infarction."}' | head

# ...and open the web UI at http://localhost:8000/
```

For a real deployment, use the full dataset (drop `--limit`) and download real metadata (drop
`--offline`).


Detailed instructions
=====================

Step 1 — Obtain the PubMed data (`PubMed.sqlite`)
-------------------------------------------------

The indexer reads a single SQLite database with one table, `pubmed_articles`. The database is
produced by [PubMedToSqlite](https://github.com/schuemie/PubMedToSqlite):

```sql
CREATE TABLE pubmed_articles (
    pmid INTEGER PRIMARY KEY,
    title TEXT, abstract TEXT,
    publication_date INTEGER,          -- Python date.toordinal() value
    mesh_terms TEXT, keywords TEXT, chemicals TEXT,
    authors TEXT, affiliations TEXT,   -- newline-separated, aligned by position
    journal_name TEXT, journal_abbr TEXT, journal_medline_abbr TEXT,
    issn TEXT, issn_linking TEXT,
    year INTEGER, volume TEXT, issue TEXT, pagination TEXT,
    publication_types TEXT,            -- separated list
    language TEXT, file_number INTEGER
);
```

To produce it:

1. Run the companion project
   [PubMedToSqlite](https://github.com/schuemie/PubMedToSqlite) to download the XML files, parse them, and load them 
   into the SQLite database.
2Place the resulting file at the repo root as `PubMed.sqlite` for local testing, or on the
   indexing box at the path given by `JANE_SQLITE` (see Step 3).

> The file is large (tens of GB) and is git-ignored. Full aggregation over it is slow — use
> `--limit` when experimenting.


Step 2 — Install the toolchain
------------------------------

```bash
uv sync                          # everything (local dev)
uv sync --package jane-indexer   # heavy box only
uv sync --package jane-server    # lightweight box only
```

`uv` creates `.venv/` and installs the workspace packages in editable mode. All commands below
are run via `uv run` (which uses that venv) — no manual activation needed.


Step 3 — Build the index (`jane-index`)
---------------------------------------

The `jane-index` command runs the full build pipeline:

1. Compute journal sets from the SQLite file. A journal is **included** only if it has
   **>= 20 papers** in the last **10 years**; a journal is flagged **recent** if it published
   at least one paper in the last year. Only citations with a non-empty abstract, a journal
   name, and an allowed publication type are indexed. Preprints (publication type `Preprint`)
   are indexed but flagged, so they are used for author and similar-paper searches but not
   for journal suggestions.
2. Download journal metadata (unless `--offline`). Every source is a single bulk-file
   download — no API keys, no paged API calls:
   - **Open access** ISSNs from [DOAJ](https://doaj.org/csv)
   - **PMC embargo months** from the [PMC journal list](https://cdn.ncbi.nlm.nih.gov/pmc/home/jlist.csv)
   - **MEDLINE-indexed** ISSNs from NLM's [`J_Medline.txt`](https://ftp.ncbi.nlm.nih.gov/pubmed/J_Medline.txt) journal list
   - **2-year mean citedness** from the [OpenAlex snapshot](https://help.openalex.org/tutorials/download-the-snapshot/) `sources` entity, linked by ISSN (preferred) or ISSN-L; if several sources share an ISSN, the one with the most works wins
3. Build the Tantivy index directory.
4. Optionally tar the index as `jane-index.tar`, upload it via SFTP, and call the deploy webhook.

```bash
# Full build with live metadata downloads:
uv run jane-index --sqlite PubMed.sqlite --out index-$(date +%Y-%m)

# Build, tar, and upload jane-index.tar via SFTP (JANE_SFTP_* env vars) in one shot:
uv run jane-index --sqlite /var/jane/PubMed.sqlite --out /var/jane/index --upload
```

Flags (all have `JANE_*` env-var equivalents):

| Flag | Env var | Default | Purpose |
|------|---------|---------|---------|
| `--sqlite` | `JANE_SQLITE` | `PubMed.sqlite` | Input database path |
| `--out` | `JANE_INDEX_OUT` | `index` | Output index directory |
| `--upload` | — | off | Tar the index and upload `jane-index.tar` via SFTP |
| `--offline` | — | off | Skip metadata downloads (everything not-OA / not-indexed / no citedness) |
| `--limit` | — | *(none)* | Cap rows read — for testing only |
| `--heap` | — | `1_000_000_000` | Tantivy writer heap (bytes) |
| `--threads` | — | `1` | Tantivy writer threads |

The metadata downloads need outbound HTTPS to `doaj.org`, `cdn.ncbi.nlm.nih.gov`,
`ftp.ncbi.nlm.nih.gov`, and `openalex.s3.amazonaws.com`. No NCBI account or API key is required.


Step 4 — Run the server
-----------------------

The server opens the index at `JANE_INDEX_PATH` and serves the web UI, REST API, and MCP
endpoint on one port (`JANE_PORT`, default 8000; settings may also live in a `.env` file, see `.env.example`).

```bash
# Development (one worker, index at ./index):
JANE_INDEX_PATH=./index \
  uv run python -m jane_server   # host/port from JANE_HOST / JANE_PORT (default 127.0.0.1:8000)

# Production: the Dockerfile at the repo root runs the same command with a single worker,
# reading all settings from environment variables.
```

Faces exposed:

- **Web UI** — `GET /` (plus `POST /suggestions`, `/email`, `/export`, `GET /faq`)
- **REST API** — under `/api` (see Step 5)
- **MCP** — Streamable HTTP at `/mcp` (see Step 6)
- **Static assets** — `/static`

Static files are served by the app at `/static`.

### Keyword (structured) search

The default search treats your input as free text and finds similar documents
(MoreLikeThis). The web UI also offers the legacy **keyword search** mode: open
`http://localhost:8000/?structured=true` (or click the *"search using keywords"* link
under the input box). This swaps the textarea for a single-line query box that is parsed
as a boolean query against the article text, supporting:

- `AND`, `OR`, `NOT` operators (uppercase); `OR` is the default between bare terms
- grouping with parentheses
- `"quoted phrases"` for exact adjacent-word matches

Example: `(malaria OR tuberculosis) AND "vaccine development"`

> **Quoted phrases require a positions-enabled index.** The `text` field is now indexed
> with token positions (`index_option="position"`). An index built with an older JANE
> release stores only term frequencies, so phrase queries return no results (boolean term
> queries still work, and nothing crashes). Rebuild the index with `uv run jane-index`
> (Step 3) to enable phrases in production.

### Feature-usage metrics

To track how often each feature is used, the server emits one structured line per request
on the `jane.metrics` logger — with **no raw query text**:

```
2026-10-30 11:41:32,869 endpoint=suggest_journals status=ok results=33 latency_ms=38.0
```

The `endpoint` field distinguishes every surface:

- **Web UI** — `web_journals`, `web_authors`, `web_similar`, `web_email`
- **REST API** — `suggest_journals`, `suggest_authors`, `similar_papers`, `author_emails`
- **MCP** — `mcp_suggest_journals`, `mcp_suggest_authors`, `mcp_find_similar_papers`,
  `mcp_find_author_emails`

These lines go to the console and, when `JANE_LOG_DIR` is set, to `jane.log` in that directory
(rotating, 10 MB × 5 backups) together with the rest of the application log:

```bash
JANE_INDEX_PATH=./index JANE_LOG_DIR=./logs \
  uv run python -m jane_server
```

Tally usage per feature with a one-liner, e.g.:

```bash
grep -o 'endpoint=[a-z_]*' logs/jane.log | sort | uniq -c | sort -rn
```

Because each line is timestamped, you can also restrict a count to a date range with
`grep '^2026-10-30' logs/jane.log` (or `awk` on the timestamp) before aggregating.

Step 5 — Use the REST API
-------------------------

All endpoints accept JSON. A `filter` object is optional and may constrain `language`,
`types` (publication types), `openaccess`, `medlineindexed`, `nihpa`, `pmcmonths`, and `recent`.

```bash
# Suggest journals:
curl -s localhost:8000/api/suggest_journals -H 'content-type: application/json' -d '{
  "text": "We measured left ventricular ejection fraction after myocardial infarction.",
  "filter": {"openaccess": true}
}'

# Suggest authors:
curl -s localhost:8000/api/suggest_authors -H 'content-type: application/json' \
  -d '{"text": "CRISPR-Cas9 genome editing in zebrafish embryos"}'

# Find similar papers (MoreLikeThis), paginated; `count` is capped at 200:
curl -s localhost:8000/api/similar_papers -H 'content-type: application/json' \
  -d '{"text": "deep learning for retinal image segmentation", "count": 20, "offset": 0}'
```

`suggest_journals` returns a ranked list of `{name, score, openaccess, medlineindexed,
pmcmonths, issn, journalabbr, papers[]}`; `suggest_authors` returns `{name, score, papers[]}`;
`similar_papers` returns `{pmid, title, authors[], journal, year, score}`.

All three accept an optional `"structured": true` flag to run a **keyword (boolean) query**
instead of MoreLikeThis — same syntax as the web keyword mode (`AND`/`OR`/`NOT`, parentheses,
`"phrases"`); e.g. `{"text": "(malaria OR tuberculosis) AND \"vaccine development\"",
"structured": true}`.

**Author emails** require co-authors for disambiguation (without co-authors no results are
returned); the endpoint is open:

```bash
curl -s localhost:8000/api/author_emails -H 'content-type: application/json' \
  -d '{"author": "Smith J", "coauthors": ["Jones A", "Lee K"]}'
```


Step 6 — Use the MCP endpoint
-----------------------------

The MCP server (Streamable HTTP) is mounted at `/mcp` and exposes four tools:
`suggest_journals`, `suggest_authors`, `find_similar_papers`, and `find_author_emails`
(all open; the email tool still requires co-authors for disambiguation). Requests are
throttled in the app by a concurrency cap (`JANE_MCP_MAX_CONCURRENCY`) and a text length
limit (`JANE_MCP_MAX_ABSTRACT_CHARS`); per-IP rate limiting is done by the reverse proxy.

Point any MCP client at `http://<host>:8000/mcp`. Example with the Python MCP SDK:

```python
import asyncio
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

async def main():
    async with streamable_http_client("http://localhost:8000/mcp") as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            await session.initialize()
            tools = await session.list_tools()
            print([t.name for t in tools.tools])
            result = await session.call_tool(
                "suggest_journals",
                {"text": "left ventricular ejection fraction after myocardial infarction"},
            )
            print(result.structured_content)

asyncio.run(main())
```


Step 7 — Run the tests and linters
----------------------------------

```bash
uv run pytest                      # full suite across all packages + the parity harness
uv run ruff check packages tests   # lint
uv run ruff format packages tests  # auto-format
```


Step 8 — Parity harness (cutover gate)
--------------------------------------

Before switching production from the legacy app to this one, the harness in `tests/parity/`
compares modern results against recorded legacy baselines (rank overlap and true-journal
recall). Baselines live in `tests/parity/baselines/*.json`.

```bash
uv run python tests/parity/harness.py --baselines tests/parity/baselines --index ./index
```

It exits non-zero if the rank-overlap median or recall falls below the configured gate.


Step 9 — Production deployment
------------------------------

The server runs as a single Uvicorn worker in a Docker container (the `Dockerfile` at the repo
root); Apache on the server terminates HTTPS and applies the per-IP rate limit.

**Heavy box (indexing), monthly:**

1. `uv sync --package jane-indexer`.
2. Set `JANE_SQLITE`, `JANE_INDEX_OUT` and the `JANE_SFTP_*` settings (see `.env.example`;
   SFTP is used instead of cloud credentials).
3. Schedule `uv run jane-index --upload` monthly (e.g. with cron). It builds the index, uploads
   `jane-index.tar` (always the same name; the receiving bucket is versioned), and, if
   `JANE_DEPLOY_WEBHOOK_URL` is set, calls the deploy webhook and prints its response.

**Lightweight box (serving):**

1. Build the image from the `Dockerfile` and run it with the `JANE_*` settings from
   `.env.example` as its environment, mounting the index at `JANE_INDEX_PATH` and a writable directory at `JANE_LOG_DIR`.
2. A deploy unpacks `jane-index.tar` into the index directory and restarts the container
   (seconds); there is no reload endpoint or symlink swap.


Configuration reference
=======================

Server (`jane_server`, `JANE_` prefix, read from the environment or a `.env` file in the working directory, see `.env.example`):

| Variable | Default | Purpose |
|----------|---------|---------|
| `JANE_INDEX_PATH` | `/data/index` | Directory holding the unpacked Tantivy index |
| `JANE_LOG_DIR` | *(empty)* | If set, the application log (`jane.log`, rotating) is written here as well as to the console |
| `JANE_HOST` / `JANE_PORT` | `127.0.0.1` / `8000` | Bind address/port used by `python -m jane_server` (the Docker image sets host `0.0.0.0`) |
| `JANE_MCP_MAX_CONCURRENCY` | `4` | Max MCP tool calls running at once; others get a "server busy" error |
| `JANE_MCP_MAX_ABSTRACT_CHARS` | `10000` | Max length of pasted text accepted by MCP tools |

Indexer upload settings (`jane-index --upload`): `JANE_SFTP_HOST`, `JANE_SFTP_PORT` (22),
`JANE_SFTP_USER`, `JANE_SFTP_PASSWORD` and/or `JANE_SFTP_KEY_FILE`, `JANE_SFTP_REMOTE_DIR` (`.`),
and optionally `JANE_DEPLOY_WEBHOOK_URL`.

Indexer environment variables are listed in the Step 3 table.


License
=======
JANE is licensed under Apache License 2.0.
