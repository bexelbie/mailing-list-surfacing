# Phase 5: Summarization & Digest Generation

## Overview
Phase 5 focuses on generating automated monthly digests of key discussions from mailing lists. This phase consumes the Phase 4 pre-ranked candidates (`data/derived/{month}-{list}-candidates.jsonl`) and produces a Markdown digest plus JSON artifacts.

## Note
Right now this phase is mostly useful for the generation of bucket A and B inclusion/exclusion lists.  The digest is drawn exclusively from A, pending additional work.

## Key Objectives
1. **Thread Selection**: Use an LLM (or stub client in dev mode) to select threads from Phase 4 tiered candidates (configurable max; default 15–20).
2. **Summarization**: Generate structured JSON summaries for each selected thread using an LLM.
3. **Thematic Clustering**: Optionally group thread summaries into themes for digest organization.
4. **Digest Generation**: Assemble a structured Markdown digest and supporting JSON/metadata files.

## Pipeline Stages
1. **Load & Filter**: Load Phase 4 candidates from `data/derived/{month}-{list}-candidates.jsonl` and filter by tier (A/B/C) according to config.
2. **Fact Card Assembly**: Build compact fact cards used for batch selection prompts.
3. **LLM Selection Pass**: Use `ThreadSelector.evaluate_batch` to get `selected`/`borderline`/`excluded` outputs and write selection reports to the output directory.
4. **Rescue Pass**: An optional rescue pass nominates a small set of excluded threads for diversity.
5. **Content Extraction**: Use `MessageExtractor.extract_thread_content` to load message HTML, clean it, and produce timeline events.
6. **Per-Thread Summaries**: Use `ThreadSummarizer.summarize_thread` to request structured JSON summaries (or use stub client in dev mode).
7. **Thematic Clustering**: A light theme grouping step is supported in the spec/docs; current MVP code produces per-thread summaries and an assembled digest; theme clustering may be implemented in future iterations.
8. **Digest Synthesis**: The pipeline assembles a Markdown digest (`data/digests/{month}-{list}-digest.md`) and accompanying JSON summaries/metadata.
9. **Validation**: Basic checks and schema-aware fallbacks are provided; a fuller validation pass is described in the implementation doc.
10. **Manifest & Exclusions**: Selection reports and metadata files are written for auditing.

## Outputs
- Digest Markdown: `data/digests/{month}-{list}-digest.md` (primary human-readable output)
- Thread summaries JSON: `data/digests/{month}-{list}-summaries.json` (per-thread structured summaries)
- Selection reports: `{output_dir}/{month}-{list}-selection-A.json` and `-selection-B.json` (audit reports)
- Metadata file: `data/digests/{month}-{list}-metadata.json` (generation metadata)
- LLM logs (if enabled): `data/digests/llm_logs/` (prompt/response captures written by the client if supported)

## Key Features
- **LLM Integration**: The code contains an `LLMClient` abstraction with a `StubLLMClient` and an `AzureOpenAIClient` implementation. The `create_llm_client` helper chooses between stub or Azure client based on config or CLI flags.
- **Fact Verification**: All claims must reference specific message IDs.
- **Diversity Safeguards**: Rescue threads with rare flags (e.g., contentious, high novelty).
- **Structured Summaries**: JSON output includes decision points, unresolved questions, and implications.
- **Digest Structure**:
  ```markdown
  # Mailing List Digest – YYYY-MM

  ## Executive Highlights
  <2–3 paragraphs>

  ## Themes
  ### <Theme Name>
  - <Thread Title> – 1–2 line summary (flags: GOV, DEC, MS, NOV↑)
  ...

  ## Decisions & Outcomes
  | Thread | Outcome | Citation |

  ## Watchlist
  - <Thread> – unresolved question

  ## Appendix: Excluded but Notable
  | Thread | Tier | Reason |
  ```

## Validation
- **Unit Tests**: Validate thread selection, summarization, and clustering.
- **Integration Tests**: Ensure compatibility with Phase 4 outputs.
- **Schema Validation**: Verify JSON and Markdown outputs.

## Future Enhancements
- **Multi-List Digests**: Consolidate threads across multiple mailing lists.
- **Trend Analysis**: Highlight month-over-month changes.
- **Adaptive Learning**: Use human feedback to refine LLM prompts.
- **Real-Time Summaries**: Enable live updates for ongoing discussions.

## Implementation Details
 - Core script / CLI: `phase5/generate_digest.py` (callable as a module or script)
 - LLM prompt templates and guidance: `phase5/phase5_prompts.md`
 - Implementation spec and scaffolding guidance: `phase5/phase5_implementation.md`
 - Configuration: the generator looks for `config/phase5_config.yaml` or `data/_configs/phase5_config.yaml`; Azure credentials are read via environment variables referenced in the config (e.g., an `api_key_env` field).
 - Error handling: the LLM client includes fallbacks (stub mode, heuristics) and best-effort logging; the generator writes selection reports and metadata for auditability.

## Updated Directory Structure


The following files are present in the `phase5/` directory and reflect the MVP implementation:

- `generate_digest.py`: Main orchestration/CLI script. Produces digest, summaries, selection reports, and metadata.
- `llm_client.py`: LLM abstraction, Azure client implementation, and a `StubLLMClient` for dev/testing.
- `message_extractor.py`: HTML message loader and cleaning utilities used to build thread timelines.
- `phase5_implementation.md`: Implementation specification, schemas, and scaffolding guidance.
- `phase5_prompts.md`: Prompt templates for selection, summarization, clustering, and validation.
- `tools\model_output_comparison.py`, `tools\model_probe.py`: auxiliary scripts for testing model outputs and probing deployments.
- `__init__.py`: package marker.
