# Phase 3: Thread Export (analysis -> JSONL)

## Overview
Phase 3 reads the Phase 2 SQLite database (default: `data/processing.db`), computes per-thread structural and lexical features, optionally extracts named entities with spaCy, and writes an "LLM-ready" JSONL file (one thread object per line). The export intentionally contains raw component metrics (no normalized composite ranking) and a month-level summary attached to each thread record.

## Key features
- LLM-ready JSONL export containing per-thread metrics, top keywords, and optional entities
- Conservative mailing-list command detection and plain-text snippets for the first message
- Tokenization + TF-IDF style scoring across threads in the same month
- Validation utility to check exported JSONL against the Phase 3 schema

## Quick usage

1) Export threads for a month/list (default DB path and output location):

```powershell
python phase3/export_threads.py --month 2025-08 --list debian-devel
```

This writes to `data/exports/{month}-{list}.jsonl` by default (e.g. `data/exports/2025-08-debian-devel.jsonl`).

2) Specify a custom output file and DB path:

```powershell
python phase3/export_threads.py --month 2025-08 --list debian-devel --output data/custom_export.jsonl --db-path data/processing.db
```

3) Tune token/entity extraction counts:

```powershell
python phase3/export_threads.py --month 2025-08 --list debian-devel --top-tokens 15 --top-entities 15
```

4) Validate an export (one or more JSONL files). Note: `validate_export.py` accepts glob patterns (PowerShell may require quotes):

```powershell
python phase3/validate_export.py "data/exports/2025-08-debian-devel.jsonl"
python phase3/validate_export.py "data/exports/*.jsonl"
```

## Scripts in this directory
- `phase3/export_threads.py` — main exporter; CLI flags: `--month`, `--list`, `--output`, `--top-tokens`, `--top-entities`, `--db-path`.
- `phase3/validate_export.py` — validate JSONL files against Phase 3 schema; CLI: pass file paths or glob patterns.
- `phase3/tests/test_export_threads.py` — unit and integration tests for exporter functions and schema.

## Output format (high level)

Each exported line is a JSON object with keys such as:

- `thread_id`, `root_message_id`, `subject`, `list_name`, `month`, `months_active`
- `extraction_timestamp` (ISO)
- `metrics` — message_count, unique_participants, max_depth, span_days (month & total variants)
- `raw_scores` — component raw scores: `size_score`, `participants_score`, `depth_score`, `span_score`, `keyword_score`
- `top_keywords` — list of `{token, score, tf, idf}`
- `top_entities` — list of `{entity_text, type, count}` (empty if spaCy not available)
- `plain_text_snippets` — visible lines from the first message (conservative)
- `message_flags` — e.g. detected mailing-list commands
- `full_thread_message_ids`, `message_map` — mapping message_id → metadata
- `month_summary` — same object attached to each thread, containing month-level aggregates

The exact schema is validated by `phase3/validate_export.py` and exercised by unit tests in `phase3/tests/`.

## Dependencies

- Required at runtime: Python 3.11+ and packages listed in project `requirements.txt` (this repo pins common deps). The exporter will run without spaCy but entity extraction will be skipped.
- Optional: spaCy + English model (default `en_core_web_md`) for better entity extraction. If the model is missing, the exporter falls back and continues.

Install extras (recommended):

```powershell
python -m pip install -r requirements.txt
# Optional: install spaCy model
python -m spacy download en_core_web_md
```

## Running tests

Unit tests for Phase 3 live in `phase3/tests/test_export_threads.py`. You can run them with pytest from the repository root:

```powershell
python -m pytest -q phase3/tests/test_export_threads.py
```

Some tests require the code to be importable as a module from the `phase3` scripts path; the test file includes a fallback path manipulation. The smoke tests also check for a real `data/processing.db` and will be skipped if the DB is not present.

## Small notes / gotchas

- The exporter expects the Phase 2 DB to contain `messages`, `threads`, and `thread_messages` tables with certain columns (see tests for a simplified schema). If you rebuilt Phase 2 with a different schema, exports may fail.
- Tokenization is conservative and removes quoted lines and obvious code blocks before TF-IDF. This is configurable via constants in `export_threads.py`.
- Output JSONL files can be large for busy months; ensure disk space in `data/exports/`.
