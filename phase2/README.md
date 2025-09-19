# Phase 2: Database build & thread parsing

Overview
--------
Phase 2 converts the raw MHonArc-exported HTML (per-list, per-month) into a simplified
SQLite database used by later phases. The code in this directory provides:

- `build_database_v2.py` — create the two-table schema and import message files into it.
- `show_thread_map.py` — small CLI to inspect threads/messages in the DB and print a
  depth-first visual map.
- `thread_parsing_logic_demo.py` — conservative UL/LI-based thread parser used as a
  reference/demo and reused (in simpler form) by the builder.

What I checked
--------------
- The README previously claimed features that are mostly accurate but a few items were
  underspecified or could mislead users (see "Notes / differences" below). I updated the
  usage examples to match the actual CLI options and added quick examples.

Files and behavior
------------------

1) build_database_v2.py

- Creates three tables: `messages`, `threads`, and `processing_errors` and several indexes.
- Extracts message fields from MHonArc HTML using X-comment headers (fail‑fast on missing
  required headers) and extracts the body from between `<!--X-Body-of-Message-->` markers.
- Parses month thread pages (`threads.html`, `thrd2.html`, ...) with an internal
  UL/LI HTML parser to derive per-message numeric relations (parent, depth, thread root).
- Treats orphaned messages as thread roots; it does not attempt cross-month thread
  resolution.

Quick usage (run from repo root):

```pwsh
python phase2\build_database_v2.py
```

Notes:
- The script expects list export directories under `data/lists/<list_name>/<YYYY-MM>/`.
- It looks for message files under a `msgs/` subdirectory (e.g. `data/lists/debian-devel/2025-08/msgs/msg00001.html`).
- The default list processed is `debian-devel` and months are discovered by directory names matching `^202\d-\d{2}$`.

2) show_thread_map.py

- Query the `data/processing.db` SQLite database and print thread maps.
- Supports modes: `--list-threads`, `--message <num>`, and `--thread <thread_id>`.
- Default DB path is `data/processing.db` and the default list is `debian-devel`.

Examples:

```pwsh
python phase2\show_thread_map.py --month 2025-08 --list-threads
python phase2\show_thread_map.py --month 2025-08 --message 3
python phase2\show_thread_map.py --month 2025-08 --thread debian-devel-2025-08-00001
```

3) thread_parsing_logic_demo.py

- Small, self-contained UL/LI parser that demonstrates how the thread pages are
  traversed to preserve visual depth across paginated `thrdN.html` pages.
- It can run against a single `threads.html` file or a month directory (it will gather
  `threads.html` and `thrd*.html` files).

Example:

```pwsh
python phase2\thread_parsing_logic_demo.py --dir data/lists/debian-devel/2025-08 --all
python phase2\thread_parsing_logic_demo.py --file data/lists/debian-devel/2025-08/threads.html --message 00021
```

SQLite quick checks (sqlite-utils)
--------------------------------

For quick inspection of `data/processing.db` the repository uses `sqlite-utils` in other
operational docs. Below are a few PowerShell-friendly examples you can copy/paste.

Check that the DB exists and list top-level tables:

```pwsh
Test-Path data/processing.db; sqlite-utils tables data/processing.db
```

Count messages and threads:

```pwsh
sqlite-utils query data/processing.db "SELECT COUNT(*) AS messages FROM messages"
sqlite-utils query data/processing.db "SELECT COUNT(*) AS threads FROM threads"
```

Messages per month (sample):

```pwsh
sqlite-utils query data/processing.db "SELECT month, COUNT(*) AS msg_count FROM messages GROUP BY month ORDER BY month"
```

Top threads for a month (by message count):

```pwsh
sqlite-utils query data/processing.db "SELECT thread_id, subject, message_count FROM threads WHERE month='2025-08' ORDER BY message_count DESC LIMIT 10" --json
```

Inspect a single thread (first few messages):

```pwsh
sqlite-utils query data/processing.db "SELECT message_id, msg_file, subject, sender, depth FROM messages WHERE thread_id='debian-devel-2025-08-00001' ORDER BY msg_file LIMIT 20" --json
```
