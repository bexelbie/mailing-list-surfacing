#!/usr/bin/env python3
"""
Mailing List Downloader - Phase 1: Data Acquisition

- Reads YAML config from data/_configs/lists_config.yaml
- CLI args: year, month (default: previous month), data_dir override, force list, logging options
-- Downloads msg*.html files for enabled lists. Thread index pages (e.g. `threads.html`, `thrd*.html`) are used to discover messages and are saved by default unless `--no-thread-files` is passed.
-- Incremental: only downloads new messages (message files are treated as immutable once published)
- Logs to stdout and data/_logs/ by default

TODOs:
# TODO: Add parallel download option
# TODO: Add HTML validation
# TODO: Remove fallback code for Beautiful Soup
# TODO: Remove unused imports
# TODO: Fix inline comments
# TODO: Move constants to variables/config
# TODO: Make pagination handling non-duplicative
# TODO: Fix rate limiter initialization
"""
import argparse
import datetime
import logging
import os
import sys
import time
from pathlib import Path
import shutil
import threading

import re
import requests
import yaml
import json
import hashlib

# Import BeautifulSoup for proper HTML parsing
try:
    from bs4 import BeautifulSoup
    HAS_BEAUTIFULSOUP = True
except ImportError:
    HAS_BEAUTIFULSOUP = False

# --- Constants ---
# Resolve repository root (assumes this script lives in phase1/ under root)
REPO_ROOT = Path(__file__).parent.parent
_PRIMARY_CONFIG = REPO_ROOT / 'data' / '_configs' / 'lists_config.yaml'
DEFAULT_CONFIG = _PRIMARY_CONFIG if _PRIMARY_CONFIG.exists() else None

# Logging & data locations should always point at the shared root data directory.
ROOT_DATA_DIR = REPO_ROOT / 'data'
DEFAULT_LOG_DIR = ROOT_DATA_DIR / '_logs'
DEFAULT_DATA_DIR = ROOT_DATA_DIR
RETRY_COUNT = 3
RETRY_DELAY = 2  # seconds


class RateLimiter:
    """Simple rate limiter enforcing at most `rate` operations per second.

    This is a very small, process-local limiter sufficient for this script.
    It uses a lock and tracks the time of the last request to sleep as needed.
    """
    def __init__(self, rate=1.0):
        self.rate = float(rate) if rate and rate > 0 else 1.0
        self.min_interval = 1.0 / self.rate
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self):
        with self._lock:
            now = time.time()
            elapsed = now - self._last
            to_wait = self.min_interval - elapsed
            if to_wait > 0:
                time.sleep(to_wait)
                self._last = time.time()
            else:
                self._last = now


# --- Helper Functions ---
def setup_logging(log_to_stdout=True, log_to_file=True, log_dir=None):
    """Configure logging.

    Always defaults to the shared repo root data/_logs directory. A custom
    path can be passed for tests, but we avoid writing inside phase1/.
    """
    target_dir = Path(log_dir) if log_dir else DEFAULT_LOG_DIR
    log_handlers = []
    formatter = logging.Formatter('[%(asctime)s] %(levelname)s: %(message)s')
    if log_to_stdout:
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(formatter)
        log_handlers.append(sh)
    if log_to_file:
        target_dir.mkdir(parents=True, exist_ok=True)
        log_file = target_dir / f"downloader_{datetime.datetime.now():%Y%m%d_%H%M%S}.log"
        fh = logging.FileHandler(log_file, encoding='utf-8')
        fh.setFormatter(formatter)
        log_handlers.append(fh)
    logging.basicConfig(level=logging.INFO, handlers=log_handlers)


def load_config(config_path):
    with open(config_path, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)


def get_default_year_month():
    today = datetime.date.today()
    first = today.replace(day=1)
    prev_month = first - datetime.timedelta(days=1)
    return prev_month.year, f"{prev_month.month:02d}"


def build_threads_url(list_url, year, month):
    return f"{list_url}/{year}/{month}/threads.html"


def build_msg_url(list_url, year, month, msg_file):
    return f"{list_url}/{year}/{month}/{msg_file}"


