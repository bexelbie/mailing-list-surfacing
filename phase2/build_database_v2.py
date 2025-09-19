#!/usr/bin/env python3
"""
Phase 2 Rebuild: Simplified Database Builder

Implements the simplified two-table schema from Section 12 of phase2-rebuild.md:
- No TEMP_ thread placeholders 
- No thread_messages table
- Fail-fast X-comment header extraction
- Uses existing thread_parser.py for structure

Core principle: Trust MHonArc's threads.html for threading within months,
treat orphaned messages as new thread roots (no cross-month TEMP_ resolution).

Schema:
- messages: All message data including thread_id, depth, parent_message_id
- threads: Thread metadata (root info, counts, subjects)
"""

import sqlite3
import logging
import re
import html
import json
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional, Tuple, Set
from dataclasses import dataclass
from html.parser import HTMLParser

# NOTE: Replacing external thread parser dependency with an internal
# lightweight multi-page UL/LI parser modeled on new_thread_parser_fuck.py
# to ensure consistent continuation logic across paginated thread pages.

# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('data/processing.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


class MessageExtractor:
    """Extract message content using only X-comment headers (fail-fast approach)."""
    
    def __init__(self):
        self.rot13_table = str.maketrans(
            'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz',
            'NOPQRSTUVWXYZABCDEFGHIJKLMnopqrstuvwxyzabcdefghijklm'
        )
    
    def extract_message(self, file_path: Path, list_name: str, month: str) -> Optional[Dict]:
        """Extract message data from HTML file using X-comment headers only."""
        try:
            # Read file with encoding fallback
            try:
                content = file_path.read_text(encoding='utf-8', errors='ignore')
            except UnicodeDecodeError:
                content = file_path.read_text(encoding='latin-1', errors='ignore')
            
            # Extract X-comment headers (Section 10.1)
            headers = self._extract_x_headers(content)
            if not headers:
                logger.warning(f"No X-headers found in {file_path}")
                return None
            
            # Validate required fields
            required_fields = ['message-id', 'subject', 'date', 'from-r13']
            for field in required_fields:
                if field not in headers:
                    logger.warning(f"Missing required field {field} in {file_path}")
                    return None
            
            # Extract and validate message data
            message_data = self._process_headers(headers, file_path, list_name, month)
            if not message_data:
                return None
            
            # Extract body content
            body = self._extract_body(content)
            if not body:
                logger.warning(f"No body content found in {file_path}")
                return None
            
            message_data['body_clean_no_sig'] = body
            message_data['body_length'] = len(body)
            message_data['extraction_timestamp'] = datetime.now().isoformat()
            
            return message_data
            
        except Exception as e:
            logger.error(f"Error extracting message from {file_path}: {e}")
            return None
    
    def _extract_x_headers(self, content: str) -> Dict[str, str]:
        """Extract X-comment headers from HTML content."""
        headers = {}
        lines = content.split('\n')
        
        for i, line in enumerate(lines):
            if i > 100:  # Safety cap
                break
            
            line = line.strip()
            
            # Stop at body marker
            if '<!--X-Body-of-Message-->' in line:
                break
            
            # Match X-header pattern
            if line.startswith('<!--X-') and ':' in line and line.endswith('-->'):
                try:
                    # Extract field name and value
                    content_part = line[6:-3]  # Remove <!--X- and -->
                    if ':' not in content_part:
                        continue
                    
                    field_name, value = content_part.split(':', 1)
                    field_name = field_name.strip().lower()
                    value = value.strip()
                    
                    if field_name and value:
                        headers[field_name] = value
                        
                except Exception:
                    continue
        
        return headers
    
    def _process_headers(self, headers: Dict[str, str], file_path: Path, 
                        list_name: str, month: str) -> Optional[Dict]:
        """Process and validate header fields."""
        try:
            # Message ID (required)
            message_id = html.unescape(headers['message-id'])
            # Strip angle brackets if present
            message_id = message_id.strip('<>')
            if not message_id:
                return None
            
            # Subject (required)
            subject = html.unescape(headers['subject'])
            if not subject:
                return None
            
            # Sender (required, prefer from-r13)
            sender_raw = headers.get('from-r13', '')
            if not sender_raw:
                return None
            
            # ROT13 decode sender
            sender = sender_raw.translate(self.rot13_table)
            sender = html.unescape(sender)
            
            # Date (required)
            date_iso = self._parse_date(headers['date'])
            if not date_iso:
                return None
            
            # Validate month format
            if not re.match(r'^20\d{2}-\d{2}$', month):
                logger.error(f"Invalid month format: {month}")
                return None
            
            return {
                'message_id': message_id,
                'list_name': list_name,
                'month': month,
                'msg_file': file_path.name,
                'file_path': f"{list_name}/{month}/{file_path.name}",
                'subject': subject,
                'sender': sender,
                'date_iso': date_iso,
                'in_reply_to': None  # Deferred in MVP
            }
            
        except Exception as e:
            logger.error(f"Error processing headers for {file_path}: {e}")
            return None
    
    def _parse_date(self, date_str: str) -> Optional[str]:
        """Parse date string to ISO format."""
        if not date_str:
            return None
        
        # Unescape HTML entities first
        date_str = html.unescape(date_str)
        
        # Clean up common suffixes
        date_str = date_str.replace(' (UTC)', '').replace(' (GMT)', '')
        
        # Try common formats
        formats = [
            '%a, %d %b %Y %H:%M:%S %z',
            '%a, %d %b %Y %H:%M:%S %Z', 
            '%d %b %Y %H:%M:%S %z',
            '%a, %d %b %Y %H:%M:%S'
        ]
        
        for fmt in formats:
            try:
                dt = datetime.strptime(date_str, fmt)
                return dt.isoformat()
            except ValueError:
                continue
        
        logger.warning(f"Could not parse date: {date_str}")
        return None
    
    def _extract_body(self, content: str) -> Optional[str]:
        """Extract message body between X-Body markers."""
        start_marker = '<!--X-Body-of-Message-->'
        end_marker = '<!--X-Body-of-Message-End-->'
        
        start_idx = content.find(start_marker)
        if start_idx == -1:
            return None
        
        start_idx += len(start_marker)
        end_idx = content.find(end_marker, start_idx)
        if end_idx == -1:
            # Take rest of content if no end marker
            body_content = content[start_idx:]
        else:
            body_content = content[start_idx:end_idx]
        
        # Clean up the body
        body = self._clean_body(body_content)
        return body if body.strip() else None
    
    def _clean_body(self, body: str) -> str:
        """Clean body content and remove signatures."""
        if not body:
            return ""
        
        lines = body.split('\n')
        clean_lines = []
        
        for line in lines:
            # Stop at signature markers
            stripped = line.strip()
            if stripped == '--' or stripped == '-- ':
                break
            if re.match(r'^[-_=]{5,}$', stripped):
                break
            
            clean_lines.append(line)
        
        # Join and normalize line endings
        result = '\n'.join(clean_lines)
        
        # Remove trailing blank lines
        result = result.rstrip('\n')
        
        return result


