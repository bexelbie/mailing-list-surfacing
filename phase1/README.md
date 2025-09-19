# Phase 1: Raw Data Acquisition

## Overview
Phase 1 focuses on downloading raw HTML archives from Debian mailing lists hosted on `lists.debian.org`. The goal is to acquire structured HTML files for further processing in subsequent phases.

### Input
- Mailing list URLs (e.g., `https://lists.debian.org/debian-devel/2025-08/`)
- YAML configuration file: `data/_configs/lists_config.yaml`

### Output
- Structured HTML files with pagination support stored in `data/lists/{list_name}/{month}/`

## Implementation Details

### Key Features Delivered
- **Pagination Handling**: Supports multi-page threads (e.g., `threads.html`, `thrd2.html`, `thrd3.html`).
- **Incremental Downloads**: Uses `ETag` and `Last-Modified` headers to avoid redundant downloads.
- **Rate Limiting**: Respects server resources with a configurable rate (default: 1 download per second).
- **Retry Logic**: Implements robust retry mechanisms for network failures.
- **Dry Run Mode**: Allows previewing downloads without saving files.
- **Force List Option**: Enables downloading for a specific list only.
- **Download Statistics**: Example: 603 messages downloaded for `debian-devel/2025-08`.

### Implementation
- Script: `phase1/download_lists.py`
- Configuration: `data/_configs/lists_config.yaml`

Note on incremental downloads: helper functions exist to read ETag and Last-Modified headers. In the MVP, ETag/Last-Modified checks are applied to thread index pages (e.g., `threads.html`, `thrd*.html`) to avoid re-fetching unchanged pagination pages. Individual message files (`msg*.html`) are considered immutable once published and the downloader uses simple file-exists == skip logic for them.

spaCy model (default)
- By default the downloader attempts to ensure the spaCy model `en_core_web_md` is installed when run. To opt out, pass `--no-spacy-model` to `phase1/download_lists.py`.

Example: opt out of automatic spaCy model installation
```powershell
python phase1/download_lists.py --month 2025-08 --no-spacy-model
```

#### Example Configuration
```yaml
lists:
  - name: debian-devel
    enabled: true
    url: https://lists.debian.org/debian-devel

data_dir: data/
# Optional: limit downloads per second (float). Default is 1.0
# downloads_per_second: 1.0
```

#### Example Commands (PowerShell)
```powershell
# Activate virtualenv then run (example):
.\.venv\Scripts\Activate.ps1
python phase1/download_lists.py

# Download a specific month
python phase1/download_lists.py --month 2025-08

# Dry run (preview only)
python phase1/download_lists.py --dry-run

# Force a specific list (matches `name` in config)
python phase1/download_lists.py --force-list debian-devel

# Suppress saving thread index pages
python phase1/download_lists.py --no-thread-files

# Override rate (downloads per second)
python phase1/download_lists.py --rate 0.5
```

## Future Enhancements
- **Multi-List Support**: Expand beyond `debian-devel` to other Debian mailing lists.
- **Real-Time Updates**: Enable real-time processing for new messages.
- **Error Reporting**: Improve visibility into download errors and retries.
- **Parallel Downloads**: Add support for parallel downloads to improve performance.
- **HTML Validation**: Validate downloaded files for structural integrity.