def download_file(url, dest_path, retries=RETRY_COUNT, limiter=None):
    for attempt in range(1, retries + 1):
        try:
            if limiter:
                limiter.wait()
            resp = requests.get(url, timeout=20)
            if resp.status_code == 200:
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                with open(dest_path, 'wb') as f:
                    f.write(resp.content)
                logging.info(f"Downloaded: {url} -> {dest_path}")
                return True
            else:
                logging.warning(f"Failed to download {url} (status {resp.status_code})")
        except Exception as e:
            logging.warning(f"Error downloading {url} (attempt {attempt}): {e}")
        if attempt < retries:
            time.sleep(RETRY_DELAY)
    logging.error(f"Giving up on {url}")
    return False


def compute_sha256_bytes(b: bytes):
    return hashlib.sha256(b).hexdigest()


def load_page_meta(meta_path):
    try:
        with open(meta_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def save_page_meta(meta_path, meta):
    try:
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        with open(meta_path, 'w', encoding='utf-8') as f:
            json.dump(meta, f, indent=2)
    except Exception:
        logging.debug(f"Failed to write page meta {meta_path}")


def get_remote_headers(url, limiter=None):
    """Try HEAD first, fall back to GET for headers. Returns (status_code, headers dict).

    Headers dict contains lower-case keys 'etag' and 'last-modified' when present.
    
    TODO: Improve error handling - currently uses broad 'except Exception:' with 
    silent failures. Consider specific exception types for better debugging.
    """
    try:
        if limiter:
            limiter.wait()
        resp = requests.head(url, timeout=10, allow_redirects=True)
        # Some servers may respond 405 to HEAD; treat non-200/304 as non-fatal
        headers = {}
        if resp is not None:
            etag = resp.headers.get('ETag')
            lm = resp.headers.get('Last-Modified')
            if etag:
                headers['etag'] = etag
            if lm:
                headers['last-modified'] = lm
            return resp.status_code, headers
    except Exception:
        pass
    # Fallback to GET for headers
    try:
        if limiter:
            limiter.wait()
        resp = requests.get(url, timeout=15, stream=True)
        headers = {}
        etag = resp.headers.get('ETag')
        lm = resp.headers.get('Last-Modified')
        if etag:
            headers['etag'] = etag
        if lm:
            headers['last-modified'] = lm
        return resp.status_code, headers
    except Exception:
        return None, {}


def write_meta(meta_path, discovery_info=None):
    """Write message discovery metadata.

    (This helper is provided for ad-hoc use in tests or tooling; the downloader
    no longer writes a per-month manifest by default.)
    """
    meta = {}
    if discovery_info:
        meta.update(discovery_info)
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    with open(meta_path, 'w', encoding='utf-8') as f:
        json.dump(meta, f, indent=2)


def parse_threads_for_msgs_from_string(html_text):
    """Parse threads.html content provided as a string and return sorted msg filenames."""
    if HAS_BEAUTIFULSOUP:
        # Use BeautifulSoup for proper HTML parsing
        soup = BeautifulSoup(html_text, 'html.parser')
        msg_files = set()
        # Find all links with href containing msg*.html
        for link in soup.find_all('a', href=True):
            href = link['href']
            if href.startswith('msg') and href.endswith('.html'):
                msg_files.add(href)
        return sorted(msg_files)
    else:
        # Fallback to regex parsing
        msg_files = set(re.findall(r'href="(msg\d+\.html)"', html_text))
        return sorted(msg_files)


def find_next_page_link(html_text):
    """Find the next page link in MHonArc pagination navigation."""
    if HAS_BEAUTIFULSOUP:
        # Use BeautifulSoup for proper HTML parsing
        soup = BeautifulSoup(html_text, 'html.parser')
        # Look for link with text "next page"
        for link in soup.find_all('a', href=True):
            if link.get_text(strip=True).lower() == 'next page':
                href = link['href']
                # Should be something like "thrd2.html"
                if href.startswith('thrd') and href.endswith('.html'):
                    return href
        return None
    else:
        # Fallback to regex parsing
        # Look for pattern: <a href="thrd*.html">next page</a>
        import re
        match = re.search(r'<a href="(thrd\d+\.html)"[^>]*>next page</a>', html_text, re.IGNORECASE)
        return match.group(1) if match else None








def parse_month_arg(month_str: str) -> tuple[int, str]:
    """
    Parse YYYY-MM format month string.
    
    Args:
        month_str: Month in YYYY-MM format
        
    Returns:
        Tuple of (year, month) where month is zero-padded
        
    Raises:
        ValueError: If format is invalid
    """
    try:
        if '-' not in month_str or month_str.count('-') != 1:
            raise ValueError(f"Invalid month format '{month_str}'. Expected YYYY-MM (e.g., 2025-01)")
            
        year_str, month_str_part = month_str.split('-')
        year = int(year_str)
        month = int(month_str_part)
        
        if year < 1990 or year > 2050:
            raise ValueError(f"Year {year} is out of reasonable range (1990-2050)")
        if month < 1 or month > 12:
            raise ValueError(f"Month {month} must be between 1 and 12")
            
        return year, f"{month:02d}"
    except ValueError as e:
        if "invalid literal" in str(e):
            raise ValueError(f"Invalid month format '{month_str}'. Expected YYYY-MM (e.g., 2025-01)")
        raise


def main():
    """
    Main download function for mailing list archives.
    
    Discovers message files by fetching thread index pages and then downloads
    the required `msg*.html` files. Thread index pages are saved by default
    (unless suppressed with `--no-thread-files`) and ETag/Last-Modified checks
    are employed for those pages to minimize repeated downloads.
    
    TODO: This function handles multiple concerns. Consider refactoring into:
    - discover_message_files()
    - download_message_files()
    """
    parser = argparse.ArgumentParser(description="Mailing List Downloader")
    parser.add_argument('--config', type=Path, default=DEFAULT_CONFIG, help='Path to YAML config file')
    parser.add_argument('--data-dir', type=Path, help='Override data directory')
    parser.add_argument('--month', type=str, help='Month to download in YYYY-MM format (default: previous month)')
    parser.add_argument('--force-list', type=str, help='Force download for a specific list name')
    parser.add_argument('--no-stdout', action='store_true', help='Disable logging to stdout')
    parser.add_argument('--no-logfile', action='store_true', help='Disable logging to file')
    parser.add_argument('--dry-run', action='store_true', help='Do not write files; show what would be downloaded')
    parser.add_argument('--rate', type=float, help='Downloads per second (overrides config)')
    parser.add_argument('--no-thread-files', action='store_true', help='Do not save thread index HTML pages (threads.html, thrd*.html)')
    spacy_group = parser.add_mutually_exclusive_group()
    spacy_group.add_argument('--ensure-spacy-model', dest='ensure_spacy_model', action='store_true', help='Ensure spaCy model en_core_web_md is installed (optional)')
    spacy_group.add_argument('--no-spacy-model', dest='ensure_spacy_model', action='store_false', help='Do not attempt to download/install the spaCy model')
    parser.set_defaults(ensure_spacy_model=True)
    args = parser.parse_args()

    # Setup logging
    setup_logging(log_to_stdout=not args.no_stdout, log_to_file=not args.no_logfile)

    # Ensure spaCy model is present by default unless user opts out
    if args.ensure_spacy_model:
        try:
            import importlib
            importlib.import_module('en_core_web_md')
            logging.info('spaCy model en_core_web_md already installed')
        except Exception:
            logging.info('spaCy model en_core_web_md missing; attempting to download via spacy')
            try:
                # Use the current Python executable to download the model to avoid activation issues
                import subprocess
                subprocess.check_call([sys.executable, '-m', 'spacy', 'download', 'en_core_web_md'])
                logging.info('spaCy model en_core_web_md installed')
            except Exception as e:
                logging.warning(f'Failed to install spaCy model en_core_web_md: {e}')

    # Load config
    config = load_config(args.config)
    data_dir = Path(args.data_dir) if args.data_dir else Path(config.get('data_dir', DEFAULT_DATA_DIR))
    # Determine downloads per second (rate). CLI overrides config; default 1.0
    cfg_rate = config.get('downloads_per_second') if isinstance(config, dict) else None
    rate = float(args.rate) if args.rate is not None else (float(cfg_rate) if cfg_rate is not None else 1.0)
    limiter = RateLimiter(rate=rate)
    lists = config['lists']

    # Parse month argument
    if args.month:
        try:
            year, month = parse_month_arg(args.month)
        except ValueError as e:
            logging.error(f"Invalid month format: {e}")
            sys.exit(1)
    else:
        year, month = get_default_year_month()

    # Select lists
    selected_lists = []
    if args.force_list:
        for l in lists:
            if l['name'] == args.force_list:
                selected_lists = [l]
                break
        else:
            logging.error(f"List '{args.force_list}' not found in config.")
            sys.exit(1)
    else:
        selected_lists = [l for l in lists if l.get('enabled')]

    if not selected_lists:
        logging.error("No lists enabled or selected.")
        sys.exit(1)

    for l in selected_lists:
        list_name = l['name']
        list_url = l['url']
        month_dir = data_dir / "lists" / list_name / f"{year}-{month}"
        threads_url = build_threads_url(list_url, year, month)
        thread_pages_dir = month_dir  # store thread pages directly in month dir (default storage location)

        # NOTE: we no longer persist a per-month `messages.meta.json` file here.
        # Discovery metadata is logged but not written to a standalone JSON file.

        # Discover message files by fetching thread index pages and using them to
        # find `msg*.html` files. Thread pages are saved by default unless
        # suppressed with --no-thread-files.
        logging.info(f"Discovering message files from thread index: {threads_url}")
        
        all_msg_files = set()
        if args.dry_run:
            # For dry-run, discover the full pagination chain to count messages
            current_file = "threads.html"
            page_num = 1
            chain_files = []
            
            while current_file:
                pag_url = build_threads_url(list_url, year, month).replace('threads.html', current_file)
                chain_files.append(current_file)
                try:
                    if limiter:
                        limiter.wait()
                    pag_resp = requests.get(pag_url, timeout=20)
                    if pag_resp.status_code == 200:
                        pag_msgs = parse_threads_for_msgs_from_string(pag_resp.text)
                        all_msg_files.update(pag_msgs)
                        logging.info(f"[dry-run] discovered {len(pag_msgs)} messages from page {page_num} ({current_file})")
                        
                        # Look for next page
                        current_file = find_next_page_link(pag_resp.text)
                        page_num += 1
                    else:
                        logging.warning(f"[dry-run] could not fetch {pag_url} (status {pag_resp.status_code})")
                        break
                except Exception as e:
                    logging.warning(f"[dry-run] error fetching {pag_url}: {e}")
                    break
            
            logging.info(f"[dry-run] pagination chain: {' -> '.join(chain_files)}")
            logging.info(f"[dry-run] {len(all_msg_files)} total messages would be downloaded for {list_name}/{year}-{month}")
        else:
            # Fetch thread indexes temporarily to discover message files (don't save thread files)
            current_file = "threads.html"
            page_num = 1

            while current_file:
                current_url = build_threads_url(list_url, year, month).replace("threads.html", current_file)
                page_filename = current_file
                page_path = thread_pages_dir / page_filename
                page_meta_path = thread_pages_dir / f"{page_filename}.meta.json"

                try:
                    # Consult remote headers for thread index pages. If a saved page exists and
                    # headers match (etag or last-modified), read the saved page instead of fetching.
                    status, remote_headers = get_remote_headers(current_url, limiter=limiter)
                except Exception:
                    status, remote_headers = None, {}

                saved_page_meta = load_page_meta(page_meta_path) if page_meta_path.exists() else {}

                page_text = None
                if page_path.exists() and saved_page_meta:
                    # If remote headers available and match saved meta, reuse saved page
                    remote_etag = remote_headers.get('etag')
                    remote_lm = remote_headers.get('last-modified')
                    if (remote_etag and saved_page_meta.get('etag') == remote_etag) or (remote_lm and saved_page_meta.get('last-modified') == remote_lm):
                        try:
                            page_text = page_path.read_text(encoding='utf-8')
                            logging.info(f"Thread page unchanged (headers match): {page_filename} - using saved copy")
                        except Exception:
                            page_text = None

                # If we don't have page_text yet, fetch it (unless dry-run uses separate flow earlier)
                try:
                    if page_text is None:
                        if limiter:
                            limiter.wait()
                        resp = requests.get(current_url, timeout=20)
                        if resp.status_code == 200:
                            page_text = resp.text
                            logging.info(f"Discovered messages from page {page_num} ({current_file})")
                            # Persist thread page unless suppressed
                            if not args.no_thread_files:
                                thread_pages_dir.mkdir(parents=True, exist_ok=True)
                                try:
                                    page_path.write_text(page_text, encoding='utf-8')
                                    logging.info(f"Saved thread page: {page_path}")
                                except Exception as e:
                                    logging.warning(f"Failed to save thread page {page_filename}: {e}")
                                # Save page meta headers
                                page_saved_meta = {}
                                etag = resp.headers.get('ETag')
                                lm = resp.headers.get('Last-Modified')
                                if etag:
                                    page_saved_meta['etag'] = etag
                                if lm:
                                    page_saved_meta['last-modified'] = lm
                                if page_saved_meta:
                                    save_page_meta(page_meta_path, page_saved_meta)
                        else:
                            logging.warning(f"Could not fetch {current_url} (status {resp.status_code})")
                            break
                except Exception as e:
                    logging.warning(f"Error fetching {current_url}: {e}")
                    break

                if page_text is None:
                    logging.warning(f"No page content available for {current_file}; stopping pagination")
                    break

                # Parse message files from this page
                page_msgs = parse_threads_for_msgs_from_string(page_text)
                all_msg_files.update(page_msgs)
                logging.info(f"Discovered {len(page_msgs)} messages from page {page_num} ({current_file})")

                # Look for next page
                current_file = find_next_page_link(page_text)
                page_num += 1
            
            # Do not write `messages.meta.json` anymore; create the directory and
            # log a concise discovery summary for downstream phases (Phase 2
            # expects msg*.html files under `msgs/`). If callers need a JSON
            # manifest, they should generate it from the filesystem or Phase 2
            # ingestion tools.
            month_dir.mkdir(parents=True, exist_ok=True)
            discovery_meta = {
                'total_messages': len(all_msg_files),
                'discovery_timestamp': datetime.datetime.now().isoformat(),
                'pages_checked': page_num - 1
            }
            logging.info(f"Discovery summary for {list_name}/{year}-{month}: {discovery_meta}")
        
        msg_files = sorted(all_msg_files)
        logging.info(f"Total messages discovered: {len(msg_files)}")

        for msg_file in msg_files:
            # Storage location for individual messages
            msgs_dir = month_dir / 'msgs'
            new_msg_path = msgs_dir / msg_file
            # per-message metadata file (stores etag/last-modified/sha256)
            meta_file = msgs_dir / f"{msg_file}.meta.json"

            # Message files are immutable once published. If we already have the file, skip downloading.
            if new_msg_path.exists():
                logging.debug(f"Already have {new_msg_path}, skipping.")
                continue

            # Download into the msgs/ directory
            msg_url = build_msg_url(list_url, year, month, msg_file)
            if args.dry_run:
                logging.info(f"[dry-run] would download: {msg_url}")
            else:
                msgs_dir.mkdir(parents=True, exist_ok=True)
                ok = download_file(msg_url, new_msg_path, limiter=limiter)
                # For message files we rely on file existence to avoid re-downloads; messages do not change once posted.
                if ok:
                    logging.info(f"Saved message: {new_msg_path}")

    logging.info("Message download complete. Thread index pages saved unless suppressed by --no-thread-files.")
    # TODO: Add parallel download option
    # TODO: Add HTML validation for downloaded files

if __name__ == '__main__':
    main()