# ---------------- Thread Parsing (Internal) -----------------

@dataclass
class ThreadNode:
    msg_num: int
    parent: int
    depth: int
    thread_root: int
    children: List[int]


class _ThreadHTMLParser(HTMLParser):
    """Stateful parser for a single page fragment after <!--TNAVEND-->."""

    def __init__(self):
        super().__init__()
        self.first_ul_seen = False
        self.ul_count = 0
        self.depth = 0
        self.in_li = False
        self.in_a = False
        self.nodes: Dict[int, ThreadNode] = {}
        self.order: List[int] = []
        self.last_msg_by_depth: Dict[int, int] = {}
        self.current_thread: Optional[int] = None
        self.stop = False
        self._last_added_msgid: Optional[int] = None
        self._a_text_buf: List[str] = []  # kept for parity; not used here

    def reset_for_fragment(self):
        self.first_ul_seen = False
        self.stop = False

    def handle_starttag(self, tag, attrs):
        if self.stop:
            return
        tag_l = tag.lower()
        attrs = dict(attrs)
        if tag_l == 'ul':
            if not self.first_ul_seen:
                self.first_ul_seen = True
                self.ul_count = 1
                # maintain existing depth baseline
            else:
                self.ul_count += 1
                self.depth += 1
        elif tag_l == 'li':
            self.in_li = True
        elif tag_l == 'a' and self.in_li:
            self.in_a = True
            href = attrs.get('href', '')
            m = re.search(r"(\d+)", href)
            if m:
                try:
                    msgid = int(m.group(1))
                except ValueError:
                    msgid = None
                if msgid is not None:
                    d = self.depth
                    if d == 0:
                        parent = 0
                        thread_id = msgid
                        self.current_thread = msgid
                    else:
                        if (d - 1) not in self.last_msg_by_depth:
                            logger.error(f"Missing parent at depth {d-1} for message {msgid}")
                        parent = self.last_msg_by_depth.get(d - 1, 0)
                        thread_id = self.current_thread or self.last_msg_by_depth.get(0, msgid)
                    node = ThreadNode(
                        msg_num=msgid,
                        parent=parent,
                        depth=d,
                        thread_root=thread_id,
                        children=[]
                    )
                    self.nodes[msgid] = node
                    self.order.append(msgid)
                    self.last_msg_by_depth[d] = msgid
                    self._last_added_msgid = msgid
                    if parent and parent in self.nodes:
                        self.nodes[parent].children.append(msgid)

    def handle_endtag(self, tag):
        if self.stop:
            return
        tag_l = tag.lower()
        if tag_l == 'ul' and self.first_ul_seen:
            self.ul_count -= 1
            if self.ul_count <= 0:
                self.stop = True
                return
            if self.depth > 0:
                self.depth -= 1
        elif tag_l == 'li':
            self.in_li = False
        elif tag_l == 'a':
            self.in_a = False
            self._last_added_msgid = None
            self._a_text_buf = []


