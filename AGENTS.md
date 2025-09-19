# AGENTS.md

Operational playbook for automated or scripted agents working in this repository. All examples assume Windows PowerShell.

## 0. Conventions
- Shell: PowerShell (`pwsh`)
- Python: 3.11
- Virtual env path: `.venv`
- Database: `data/processing.db`
- Primary list (MVP): `debian-devel`
- Use `sqlite-utils` for all ad‑hoc inspection (avoid raw `sqlite3` shell unless debugging low level issues).

## 1. Environment Setup
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
# Optional (Phase 3 entities)
python -m spacy download en_core_web_md
```
Note: As of this release, `phase1/download_lists.py` will attempt to ensure the spaCy model `en_core_web_md` is installed by default when run. If you prefer to manage the model outside the downloader, you can opt out at runtime with the `--no-spacy-model` flag.
If script execution is blocked:
```powershell
Set-ExecutionPolicy -Scope Process RemoteSigned
```
Daily activation & sanity check:
```powershell
.\.venv\Scripts\Activate.ps1
python --version
sqlite-utils --version
```

Validation snippets:
```powershell
pip list | Select-String "sqlite-utils|beautifulsoup4|requests|pyyaml|spacy"
Test-Path data/processing.db
python - <<'PY'
import importlib, sys;print('spaCy model?', end=' ')
try:
 import spacy; importlib.import_module('en_core_web_md'); print('OK')
except Exception as e: print('MISSING (fallback active)')
PY
```
Note: The PowerShell shell does not support the POSIX-style here-document redirection syntax used above (e.g. `python - <<'PY'`). When running commands in PowerShell, use one of the PowerShell-compatible alternatives below instead of heredocs.

PowerShell-safe alternatives:

- Simple one-liner (works for short snippets):

```powershell
python -c "import importlib,sys; print('spaCy model?', end=' '); import spacy; importlib.import_module('en_core_web_md'); print('OK')"
```

- Create a temporary here-string file and run it (good for longer scripts):

```powershell
@'
import importlib, sys
print('spaCy model?', end=' ')
try:
    import spacy; importlib.import_module('en_core_web_md'); print('OK')
except Exception:
    print('MISSING (fallback active)')
'@ > tmp_probe.py
python .\tmp_probe.py
Remove-Item .\tmp_probe.py
```

Both approaches avoid PowerShell parser errors and are recommended for interactive agent work in this repository.

## 2. Reusable Variables (set once per session)
```powershell
$Month = '2025-08'
$List  = 'debian-devel'
```

## 3. Phase Workflows

### Phase 1 – Acquire HTML
```powershell
python phase1/download_lists.py --month $Month --force-list $List
```
Variants:
```powershell
python phase1/download_lists.py                # latest month
python phase1/download_lists.py --dry-run
python phase1/download_lists.py --month 2025-07
```

### Phase 2 – Build & Validate Database
```powershell
Remove-Item data/processing.db -ErrorAction SilentlyContinue
python phase2/build_database_v2.py
python phase2/README.md  # (documentation reference, not executed)
```
Key integrity checks:
```powershell
sqlite-utils query data/processing.db "SELECT COUNT(*) AS messages FROM messages"
sqlite-utils query data/processing.db "SELECT month, COUNT(*) AS msgs FROM messages GROUP BY month ORDER BY month"
sqlite-utils query data/processing.db "SELECT COUNT(DISTINCT thread_id) AS threads FROM messages"
```
Validation scripts (if present):
```powershell
python phase2/show_thread_map.py --month $Month --list-threads  # optional exploration
```

### Phase 3 – Thread Export (Raw Metrics)
```powershell
python phase3/export_threads.py --month $Month --list $List
python phase3/validate_export.py "data/exports/$Month-$List.jsonl"
```
Inspect first few threads (PowerShell):
```powershell
# Show thread_id, month, and a comma-separated list of extracted entity_text values
Get-Content data/exports/$Month-$List.jsonl -TotalCount 3 | ConvertFrom-Json \
    | Select thread_id, month, @{n='top_entities';e={(($_.top_entities | ForEach-Object { $_.entity_text }) -join ',')}}
