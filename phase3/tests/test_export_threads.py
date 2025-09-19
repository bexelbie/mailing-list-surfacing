#!/usr/bin/env python3
"""
Unit tests for Phase 3 export_threads.py functionality.

Tests tokenization, entity extraction, metric calculations, and schema validation.
"""

import unittest
import sqlite3
import json
import tempfile
from pathlib import Path
from datetime import datetime
import sys
import os

# Add scripts directory to path for imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))

try:
    from export_threads import ThreadExporter, CONFIG, STOPWORDS
except ImportError:
    # Fallback if spaCy isn't available
    import warnings
    warnings.warn("Could not import export_threads - may need spaCy installation")
    ThreadExporter = None


class TestThreadExporter(unittest.TestCase):
    """Test ThreadExporter functionality."""
    
    def setUp(self):
        """Set up test database and exporter."""
        if ThreadExporter is None:
            self.skipTest("ThreadExporter not available")
            
        # Create temporary database
        self.temp_db = tempfile.NamedTemporaryFile(delete=False, suffix='.db')
        self.db_path = Path(self.temp_db.name)
        self.temp_db.close()
        
        # Initialize database with test schema
        self._create_test_database()
        
        # Create exporter (without spaCy for unit tests)
        self.exporter = ThreadExporter(self.db_path, {'spacy_model': None})
        self.exporter.nlp = None  # Disable spaCy for pure unit tests
    
    def tearDown(self):
        """Clean up test database."""
        if hasattr(self, 'db_path') and self.db_path.exists():
            self.db_path.unlink()
    
    def _create_test_database(self):
        """Create test database with sample data."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Create tables (simplified schema)
        cursor.execute('''
            CREATE TABLE messages (
                message_id TEXT PRIMARY KEY,
                list_name TEXT NOT NULL,
                month TEXT NOT NULL,
                subject TEXT,
                sender TEXT,
                date_iso TEXT,
                in_reply_to TEXT,
                body_clean_no_sig TEXT,
                file_path TEXT
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE threads (
                thread_id TEXT PRIMARY KEY,
                root_message_id TEXT,
                subject TEXT,
                message_count INTEGER,
                months_active TEXT,
                is_complete BOOLEAN DEFAULT FALSE,
                is_temp BOOLEAN DEFAULT FALSE
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE thread_messages (
                thread_id TEXT,
                message_id TEXT,
                depth INTEGER DEFAULT 0,
                parent_message_id TEXT,
                PRIMARY KEY (thread_id, message_id)
            )
        ''')
        
        # Insert test data
        test_messages = [
            ('msg1', 'debian-devel', '2025-08', 'Test Subject', 'user@debian.org', 
             '2025-08-01T10:00:00Z', None, 'This is a test message about package foo-bar.', '/path/msg1.html'),
            ('msg2', 'debian-devel', '2025-08', 'Re: Test Subject', 'dev@debian.org',
             '2025-08-01T11:00:00Z', 'msg1', 'Good point about foo-bar package. Let me check the diff output.', '/path/msg2.html'),
            ('msg3', 'debian-devel', '2025-08', 'Re: Test Subject', 'user@debian.org',
             '2025-08-01T12:00:00Z', 'msg2', 'Here is the code:\n    def test():\n        pass\nEnd of code.', '/path/msg3.html')
        ]
        
        cursor.executemany('''
            INSERT INTO messages (message_id, list_name, month, subject, sender, date_iso, 
                                in_reply_to, body_clean_no_sig, file_path)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', test_messages)
        
        # Insert test thread
        cursor.execute('''
            INSERT INTO threads (thread_id, root_message_id, subject, message_count, 
                               months_active, is_complete, is_temp)
            VALUES ('msg1', 'msg1', 'Test Subject', 3, '["2025-08"]', TRUE, FALSE)
        ''')
        
        # Insert thread messages
        thread_messages = [
            ('msg1', 'msg1', 0, None),
            ('msg1', 'msg2', 1, 'msg1'),
            ('msg1', 'msg3', 2, 'msg2')
        ]
        
        cursor.executemany('''
            INSERT INTO thread_messages (thread_id, message_id, depth, parent_message_id)
            VALUES (?, ?, ?, ?)
        ''', thread_messages)
        
        conn.commit()
        conn.close()
    
    def test_preprocess_text(self):
        """Test text preprocessing functionality."""
        # Test quoted line removal
        text_with_quotes = "Normal line\n> Quoted line\nAnother normal line"
        result = self.exporter.preprocess_text(text_with_quotes)
        self.assertNotIn("Quoted line", result)
        self.assertIn("Normal line", result)
        
        # Test code block removal
        text_with_code = "Normal text\n    def function():\n        pass\nMore text"
        result = self.exporter.preprocess_text(text_with_code)
        self.assertNotIn("def function", result)
        self.assertIn("Normal text", result)
        
        # Test diff removal
        text_with_diff = "Some text\ndiff --git a/file\n--- a/file\n+++ b/file\nNormal line"
        result = self.exporter.preprocess_text(text_with_diff)
        self.assertNotIn("diff --git", result)
        self.assertIn("Normal line", result)
    
    def test_tokenize_text(self):
        """Test tokenization functionality."""
        text = "This is a test with foo-bar package and version 2.3.4"
        tokens = self.exporter.tokenize_text(text)
        
        # Check that tokens are lowercase
        self.assertTrue(all(t.islower() for t in tokens if t.isalpha()))
        
        # Check that stopwords are removed
        for stopword in STOPWORDS:
            self.assertNotIn(stopword, tokens)
        
        # Check that package names with hyphens are preserved
        self.assertIn("foo-bar", tokens)
        
        # Check that version numbers are preserved
        self.assertIn("2.3.4", tokens)
    
    def test_get_candidate_threads(self):
        """Test candidate thread retrieval."""
        thread_ids = self.exporter.get_candidate_threads('debian-devel', '2025-08')
        self.assertEqual(len(thread_ids), 1)
        self.assertEqual(thread_ids[0], 'msg1')
    
    def test_get_thread_metadata(self):
        """Test thread metadata retrieval."""
        metadata = self.exporter.get_thread_metadata('msg1')
        
        self.assertEqual(metadata['thread_id'], 'msg1')
        self.assertEqual(metadata['root_message_id'], 'msg1')
        self.assertEqual(metadata['subject'], 'Test Subject')
        self.assertEqual(metadata['message_count_db'], 3)
        self.assertEqual(metadata['months_active'], ['2025-08'])
        self.assertTrue(metadata['is_complete'])
        self.assertFalse(metadata['is_temp'])
    
    def test_get_thread_messages(self):
        """Test thread message retrieval."""
        month_messages, total_messages = self.exporter.get_thread_messages('msg1', '2025-08')
        
        # Should have 3 messages in both cases (all in same month)
        self.assertEqual(len(month_messages), 3)
        self.assertEqual(len(total_messages), 3)
        
        # Check message structure
        msg = month_messages[0]
        self.assertIn('message_id', msg)
        self.assertIn('body_clean_no_sig', msg)
        self.assertIn('depth', msg)
    
    def test_calculate_structural_metrics(self):
        """Test structural metrics calculation."""
        month_messages, total_messages = self.exporter.get_thread_messages('msg1', '2025-08')
        metrics = self.exporter.calculate_structural_metrics(month_messages, total_messages)
        
        # Check basic counts
        self.assertEqual(metrics['message_count_month'], 3)
        self.assertEqual(metrics['message_count_total'], 3)
        self.assertEqual(metrics['unique_participants_month'], 2)  # user@debian.org, dev@debian.org
        self.assertEqual(metrics['max_depth_month'], 2)
        
        # Check span calculation (12 hours = 0 days for test data)
        self.assertEqual(metrics['span_days_month'], 0)
        
        # Check date fields are present
        self.assertIsNotNone(metrics['first_message_date_iso_month'])
        self.assertIsNotNone(metrics['last_message_date_iso_month'])
    
    def test_calculate_tfidf_scores(self):
        """Test TF-IDF calculation."""
        month_messages, _ = self.exporter.get_thread_messages('msg1', '2025-08')
        
        # Create mock all_month_threads for TF-IDF calculation
        all_month_threads = {'msg1': month_messages}
        
        scores = self.exporter.calculate_tfidf_scores(month_messages, all_month_threads)
        
        # Should return some scored tokens
        self.assertGreater(len(scores), 0)
        
        # Check structure of token scores
        for token_obj in scores:
            self.assertIn('token', token_obj)
            self.assertIn('score', token_obj)
            self.assertIn('tf', token_obj)
            self.assertIn('idf', token_obj)
            self.assertIsInstance(token_obj['score'], float)
    
    def test_calculate_raw_scores(self):
        """Test raw score calculation."""
        metrics = {
            'message_count_month': 3,
            'unique_participants_month': 2,
            'max_depth_month': 2,
            'span_days_month': 1
        }
        
        top_tokens = [
            {'score': 0.5}, {'score': 0.3}, {'score': 0.2}
        ]
        
        raw_scores = self.exporter.calculate_raw_scores(metrics, top_tokens)
        
        # Check all scores are present
        expected_keys = ['size_score', 'participants_score', 'depth_score', 'span_score', 'keyword_score']
        for key in expected_keys:
            self.assertIn(key, raw_scores)
            self.assertIsInstance(raw_scores[key], (int, float))
        
        # Check specific calculations
        import math
        self.assertAlmostEqual(raw_scores['size_score'], math.log(4))  # log(3+1)
        self.assertEqual(raw_scores['participants_score'], 2)
        self.assertEqual(raw_scores['depth_score'], 2)
        self.assertAlmostEqual(raw_scores['span_score'], math.log(2))  # log(1+1)
        self.assertAlmostEqual(raw_scores['keyword_score'], 1.0)  # 0.5+0.3+0.2
    
    def test_create_message_map(self):
        """Test message map creation."""
        month_messages, total_messages = self.exporter.get_thread_messages('msg1', '2025-08')
        message_map = self.exporter.create_message_map(total_messages)
        
        # Should have entries for all messages
        self.assertEqual(len(message_map), 3)
        
        # Check structure
        for msg_id, msg_info in message_map.items():
            self.assertIn('file_path', msg_info)
            self.assertIn('date_iso', msg_info)
            self.assertIn('sender', msg_info)
    
    def test_debian_package_detection(self):
        """Test Debian package name detection in tokenization."""
        text = "Install foo-bar-dev package and check baz.conf configuration"
        tokens = self.exporter.tokenize_text(text)
        
        # Should preserve package-like names
        self.assertIn("foo-bar-dev", tokens)
        # Should preserve config files
        self.assertIn("baz.conf", tokens)


class TestSchemaValidation(unittest.TestCase):
    """Test JSONL output schema validation."""
    
    def test_thread_object_schema(self):
        """Test that thread objects have required fields."""
        # Sample thread object structure
        required_fields = [
            'thread_id', 'root_message_id', 'subject', 'list_name', 'month',
            'months_active', 'extraction_timestamp', 'metrics', 'raw_scores',
            'top_keywords', 'top_entities', 'full_thread_message_ids', 'message_map'
        ]
        
        # Sample thread object
        thread_obj = {
            'thread_id': 'test_thread',
            'root_message_id': 'msg1',
            'subject': 'Test Subject',
            'list_name': 'debian-devel',
            'month': '2025-08',
            'months_active': ['2025-08'],
            'first_message_date_iso_month': '2025-08-01T10:00:00Z',
            'last_message_date_iso_month': '2025-08-01T12:00:00Z',
            'first_message_date_iso_total': '2025-08-01T10:00:00Z',
            'last_message_date_iso_total': '2025-08-01T12:00:00Z',
            'extraction_timestamp': datetime.now().isoformat(),
            'metrics': {
                'message_count_month': 3,
                'message_count_total': 3,
                'unique_participants_month': 2,
                'unique_participants_total': 2,
                'max_depth_month': 2,
                'max_depth_total': 2,
                'span_days_month': 0,
                'span_days_total': 0
            },
            'raw_scores': {
                'size_score': 1.386,
                'participants_score': 2,
                'depth_score': 2,
                'span_score': 0,
                'keyword_score': 1.0
            },
            'top_keywords': [
                {'token': 'test', 'score': 0.5, 'tf': 0.1, 'idf': 5.0}
            ],
            'top_entities': [
                {'entity_text': 'debian', 'type': 'ORG', 'count': 2}
            ],
            'full_thread_message_ids': ['msg1', 'msg2', 'msg3'],
            'message_map': {
                'msg1': {'file_path': '/path/msg1.html', 'date_iso': '2025-08-01T10:00:00Z', 'sender': 'user@debian.org'}
            },
            'month_summary': {
                'total_messages_month': 10,
                'total_threads_month': 5,
                'avg_thread_size_month': 2.0,
                'median_thread_size_month': 2,
                'threads_ge_10_msgs': 0,
                'top_month_tokens': []
            }
        }
        
        # Validate all required fields are present
        for field in required_fields:
            self.assertIn(field, thread_obj, f"Missing required field: {field}")
        
        # Validate metrics structure
        required_metric_fields = [
            'message_count_month', 'message_count_total',
            'unique_participants_month', 'unique_participants_total',
            'max_depth_month', 'max_depth_total',
            'span_days_month', 'span_days_total'
        ]
        
        for field in required_metric_fields:
            self.assertIn(field, thread_obj['metrics'], f"Missing metric field: {field}")
        
        # Validate raw_scores structure
        required_score_fields = ['size_score', 'participants_score', 'depth_score', 'span_score', 'keyword_score']
        for field in required_score_fields:
            self.assertIn(field, thread_obj['raw_scores'], f"Missing raw score field: {field}")
        
        # Validate JSON serializability
        try:
            json.dumps(thread_obj)
        except (TypeError, ValueError) as e:
            self.fail(f"Thread object is not JSON serializable: {e}")


class TestSmokeTest(unittest.TestCase):
    """Integration smoke test if database exists."""
    
    def test_export_script_import(self):
        """Test that the export script can be imported."""
        try:
            import sys
            import os
            sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
            import export_threads
            self.assertTrue(hasattr(export_threads, 'ThreadExporter'))
            self.assertTrue(hasattr(export_threads, 'main'))
        except ImportError as e:
            self.fail(f"Could not import export_threads: {e}")
    
    def test_database_exists(self):
        """Test if the processing database exists (for smoke testing)."""
        db_path = Path(__file__).parent.parent / 'data' / 'processing.db'
        if db_path.exists():
            # If database exists, test that we can connect and basic schema is there
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()
            
            # Check that required tables exist
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tables = [row[0] for row in cursor.fetchall()]
            
            required_tables = ['messages', 'threads', 'thread_messages']
            for table in required_tables:
                self.assertIn(table, tables, f"Required table {table} not found in database")
            
            conn.close()
        else:
            self.skipTest("Processing database not found - run build_database.py first")


if __name__ == '__main__':
    unittest.main()