def _find_threads_fragment(text: str) -> str:
    marker = '<!--TNAVEND-->'
    idx = text.find(marker)
    if idx == -1:
        return text
    start = text.find('<ul', idx)
    if start == -1:
        return text[idx:]
    return text[start:]


class MonthThreadParseResult:
    def __init__(self, nodes: Dict[int, ThreadNode], order: List[int]):
        self.nodes = nodes
        self.order = order
        self.roots: List[int] = [n.msg_num for n in nodes.values() if n.depth == 0]

    def thread_root_for(self, msg_num: int) -> Optional[int]:
        node = self.nodes.get(msg_num)
        if not node:
            return None
        return node.thread_root


class SimpleMonthThreadParser:
    """Multi-page month thread parser replicating continuation logic.

    Expected month directory layout (like MHonArc export):
      threads.html, thrd2.html, thrd3.html ... optional
    """

    def __init__(self, lists_base_dir: Path):
        self.lists_base_dir = lists_base_dir

    def parse_month(self, list_name: str, month: str) -> MonthThreadParseResult:
        month_dir = self.lists_base_dir / list_name / month
        pages: List[Path] = []
        first = month_dir / 'threads.html'
        if first.exists():
            pages.append(first)
        # gather thrdN.html
        for p in sorted(month_dir.iterdir()):
            m = re.match(r'thrd(\d+)\.html$', p.name.lower())
            if m:
                pages.append(p)
        if not pages:
            raise FileNotFoundError(f"No thread pages found in {month_dir}")

        parser = _ThreadHTMLParser()
        first_flag = True
        for page in pages:
            raw = page.read_text(encoding='utf-8', errors='replace')
            frag = _find_threads_fragment(raw)
            if first_flag:
                parser.feed(frag)
                first_flag = False
            else:
                parser.reset_for_fragment()
                parser.feed(frag)
        return MonthThreadParseResult(parser.nodes, parser.order)


