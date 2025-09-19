# Phase 4: Feature Derivation and Candidate Selection

## Overview
Phase 4 consumes the Phase 3 JSONL export and derives higher-order semantic features, applies a deterministic pre-ranking, and emits a candidates JSONL for Phase 5. The implementation in `compute_thread_features.py` is an MVP with transparent heuristics and diagnostic rejects output.

## What this code actually does (short)
- Loads `data/exports/{month}-{list}.jsonl` (Phase 3 export).
- Computes derived features (engagement, novelty, governance/decision flags, Microsoft relevance, package-related flag, contentiousness, continuity, importance).
- Computes a composite pre-rank score using weighted components + bonuses and assigns tiers A/B/C by rank position.
- Emits `data/derived/{month}-{list}-candidates.jsonl` (candidates) and, by default, `data/derived/{month}-{list}-rejects.jsonl` (diagnostics).

## Prerequisites
- Python packages (see top-level `requirements.txt`): at minimum `PyYAML`, `requests`, and `sqlite-utils` are used elsewhere in the project. `compute_thread_features.py` additionally uses `yaml` and `requests` (indirectly via `package_validator.py`).
- Optional: a spaCy model is not required for this Phase 4 script, because it consumes Phase 3 outputs which already include `top_keywords` and `top_entities`. However, Phase 3 may use spaCy for entity extraction.
- Network access is required if the `package_validator` needs to refresh its Debian package list cache (first run or cache older than 7 days).

## CLI usage

Example:

    python phase4/compute_thread_features.py --month 2025-08 --list debian-devel

Common flags (as implemented):

- `--month YYYY-MM` (required)
- `--list NAME` (required)
- `--prior-month YYYY-MM` (optional) – used to compute novelty by comparing tokens to the prior month export
- `--output PATH` (optional) – default: `data/derived/{month}-{list}-candidates.jsonl`
- `--rejects-out PATH` (optional) – default: `data/derived/{month}-{list}-rejects.jsonl`
- `--rejects-disable` (optional) – if present, rejects file is not written (default is to write rejects)
- `--rejects-verbose` (optional) – include compact Phase 3 snippets in the rejects records
- `--dry-run` (optional) – load and validate inputs, then exit
- `--verbose` / `-v` – enable debug logging

Note: The script will create output directories under `data/derived/` as needed.

## Scoring & selection (actual implementation details)

The code implements a base weighted score and per-feature bonuses. The implemented formula in `compute_thread_features.py` is:

    base_score = 0.35 * importance_norm + 0.20 * engagement_norm + 0.20 * novelty_norm
    bonus_sum = (0.25 if governance_flag else 0) + (0.30 if decision_flag else 0)
                + (0.15 if ms_relevance_score >= 0.5 else 0) + (0.12 if contentious_flag else 0)
                + (0.10 if package_thread_flag else 0) + (0.08 if continuity_flag else 0)
    pre_rank_score = base_score + bonus_sum

The script uses min-max normalization for importance/engagement/novelty. If a score list is empty or constant, that component is set to 0.5 for all entries to avoid divide-by-zero.

Tier assignment follows fixed rank position cutoffs (after sorting by pre-rank score):

- Ranks 0–59   => Tier A
- Ranks 60–179 => Tier B
- Ranks 180+   => Tier C

Additionally, governance/decision threads are guaranteed not to be below Tier B (the code forces them to A if rank < 60, otherwise B).

## Inclusion rules (what becomes a candidate)

The script includes a thread as a candidate if any of the implemented conditions are true (liberal inclusion):

- importance_score >= 70th-percentile (P70 computed from importance_scores list in-process)
- governance_flag is true
- ms_relevance_score >= 0.5
- package_thread_flag is true
- novelty_score >= 3 (note: this is a hard-coded numeric threshold in the implementation)
- contentious_flag is true

If none of these criteria are met the thread is emitted to the rejects JSONL with a `failed_checks` array describing why it was rejected.

## Rejects file

- By default rejects are written. Use `--rejects-disable` to opt-out.
- `--rejects-out` can override the path.
- `--rejects-verbose` will include compact `phase3_thread_data` (top keywords/entities) in the reject record.

Reject records include a `failed_checks` array with machine-friendly codes matching what the code populates (for example: `importance_below_p70`, `no_governance_or_decision`, `ms_irrelevant`, `package_not_flagged`, `novelty_below_threshold`, `not_contentious`, `min_messages`, `mailing_list_command`, `other`).

## Outputs (files produced)

- Candidates: `data/derived/{month}-{list}-candidates.jsonl` — one JSON object per line following the schema below.
- Rejects (diagnostic): `data/derived/{month}-{list}-rejects.jsonl` — one JSON object per line when enabled.

Candidate record schema (core fields):

```json
{
  "thread_id": "<string>",
  "month": "YYYY-MM",
  "root_subject": "<string>",
  "root_url": "<string>",
  "metrics": { /* Phase 3 pass-through */ },
  "features": { /* derived features */ },
  "pre_rank": { "pre_rank_score": <float>, "tier": "A|B|C", "component_scores": { ... } },
  "novelty_terms": [ ... ],
  "inclusion_reason": "comma,separated,reasons",
  "phase3_thread_data": { /* compact Phase 3 pass-through fields */ }
}
```

## Implementation notes / caveats

- Novelty: the implementation computes a novelty score as the count of high-IDF tokens that are not present in the prior month (if provided). The script currently treats novelty >= 3 as a hard inclusion threshold. Question: should novelty be percentile-based or configurable?
- Package validation: `package_validator.py` will download Debian package index files on first run (or when cache is >7 days old). This requires network access and can fail; the README now documents this behavior. Question: do you prefer an "offline-only" mode or an explicit `--no-package-refresh` flag to avoid automatic downloads during runs?
- Rejects default: code writes rejects by default; README previously implied rejects were optional. Confirm that writing rejects by default is desired.
- Root URL construction: the script attempts heuristics to build a `root_url`; the logic contains fallback branches and may produce coarse URLs for some thread records. If precise per-message URLs are required, we should rely on Phase 3 providing explicit `root_url` or `root_message_number` fields.

## Quick validation / dry-run

To run a quick validation that will not write outputs:

    python phase4/compute_thread_features.py --month 2025-08 --list debian-devel --dry-run

This will load the Phase 3 export and validate configuration files and caches.
