#!/usr/bin/env python3
"""
Phase 3: Thread Export Script

Export LLM-ready thread analysis from Phase 2 SQLite database.
Produces JSONL with structural metrics, keywords, and entities.

Based on scoring.md specification approved September 17, 2025.
"""

import sqlite3
import json
import argparse
import logging
import re
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional, Set, Tuple
from collections import Counter, defaultdict
import math
from bs4 import BeautifulSoup

# Optional spaCy import - will fail gracefully if not installed
try:
    import spacy
    SPACY_AVAILABLE = True
except ImportError:
    SPACY_AVAILABLE = False
    logging.warning("spaCy not available - entity extraction will be skipped")


# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


# Configuration from scoring.md
CONFIG = {
    'top_tokens_per_thread': 10,
    'top_entities_per_thread': 10,
    'spacy_model': 'en_core_web_md',
    'code_detection_patterns': [
        r'^diff\s',           # diff headers
        r'^---\s',            # patch markers
        r'^\+\+\+\s',         # patch markers
        r'^@@.*@@',           # patch hunks
        r'^\s{4,}',           # 4+ space indentation
        r'^[$#]\s',           # shell prompts
    ],
    'package_name_regex': r'^[a-z0-9][a-z0-9+.-]*$',
    'package_min_length': 3,
    'package_max_length': 64,
    'include_message_map': True
}

# English stopwords (basic set)
STOPWORDS = {
    'a', 'an', 'and', 'are', 'as', 'at', 'be', 'by', 'for', 'from', 'has', 
    'he', 'in', 'is', 'it', 'its', 'of', 'on', 'that', 'the', 'to', 'was', 
    'were', 'will', 'with', 'the', 'this', 'but', 'they', 'have', 'had', 
    'what', 'said', 'each', 'which', 'their', 'time', 'if', 'up', 'out', 
    'many', 'then', 'them', 'these', 'so', 'some', 'her', 'would', 'make', 
    'like', 'into', 'him', 'two', 'more', 'go', 'no', 'way', 'could', 'my', 
    'than', 'first', 'been', 'call', 'who', 'oil', 'sit', 'now', 'find', 
    'down', 'day', 'did', 'get', 'come', 'made', 'may', 'part'
}