def create_database_schema(db_path: Path):
    """Create the simplified two-table schema from Section 12."""
    logger.info(f"Creating database schema at {db_path}")
    
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    # Messages table - all message data including thread info
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS messages (
            message_id TEXT PRIMARY KEY,
            list_name TEXT NOT NULL,
            month TEXT NOT NULL,
            msg_file TEXT NOT NULL,
            file_path TEXT NOT NULL,
            thread_id TEXT NOT NULL,
            depth INTEGER DEFAULT 0,
            parent_message_id TEXT,
            subject TEXT,
            sender TEXT,
            date_iso TEXT,
            in_reply_to TEXT,
            body_clean_no_sig TEXT,
            body_length INTEGER,
            extraction_timestamp TEXT
        )
    ''')
    
    # Threads table - thread metadata
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS threads (
            thread_id TEXT PRIMARY KEY,
            root_message_id TEXT NOT NULL,
            list_name TEXT NOT NULL,
            month TEXT NOT NULL,
            subject TEXT,
            message_count INTEGER,
            first_date_iso TEXT,
            last_date_iso TEXT,
            months_active TEXT,
            extraction_timestamp TEXT
        )
    ''')
    
    # Processing errors table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS processing_errors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            error_type TEXT NOT NULL,
            file_path TEXT,
            message_id TEXT,
            error_message TEXT,
            severity TEXT DEFAULT 'ERROR'
        )
    ''')
    
    # Create indexes
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_messages_list_month ON messages(list_name, month)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_messages_thread ON messages(thread_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_threads_list_month ON threads(list_name, month)')
    
    conn.commit()
    conn.close()
    logger.info("Database schema created successfully")


def log_error(db_path: Path, error_type: str, file_path: str = None, 
              message_id: str = None, error_message: str = None, severity: str = 'ERROR'):
    """Log processing error to database."""
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    cursor.execute('''
        INSERT INTO processing_errors 
        (timestamp, error_type, file_path, message_id, error_message, severity)
        VALUES (?, ?, ?, ?, ?, ?)
    ''', (
        datetime.now().isoformat(),
        error_type,
        file_path,
        message_id,
        error_message,
        severity
    ))
    
    conn.commit()
    conn.close()


def process_month(list_name: str, month: str, lists_base_dir: Path, db_path: Path) -> Tuple[int, int]:
    """Process all messages for a single month."""
    logger.info(f"Processing {list_name}/{month}")
    
    month_dir = lists_base_dir / list_name / month
    if not month_dir.exists():
        logger.error(f"Month directory not found: {month_dir}")
        return 0, 0
    
    # Initialize extractors
    message_extractor = MessageExtractor()
    thread_parser = SimpleMonthThreadParser(lists_base_dir)
    
    # Parse thread structure for this month
    try:
        thread_result = thread_parser.parse_month(list_name, month)
        logger.info(f"Found {len(thread_result.nodes)} messages in {len(thread_result.roots)} threads (internal parser)")
    except Exception as e:
        logger.error(f"Failed to parse thread structure for {month}: {e}")
        log_error(db_path, 'thread_parse_failure', str(month_dir), error_message=str(e))
        return 0, 1
    
    # Process individual message files
    processed_messages = []
    errors = 0
    
    # Find all message files in msgs/ subdirectory
    msgs_dir = month_dir / 'msgs'
    if not msgs_dir.exists():
        logger.warning(f"Messages subdirectory not found: {msgs_dir}")
        return 0, 1
    
    msg_files = sorted(msgs_dir.glob('msg*.html'))
    logger.info(f"Found {len(msg_files)} message files")
    
    for msg_file in msg_files:
        try:
            # Extract message content
            message_data = message_extractor.extract_message(msg_file, list_name, month)
            if not message_data:
                errors += 1
                log_error(db_path, 'message_extraction_failed', str(msg_file))
                continue
            
            # Get thread structure info from parser
            msg_num = int(re.search(r'msg(\d+)\.html', msg_file.name).group(1))
            
            if msg_num in thread_result.nodes:
                node = thread_result.nodes[msg_num]
                message_data['thread_id'] = f"{list_name}-{month}-{node.msg_num:05d}"  # Simplified thread ID
                message_data['depth'] = node.depth
                message_data['parent_message_id'] = f"{list_name}-{month}-{node.parent:05d}" if node.parent else None
                
                # If this is a thread root, find the actual root message_id
                thread_root_num = thread_result.thread_root_for(msg_num)
                if thread_root_num:
                    message_data['thread_id'] = f"{list_name}-{month}-{thread_root_num:05d}"
            else:
                # Orphaned message - becomes its own thread root
                logger.warning(f"Message {msg_num} not found in thread structure, treating as root")
                message_data['thread_id'] = f"{list_name}-{month}-{msg_num:05d}"
                message_data['depth'] = 0
                message_data['parent_message_id'] = None
            
            processed_messages.append(message_data)
            
        except Exception as e:
            logger.error(f"Error processing {msg_file}: {e}")
            log_error(db_path, 'message_processing_error', str(msg_file), error_message=str(e))
            errors += 1
    
    if not processed_messages:
        logger.warning(f"No messages processed for {month}")
        return 0, errors
    
    # Store messages in database
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    try:
        # Insert messages
        for msg in processed_messages:
            cursor.execute('''
                INSERT OR REPLACE INTO messages 
                (message_id, list_name, month, msg_file, file_path, thread_id, depth, 
                 parent_message_id, subject, sender, date_iso, in_reply_to, 
                 body_clean_no_sig, body_length, extraction_timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                msg['message_id'], msg['list_name'], msg['month'], msg['msg_file'],
                msg['file_path'], msg['thread_id'], msg['depth'], msg['parent_message_id'],
                msg['subject'], msg['sender'], msg['date_iso'], msg['in_reply_to'],
                msg['body_clean_no_sig'], msg['body_length'], msg['extraction_timestamp']
            ))
        
        # Build thread summaries
        thread_summaries = {}
        for msg in processed_messages:
            thread_id = msg['thread_id']
            if thread_id not in thread_summaries:
                thread_summaries[thread_id] = {
                    'thread_id': thread_id,
                    'root_message_id': None,
                    'list_name': msg['list_name'],
                    'month': msg['month'],
                    'subject': msg['subject'],
                    'message_count': 0,
                    'dates': []
                }
            
            summary = thread_summaries[thread_id]
            summary['message_count'] += 1
            if msg['date_iso']:
                summary['dates'].append(msg['date_iso'])
            
            # Root message is the one with depth 0
            if msg['depth'] == 0:
                summary['root_message_id'] = msg['message_id']
                summary['subject'] = msg['subject']  # Use root subject
        
        # Insert thread summaries
        for thread_id, summary in thread_summaries.items():
            dates = summary['dates']
            first_date = min(dates) if dates else None
            last_date = max(dates) if dates else None
            
            # Ensure we have a root message ID, fallback to first message if needed
            if not summary['root_message_id']:
                # Find any message in this thread as fallback
                for msg in processed_messages:
                    if msg['thread_id'] == thread_id:
                        summary['root_message_id'] = msg['message_id']
                        break
            
            cursor.execute('''
                INSERT OR REPLACE INTO threads
                (thread_id, root_message_id, list_name, month, subject, 
                 message_count, first_date_iso, last_date_iso, months_active, extraction_timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                thread_id, summary['root_message_id'], summary['list_name'], 
                summary['month'], summary['subject'], summary['message_count'],
                first_date, last_date, json.dumps([summary['month']]), datetime.now().isoformat()
            ))
        
        conn.commit()
        logger.info(f"Stored {len(processed_messages)} messages in {len(thread_summaries)} threads")
        
    except Exception as e:
        logger.error(f"Database error for {month}: {e}")
        try:
            conn.rollback()
            conn.close()
            log_error(db_path, 'database_error', error_message=str(e))
        except Exception:
            pass  # Avoid cascade errors
        errors += 1
        return len(processed_messages), errors
    finally:
        if conn:
            conn.close()
    
    return len(processed_messages), errors


def main():
    """Main entry point for Phase 2 rebuild."""
    logger.info("Starting Phase 2 rebuild (build_database_v2)")
    
    # Configuration
    base_path = Path('.')
    db_path = base_path / 'data' / 'processing.db'
    lists_base_dir = base_path / 'data' / 'lists'
    
    # Ensure data directory exists
    db_path.parent.mkdir(parents=True, exist_ok=True)
    
    # Create database schema
    create_database_schema(db_path)
    
    # Process months sequentially from 2025-01
    list_name = 'debian-devel'
    list_dir = lists_base_dir / list_name
    
    if not list_dir.exists():
        logger.error(f"List directory not found: {list_dir}")
        return 1
    
    # Find all available months (sorted)
    months = sorted([d.name for d in list_dir.iterdir() 
                    if d.is_dir() and re.match(r'^202\d-\d{2}$', d.name)])
    
    logger.info(f"Found {len(months)} months to process: {months}")
    
    total_messages = 0
    total_errors = 0
    
    for month in months:
        message_count, error_count = process_month(list_name, month, lists_base_dir, db_path)
        total_messages += message_count
        total_errors += error_count
    
    # Final summary
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    cursor.execute("SELECT COUNT(*) FROM messages")
    final_message_count = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM threads")
    thread_count = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM processing_errors")
    logged_errors = cursor.fetchone()[0]
    
    conn.close()
    
    logger.info("Processing complete:")
    logger.info(f"  Messages processed: {total_messages}")
    logger.info(f"  Messages in database: {final_message_count}")
    logger.info(f"  Threads created: {thread_count}")
    logger.info(f"  Total errors: {total_errors}")
    logger.info(f"  Logged errors: {logged_errors}")
    
    return 0


if __name__ == '__main__':
    exit(main())