```

### Phase 4 – Feature Derivation & Pre‑Ranking
```powershell
python phase4/compute_thread_features.py --month 2025-08 --list debian-devel
```

Operational notes:

- Package validator network behavior: `phase4/package_validator.py` will attempt to download Debian Packages.gz indices on first run or when the local cache in `data/_cache/` is older than seven days. This requires outbound network access; failures will raise warnings or errors depending on the state of the cache. If you need to run Phase 4 in an offline or CI environment, ensure the cache files `data/_cache/debian_packages.json` and `data/_cache/package_cache_metadata.json` are present and up-to-date before running Phase 4.

- Rejects output: By default `compute_thread_features.py` writes a rejects JSONL diagnostic file at `data/derived/{month}-{list}-rejects.jsonl`. Use the `--rejects-disable` flag to opt-out or `--rejects-out PATH` to change the path. Use `--rejects-verbose` to include compact Phase 3 snippets in rejects for debugging.

- Common CLI flags: `--prior-month` (for novelty comparison), `--dry-run` (validate inputs, don't write outputs), `--output` (override candidates path), and `--verbose`/`-v` for debug logging. See `phase4/compute_thread_features.py --help` for the full list.

Sanity checks:
```powershell
(Get-Content data/derived/2025-08-debian-devel-candidates.jsonl | Measure-Object).Count
Get-Content data/derived/2025-08-debian-devel-candidates.jsonl `
    | ConvertFrom-Json `
    | Group-Object pre_rank.tier `
    | Select-Object Name,Count
```
Sample feature spot‑check:
```powershell
Get-Content data/derived/2025-08-debian-devel-candidates.jsonl -TotalCount 1 | ConvertFrom-Json | Select thread_id, @{n='score';e={$_.pre_rank.pre_rank_score}}, @{n='flags';e={($_.features | Get-Member -MemberType NoteProperty | Where-Object { $_.Name -like '*flag' } | ForEach-Object { $_.Name + '=' + ($_.Name | ForEach-Object { $ExecutionContext.InvokeCommand.ExpandString("$($_)" ) }) })}}
```

### Phase 5 – (Planned) Summarization & Digest
### Phase 5 – Summarization & Digest (MVP)
Phase 5 is now usable in an MVP form. The main entrypoint is `phase5/generate_digest.py`. Two modes are supported:

- Stub mode (fast, no API calls): good for development and CI smoke tests.
- Real mode (requires Azure OpenAI configuration): performs LLM selection and summarization.

PowerShell examples (stub-mode quick test):
```powershell
.\.venv\Scripts\Activate.ps1
## Run in stub mode to validate wiring and outputs
python phase5/generate_digest.py --month $Month --list $List --stub-llm --output-dir data/digests
```

PowerShell example (real run with Azure OpenAI):
```powershell
.\.venv\Scripts\Activate.ps1
## Set your Azure OpenAI key in an environment variable referenced by your config (do NOT commit keys)
## $env:AZURE_OPENAI_KEY = 'YOUR_KEY_HERE'
## Optionally override the deployment name on CLI
python phase5/generate_digest.py --month $Month --list $List --azure-deployment <deployment-name> --output-dir data/digests
```

Notes about configuration and secrets:
- The generator looks for `config/phase5_config.yaml` or `data/_configs/phase5_config.yaml` (see `phase5/README.md` for details).
- The config should refer to an environment variable name for the API key (for example `api_key_env: AZURE_OPENAI_KEY`).
- Do NOT commit API keys or secrets to the repository. Use environment variables or CI secret stores.

Diagnostics & helper tools (moved):
- Diagnostic scripts live under `phase5/tools/`:
    - `phase5/tools/model_probe.py` — probe and validate an LLM deployment (interactive diagnostic).
    - `phase5/tools/model_output_comparison.py` — compare selection reports across two digest runs and optionally render a Markdown report.

Examples:
```powershell
## Probe a deployment interactively (will not persist keys)
python -m phase5.tools.model_probe --deployment <deployment-key> --azure-key '<your-key>'

## Compare two digest run directories and render a Markdown report
python phase5/tools/model_output_comparison.py data/digests/runA data/digests/runB --out-md data/digests/compare.md
```

Where outputs land:
- Digest Markdown and per-thread JSON: `data/digests/{month}-{list}-digest.md` and `data/digests/{month}-{list}-summaries.json`
- Selection reports (audit): `{output_dir}/{month}-{list}-selection-A.json` and `-selection-B.json` in the chosen `--output-dir` (defaults to `data/digests`).
- LLM logs (if enabled by the client): `data/digests/llm_logs/`

If you want a canonical example config committed (without secrets), I can add `phase5/config/phase5_config.yaml.example` and update this file to reference it.