class ThreadExporter:
    """Main class for exporting thread analysis."""
    
    def __init__(self, db_path: Path, config: Dict = None):
        self.db_path = db_path
        self.config = {**CONFIG, **(config or {})}
        self.nlp = None
        
        # Initialize spaCy if available
        if SPACY_AVAILABLE:
            try:
                self.nlp = spacy.load(self.config['spacy_model'])
                logger.info(f"Loaded spaCy model: {self.config['spacy_model']}")
            except OSError as e:
                logger.warning(f"Could not load spaCy model {self.config['spacy_model']}: {e}")
                logger.warning("Entity extraction will be skipped")
                self.nlp = None
    
    def get_candidate_threads(self, list_name: str, month: str) -> List[str]:
        """Get all thread IDs with activity in the target month."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT DISTINCT thread_id
            FROM messages
            WHERE list_name = ? AND month = ?
        ''', (list_name, month))
        
        thread_ids = [row[0] for row in cursor.fetchall()]
        conn.close()
        
        logger.info(f"Found {len(thread_ids)} candidate threads for {list_name}/{month}")
        return thread_ids
    
    def get_thread_metadata(self, thread_id: str) -> Dict:
        """Get basic thread metadata."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT thread_id, root_message_id, subject, message_count, 
                   months_active
            FROM threads
            WHERE thread_id = ?
        ''', (thread_id,))
        
        result = cursor.fetchone()
        conn.close()
        
        if not result:
            return {}
            
        return {
            'thread_id': result[0],
            'root_message_id': result[1], 
            'subject': result[2] or 'No Subject',
            'message_count_db': result[3],
            'months_active': json.loads(result[4]) if result[4] else [],
            'is_complete': True,  # Always true in simplified schema
            'is_temp': False     # Always false in simplified schema
        }
    
    def get_thread_messages(self, thread_id: str, month: str = None) -> Tuple[List[Dict], List[Dict]]:
        """
        Get thread messages, separated by month and total.
        Returns (month_messages, total_messages).
        """
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Get all messages in thread
        cursor.execute('''
            SELECT message_id, list_name, month, subject, sender,
                   date_iso, in_reply_to, body_clean_no_sig, file_path,
                   depth, parent_message_id
            FROM messages
            WHERE thread_id = ?
            ORDER BY date_iso
        ''', (thread_id,))
        
        all_messages = []
        for row in cursor.fetchall():
            all_messages.append({
                'message_id': row[0],
                'list_name': row[1],
                'month': row[2],
                'subject': row[3],
                'sender': row[4],
                'date_iso': row[5],
                'in_reply_to': row[6],
                'body_clean_no_sig': row[7] or '',
                'file_path': row[8],
                'depth': row[9] or 0,
                'parent_message_id': row[10]
            })
        
        conn.close()
        
        # Separate by month if specified
        if month:
            month_messages = [msg for msg in all_messages if msg['month'] == month]
        else:
            month_messages = all_messages
            
        return month_messages, all_messages
    
    def calculate_structural_metrics(self, month_messages: List[Dict], 
                                   total_messages: List[Dict]) -> Dict:
        """Calculate structural metrics for month and total."""
        
        def calc_metrics(messages: List[Dict]) -> Dict:
            if not messages:
                return {
                    'message_count': 0,
                    'unique_participants': 0,
                    'max_depth': 0,
                    'span_days': 0,
                    'first_message_date_iso': None,
                    'last_message_date_iso': None
                }
            
            # Basic counts
            message_count = len(messages)
            unique_participants = len(set(msg['sender'].lower() 
                                        for msg in messages 
                                        if msg['sender']))
            max_depth = max((msg['depth'] for msg in messages), default=0)
            
            # Date span calculation
            valid_dates = []
            for msg in messages:
                if msg['date_iso']:
                    try:
                        # Parse ISO date
                        dt = datetime.fromisoformat(msg['date_iso'].replace('Z', '+00:00'))
                        valid_dates.append(dt)
                    except (ValueError, TypeError):
                        continue
            
            if len(valid_dates) <= 1:
                span_days = 0
                first_date = last_date = valid_dates[0].isoformat() if valid_dates else None
            else:
                valid_dates.sort()
                span_days = (valid_dates[-1] - valid_dates[0]).days
                first_date = valid_dates[0].isoformat()
                last_date = valid_dates[-1].isoformat()
            
            return {
                'message_count': message_count,
                'unique_participants': unique_participants,
                'max_depth': max_depth,
                'span_days': span_days,
                'first_message_date_iso': first_date,
                'last_message_date_iso': last_date
            }
        
        month_metrics = calc_metrics(month_messages)
        total_metrics = calc_metrics(total_messages)
        
        # Combine with suffixes
        combined = {}
        for key, value in month_metrics.items():
            combined[f"{key}_month"] = value
        for key, value in total_metrics.items():
            combined[f"{key}_total"] = value
            
        return combined
    
    def preprocess_text(self, text: str) -> str:
        """Preprocess message text for tokenization."""
        if not text:
            return ""
        
        lines = text.split('\n')
        cleaned_lines = []
        
        for line in lines:
            # Skip quoted lines
            if line.strip().startswith('>'):
                continue
                
            # Skip code blocks
            is_code = False
            for pattern in self.config['code_detection_patterns']:
                if re.match(pattern, line):
                    is_code = True
                    break
            
            if not is_code:
                cleaned_lines.append(line)
        
        return ' '.join(cleaned_lines)
    
    def tokenize_text(self, text: str) -> List[str]:
        """Tokenize preprocessed text."""
        if not text:
            return []
        
        # Lowercase and basic cleanup
        text = text.lower()
        
        # Extract tokens (preserve hyphens and digits in package names)
        tokens = re.findall(r'\b[a-z0-9][a-z0-9+.-]*\b', text)
        
        # Filter stopwords and very short tokens
        filtered_tokens = []
        for token in tokens:
            if token not in STOPWORDS and len(token) >= 2:
                filtered_tokens.append(token)
        
        return filtered_tokens
    
    def calculate_tfidf_scores(self, thread_messages: List[Dict], 
                             all_month_threads: Dict[str, List[Dict]]) -> List[Dict]:
        """Calculate TF-IDF scores for thread tokens."""
        
        # Get all text for this thread
        thread_text = []
        for msg in thread_messages:
            processed = self.preprocess_text(msg['body_clean_no_sig'])
            thread_text.extend(self.tokenize_text(processed))
        
        if not thread_text:
            return []
        
        # Calculate TF for this thread
        thread_tf = Counter(thread_text)
        total_thread_tokens = len(thread_text)
        
        # Calculate document frequency across all month threads
        month_df = defaultdict(int)  # document frequency
        total_month_threads = len(all_month_threads)
        
        for other_thread_id, other_messages in all_month_threads.items():
            other_tokens = set()
            for msg in other_messages:
                processed = self.preprocess_text(msg['body_clean_no_sig'])
                other_tokens.update(self.tokenize_text(processed))
            
            for token in other_tokens:
                month_df[token] += 1
        
        # Calculate TF-IDF scores
        token_scores = []
        for token, tf_count in thread_tf.most_common():
            tf = tf_count / total_thread_tokens
            df = month_df[token]
            idf = math.log((total_month_threads + 1) / (df + 1))
            score = tf * idf
            
            token_scores.append({
                'token': token,
                'score': score,
                'tf': tf,
                'idf': idf
            })
        
        # Return top tokens
        token_scores.sort(key=lambda x: x['score'], reverse=True)
        return token_scores[:self.config['top_tokens_per_thread']]
    
    def extract_entities(self, thread_messages: List[Dict]) -> List[Dict]:
        """Extract named entities using spaCy and custom package detection."""
        if not self.nlp:
            return []
        
        # Combine all thread text
        all_text = []
        for msg in thread_messages:
            processed = self.preprocess_text(msg['body_clean_no_sig'])
            all_text.append(processed)
        
        combined_text = ' '.join(all_text)
        if not combined_text.strip():
            return []
        
        try:
            # Process with spaCy
            doc = self.nlp(combined_text)
            entity_counts = defaultdict(int)
            
            # Extract spaCy entities
            for ent in doc.ents:
                if ent.label_ in ['PERSON', 'ORG', 'GPE', 'PRODUCT', 'EVENT']:
                    entity_text = ent.text.strip()
                    if len(entity_text) >= 2:
                        entity_counts[(entity_text, ent.label_)] += 1
            
            # Add custom package detection
            package_regex = re.compile(self.config['package_name_regex'])
            tokens = self.tokenize_text(combined_text)
            
            for token in tokens:
                if (self.config['package_min_length'] <= len(token) <= self.config['package_max_length'] 
                    and package_regex.match(token)
                    and '-' in token):  # Likely package name
                    entity_counts[(token, 'PACKAGE')] += 1
            
            # Convert to output format
            entities = []
            for (entity_text, entity_type), count in entity_counts.items():
                entities.append({
                    'entity_text': entity_text,
                    'type': entity_type,
                    'count': count
                })
            
            # Sort by count and return top entities
            entities.sort(key=lambda x: x['count'], reverse=True)
            return entities[:self.config['top_entities_per_thread']]
            
        except Exception as e:
            logger.warning(f"Entity extraction failed: {e}")
            return []
    
    def calculate_raw_scores(self, metrics: Dict, top_tokens: List[Dict]) -> Dict:
        """Calculate raw component scores (no normalization)."""
        
        # Extract month metrics
        message_count_month = metrics.get('message_count_month', 0)
        unique_participants_month = metrics.get('unique_participants_month', 0)
        max_depth_month = metrics.get('max_depth_month', 0)
        span_days_month = metrics.get('span_days_month', 0)
        
        # Calculate raw scores
        size_score = math.log(message_count_month + 1)
        participants_score = unique_participants_month
        depth_score = max_depth_month
        span_score = math.log(span_days_month + 1)
        keyword_score = sum(token['score'] for token in top_tokens)
        
        return {
            'size_score': size_score,
            'participants_score': participants_score,
            'depth_score': depth_score,
            'span_score': span_score,
            'keyword_score': keyword_score
        }
    
    def create_message_map(self, total_messages: List[Dict]) -> Dict:
        """Create message_id -> metadata mapping."""
        if not self.config['include_message_map']:
            return {}
        
        message_map = {}
        for msg in total_messages:
            message_map[msg['message_id']] = {
                'file_path': msg['file_path'],
                'date_iso': msg['date_iso'],
                'sender': msg['sender']
            }
        
        return message_map

    def extract_visible_lines_from_html(self, file_path: str) -> List[str]:
        """Given a file path under data/lists, parse HTML and return visible non-quoted lines."""
        try:
            path = Path('data/lists') / file_path
            if not path.exists():
                return []

            with open(path, 'r', encoding='utf-8', errors='replace') as hf:
                soup = BeautifulSoup(hf, 'html.parser')

            lines = []
            # Collect text from divs and pre tags, skipping quoted containers
            for tag in soup.find_all(['div', 'pre']):
                classes = tag.get('class') or []
                if any('gmail_quote' in c or 'quote' in c for c in classes):
                    continue
                text = tag.get_text(separator='\n').strip()
                if not text:
                    continue
                for ln in text.splitlines():
                    ln = ln.strip()
                    if not ln:
                        continue
                    # Skip lines starting with typical quoting markers
                    if ln.startswith('>') or ln.startswith('|'):
                        continue
                    lines.append(ln)

            return lines
        except Exception:
            return []

    def extract_visible_lines_from_text(self, text: str) -> List[str]:
        """Extract visible, non-quoted lines from cleaned message text (body_clean_no_sig).

        This mirrors the intent of extract_visible_lines_from_html but operates on the
        already-cleaned text stored in the DB (no HTML parsing or file access).
        """
        if not text:
            return []

        # If the cleaned body still contains HTML tags (some cleaners preserve markup),
        # strip simple tags to expose single-line commands like "<div>unsubscribe</div>".
        # We avoid a full parser here for performance; this is a lightweight cleanup.
        # Remove common tag sequences and replace <br> with newlines.
        text = re.sub(r'<br\s*/?>', '\n', text, flags=re.IGNORECASE)
        text = re.sub(r'<[^>]+>', '', text)

        lines = []
        for raw in text.splitlines():
            ln = raw.strip()
            if not ln:
                continue
            # Skip obvious quoted markers
            if ln.startswith('>') or ln.startswith('|'):
                continue

            # Skip lines that look like code per config patterns
            is_code = False
            for pattern in self.config['code_detection_patterns']:
                if re.match(pattern, ln):
                    is_code = True
                    break
            if is_code:
                continue

            lines.append(ln)

        return lines
    
    def export_thread(self, thread_id: str, list_name: str, month: str,
                     all_month_threads: Dict[str, List[Dict]]) -> Optional[Dict]:
        """Export single thread to dict format."""
        try:
            # Get thread metadata
            metadata = self.get_thread_metadata(thread_id)
            if not metadata:
                logger.warning(f"No metadata found for thread {thread_id}")
                return None
            
            # Get messages
            month_messages, total_messages = self.get_thread_messages(thread_id, month)
            
            if not month_messages:
                logger.warning(f"No messages in {month} for thread {thread_id}")
                return None
            
            # Calculate structural metrics
            metrics = self.calculate_structural_metrics(month_messages, total_messages)
            
            # Calculate keyword scores
            top_tokens = self.calculate_tfidf_scores(month_messages, all_month_threads)
            
            # Extract entities
            top_entities = self.extract_entities(month_messages)
            
            # Calculate raw scores
            raw_scores = self.calculate_raw_scores(metrics, top_tokens)
            
            # Create message map
            message_map = self.create_message_map(total_messages)
            
            # Full thread message IDs
            full_thread_message_ids = [msg['message_id'] for msg in total_messages]
            
            # Build final thread object
            thread_obj = {
                'thread_id': thread_id,
                'root_message_id': metadata['root_message_id'],
                'subject': metadata['subject'],
                'list_name': list_name,
                'month': month,
                'months_active': metadata['months_active'],
                'first_message_date_iso_month': metrics['first_message_date_iso_month'],
                'last_message_date_iso_month': metrics['last_message_date_iso_month'],
                'first_message_date_iso_total': metrics['first_message_date_iso_total'],
                'last_message_date_iso_total': metrics['last_message_date_iso_total'],
                'extraction_timestamp': datetime.now().isoformat(),
                'metrics': {
                    'message_count_month': metrics['message_count_month'],
                    'message_count_total': metrics['message_count_total'],
                    'unique_participants_month': metrics['unique_participants_month'],
                    'unique_participants_total': metrics['unique_participants_total'],
                    'max_depth_month': metrics['max_depth_month'],
                    'max_depth_total': metrics['max_depth_total'],
                    'span_days_month': metrics['span_days_month'],
                    'span_days_total': metrics['span_days_total']
                },
                'raw_scores': raw_scores,
                'top_keywords': top_tokens,
                'top_entities': top_entities,
                'full_thread_message_ids': full_thread_message_ids,
                'message_map': message_map
            }
            # Extract plain text snippets and detect mailing-list commands for the first message
            try:
                plain_snippets = []
                message_flags = {}
                # Determine first message id and file path
                first_mid = None
                if full_thread_message_ids:
                    first_mid = full_thread_message_ids[0]
                elif message_map:
                    first_mid = next(iter(message_map.keys()))

                if first_mid:
                    # Use the cleaned text from the DB (body_clean_no_sig) rather than
                    # re-reading and parsing the raw HTML. This keeps Phase 3 self-
                    # contained and avoids extra I/O.
                    first_msg = next((m for m in total_messages if m['message_id'] == first_mid), None)
                    if first_msg:
                        body_text = first_msg.get('body_clean_no_sig') or ''
                        plain_snippets = self.extract_visible_lines_from_text(body_text)

                # Save snippets (may be empty)
                thread_obj['plain_text_snippets'] = plain_snippets

                # Simple mailing-list command detector (conservative)
                cmd_patterns = [r'^unsubscribe\b', r'^remove me\b', r'^help\b', r'^subscribe\b']
                short_ack_patterns = [r'^\+1$', r'^thanks$', r'^thank you$', r'^removed$']

                for ln in plain_snippets:
                    clean = ln.strip().lower()
                    # exact short matches or anchored commands
                    if any(re.match(p, clean) for p in cmd_patterns):
                        message_flags['mailing_list_command'] = {'matched_text': clean, 'rule': 'one-line-command', 'confidence': 'high', 'message_id': first_mid}
                        break
                    if len(clean.split()) <= 3 and any(re.match(p, clean) for p in short_ack_patterns):
                        message_flags['mailing_list_command'] = {'matched_text': clean, 'rule': 'short-ack', 'confidence': 'medium', 'message_id': first_mid}
                        break

                thread_obj['message_flags'] = message_flags
            except Exception:
                thread_obj['plain_text_snippets'] = []
                thread_obj['message_flags'] = {}
            
            return thread_obj
            
        except Exception as e:
            logger.error(f"Failed to export thread {thread_id}: {e}")
            return None
    
    def calculate_month_summary(self, list_name: str, month: str, 
                              all_threads: List[Dict]) -> Dict:
        """Calculate month-level summary statistics."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Basic month stats
        cursor.execute('''
            SELECT COUNT(*) FROM messages
            WHERE list_name = ? AND month = ?
        ''', (list_name, month))
        total_messages_month = cursor.fetchone()[0]
        
        total_threads_month = len(all_threads)
        
        if total_threads_month > 0:
            thread_sizes = [t['metrics']['message_count_month'] for t in all_threads]
            avg_thread_size_month = sum(thread_sizes) / len(thread_sizes)
            median_thread_size_month = sorted(thread_sizes)[len(thread_sizes) // 2]
            threads_ge_10_msgs = sum(1 for size in thread_sizes if size >= 10)
        else:
            avg_thread_size_month = 0
            median_thread_size_month = 0
            threads_ge_10_msgs = 0
        
        # Top month tokens (aggregate across all threads)
        all_month_tokens = defaultdict(float)
        for thread in all_threads:
            for token_obj in thread['top_keywords']:
                all_month_tokens[token_obj['token']] += token_obj['score']
        
        top_month_tokens = []
        for token, total_score in sorted(all_month_tokens.items(), 
                                       key=lambda x: x[1], reverse=True)[:20]:
            top_month_tokens.append({
                'token': token,
                'total_score': total_score
            })
        
        conn.close()
        
        return {
            'total_messages_month': total_messages_month,
            'total_threads_month': total_threads_month,
            'avg_thread_size_month': avg_thread_size_month,
            'median_thread_size_month': median_thread_size_month,
            'threads_ge_10_msgs': threads_ge_10_msgs,
            'top_month_tokens': top_month_tokens
        }
    
    def export_month(self, list_name: str, month: str, output_path: Path) -> bool:
        """Export all threads for a month to JSONL."""
        logger.info(f"Starting export for {list_name}/{month}")
        
        # Get all candidate threads
        thread_ids = self.get_candidate_threads(list_name, month)
        if not thread_ids:
            logger.warning(f"No threads found for {list_name}/{month}")
            return False
        
        # Pre-load all month thread messages for TF-IDF calculation
        all_month_threads = {}
        for thread_id in thread_ids:
            month_messages, _ = self.get_thread_messages(thread_id, month)
            all_month_threads[thread_id] = month_messages
        
        # Export each thread
        exported_threads = []
        errors = 0
        
        for i, thread_id in enumerate(thread_ids):
            logger.info(f"Processing thread {i+1}/{len(thread_ids)}: {thread_id}")
            
            thread_obj = self.export_thread(thread_id, list_name, month, all_month_threads)
            if thread_obj:
                exported_threads.append(thread_obj)
            else:
                errors += 1
        
        if not exported_threads:
            logger.error("No threads successfully exported")
            return False
        
        # Calculate month summary
        month_summary = self.calculate_month_summary(list_name, month, exported_threads)
        
        # Add month summary to each thread
        for thread_obj in exported_threads:
            thread_obj['month_summary'] = month_summary
        
        # Write JSONL
        output_path.parent.mkdir(parents=True, exist_ok=True)
        
        with open(output_path, 'w', encoding='utf-8') as f:
            for thread_obj in exported_threads:
                json.dump(thread_obj, f, ensure_ascii=False)
                f.write('\n')
        
        logger.info(f"Export complete: {len(exported_threads)} threads written to {output_path}")
        logger.info(f"Errors: {errors}")
        
        return True


def main():
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(
        description='Export LLM-ready thread analysis from Phase 2 database',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python scripts/export_threads.py --month 2025-08 --list debian-devel
  python scripts/export_threads.py --month 2025-08 --list debian-devel --output custom.jsonl
  python scripts/export_threads.py --month 2025-08 --list debian-devel --top-tokens 15
        """
    )
    
    parser.add_argument('--month', required=True,
                       help='Target month (YYYY-MM format, e.g., 2025-08)')
    parser.add_argument('--list', required=True,
                       help='Mailing list name (e.g., debian-devel)')
    parser.add_argument('--output', 
                       help='Output JSONL file path (default: data/exports/{month}-{list}.jsonl)')
    parser.add_argument('--top-tokens', type=int, default=10,
                       help='Number of top tokens per thread (default: 10)')
    parser.add_argument('--top-entities', type=int, default=10,
                       help='Number of top entities per thread (default: 10)')
    parser.add_argument('--db-path', default='data/processing.db',
                       help='Path to SQLite database (default: data/processing.db)')
    
    args = parser.parse_args()
    
    # Validate inputs
    if not re.match(r'^\d{4}-\d{2}$', args.month):
        logger.error("Month must be in YYYY-MM format (e.g., 2025-08)")
        return 1
    
    db_path = Path(args.db_path)
    if not db_path.exists():
        logger.error(f"Database not found: {db_path}")
        return 1
    
    # Set output path
    if args.output:
        output_path = Path(args.output)
    else:
        output_path = Path(f'data/exports/{args.month}-{args.list}.jsonl')
    
    # Update config with CLI args
    config = {
        'top_tokens_per_thread': args.top_tokens,
        'top_entities_per_thread': args.top_entities
    }
    
    # Initialize exporter and run
    exporter = ThreadExporter(db_path, config)
    
    success = exporter.export_month(args.list, args.month, output_path)
    return 0 if success else 1


if __name__ == '__main__':
    exit(main())