## 4. Diagnostics & Integrity
```powershell
# Message counts per month
sqlite-utils query data/processing.db "SELECT month, COUNT(*) AS msg_count FROM messages GROUP BY month ORDER BY month"

# Largest threads
sqlite-utils query data/processing.db "SELECT thread_id, message_count FROM threads ORDER BY message_count DESC LIMIT 5"

# Cross-month threads (if months_active stored)
sqlite-utils query data/processing.db "SELECT thread_id, months_active FROM threads WHERE months_active LIKE '%,%' LIMIT 10"

# Potential duplicates (should return zero rows)
sqlite-utils query data/processing.db "SELECT message_id, COUNT(*) c FROM messages GROUP BY message_id HAVING c>1"
```

## 5. Maintenance
```powershell
sqlite-utils vacuum data/processing.db
sqlite-utils analyze-tables data/processing.db
sqlite-utils schema data/processing.db | Out-File data/schema_backup.sql
Copy-Item data/processing.db data/processing_backup_$(Get-Date -Format 'yyyyMMdd').db
```
Full JSON export (heavy):
```powershell
sqlite-utils query data/processing.db "SELECT * FROM messages" --json-cols | Out-File data/messages_export.json
```

## 6. Testing
```powershell
python -m pytest -q
python -m pytest phase3/tests/test_export_threads.py -q
```
Add focused test run examples as needed.

## 7. sqlite-utils Quick Reference
```powershell
# Threads per month (derived via messages)
sqlite-utils query data/processing.db "SELECT month, COUNT(DISTINCT thread_id) AS threads FROM messages GROUP BY month ORDER BY month"

# Average messages per thread for a month
sqlite-utils query data/processing.db "SELECT round(1.0*COUNT(*)/COUNT(DISTINCT thread_id),2) AS avg_msgs_per_thread FROM messages WHERE month='$Month'"

# Sample thread composition
sqlite-utils query data/processing.db "SELECT thread_id, COUNT(*) AS msgs FROM messages WHERE month='$Month' GROUP BY thread_id ORDER BY msgs DESC LIMIT 10"
```

## 8. Troubleshooting
| Symptom | Likely Cause | Action |
|---------|--------------|-------|
| Phase 3 export empty | Wrong month / no messages imported | Verify Phase 2 counts; correct $Month |
| spaCy import error | Model not installed | Install model or continue (entities will be blank) |
| Zero Phase 4 candidates | Export missing or selection thresholds mis-set | Confirm export file exists; rerun Phase 4 |
| Duplicate message_id error | Corrupted or partial re-download | Delete DB & rebuild Phases 1–2 |
| Tier distribution skewed | Extreme month size or novelty baseline absent | Provide prior month via `--prior-month` (if supported) |

Log inspection:
```powershell
Get-Content data/_logs/downloader_*.log -ErrorAction SilentlyContinue | Select-String ERROR
```

## 9. Code & Data Conventions (Condensed)
- Do NOT parse HTML via regex; always use BeautifulSoup (see Phase 2 parser).
- Preserve original MHonArc filenames (`msgNNNNN.html`).
- Never mutate Phase 3 JSONL schema; downstream phases depend on contract stability.
- `message_id` uniqueness is a hard invariant.
- Treat Phase 4 feature weights as code, not documentation; adjust with version tagging in source.
- Avoid editing the SQLite file manually; always regenerate from raw HTML when unsure.

Legacy Note: Earlier TEMP_ thread ID strategy is not active in current simplified DB schema; ignore unless re‑enabling historical reconciliation logic.

## 10. Security & Source
All data originates from public Debian list archives. No credentials or secrets required. Logs contain only public URLs. Respect polite rate limiting (default 1 req/sec).

## 11. Reference Index
| Topic | Location |
|-------|----------|
| Quick start & status | `README.md` |
| Architecture & phase boundaries | `architecture.md` |
| Phase 1 acquisition | `phase1/download_lists.py` |
| Phase 2 DB build | `phase2/build_database_v2.py` |
| Phase 3 export contract | `phase3/README.md` |
| Raw metrics → features | `phase4/compute_thread_features.py` |
| Summarization plan | `phase5/README.md` |
| Scoring contract details | `scoring.md` |

## 12. Do Not
| Avoid | Rationale |
|-------|-----------|
| Editing JSONL exports manually | Breaks reproducibility |
| Adding ad-hoc columns to DB without script changes | Creates drift from schema contract |
| Running phases out of order | Downstream phases depend on upstream artifacts |
| Hardcoding absolute local paths | Reduces portability |
| Silently swallowing parse errors | Hides data corruption risks |

---
This file is intentionally concise and operational. For deeper rationale, see `architecture.md`.
