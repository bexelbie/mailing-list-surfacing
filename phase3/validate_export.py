#!/usr/bin/env python3
"""
JSONL Export Validation Script

Validates that exported JSONL files comply with the Phase 3 schema
as defined in scoring.md.
"""

import json
import argparse
import logging
from pathlib import Path
from typing import Dict, List, Any, Optional
from datetime import datetime


# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class JSONLValidator:
    """Validates JSONL export files against Phase 3 schema."""
    
    def __init__(self):
        self.errors = []
        self.warnings = []
        
    def validate_file(self, jsonl_path: Path) -> bool:
        """Validate a JSONL file. Returns True if valid."""
        logger.info(f"Validating {jsonl_path}")
        
        if not jsonl_path.exists():
            self.errors.append(f"File not found: {jsonl_path}")
            return False
        
        try:
            with open(jsonl_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
        except Exception as e:
            self.errors.append(f"Could not read file: {e}")
            return False
        
        if not lines:
            self.errors.append("File is empty")
            return False
        
        logger.info(f"Validating {len(lines)} thread objects")
        
        # Validate each line
        valid_threads = 0
        for i, line in enumerate(lines, 1):
            try:
                thread_obj = json.loads(line.strip())
                if self.validate_thread_object(thread_obj, i):
                    valid_threads += 1
            except json.JSONDecodeError as e:
                self.errors.append(f"Line {i}: Invalid JSON - {e}")
        
        # Summary validation
        success_rate = valid_threads / len(lines)
        logger.info(f"Validation complete: {valid_threads}/{len(lines)} threads valid ({success_rate:.1%})")
        
        if success_rate < 1.0:
            self.warnings.append(f"Only {success_rate:.1%} of threads are valid")
        
        return len(self.errors) == 0
    
    def validate_thread_object(self, thread_obj: Dict[str, Any], line_num: int) -> bool:
        """Validate a single thread object."""
        line_errors = []
        
        # Required top-level fields
        required_fields = [
            'thread_id', 'root_message_id', 'subject', 'list_name', 'month',
            'months_active', 'extraction_timestamp', 'metrics', 'raw_scores',
            'top_keywords', 'top_entities', 'full_thread_message_ids', 
            'message_map', 'month_summary'
        ]
        
        for field in required_fields:
            if field not in thread_obj:
                line_errors.append(f"Missing required field: {field}")
        
        # Validate specific field types and structures
        if 'thread_id' in thread_obj:
            if not isinstance(thread_obj['thread_id'], str) or not thread_obj['thread_id']:
                line_errors.append("thread_id must be non-empty string")
        
        if 'months_active' in thread_obj:
            if not isinstance(thread_obj['months_active'], list):
                line_errors.append("months_active must be a list")
        
        if 'extraction_timestamp' in thread_obj:
            try:
                datetime.fromisoformat(thread_obj['extraction_timestamp'].replace('Z', '+00:00'))
            except (ValueError, AttributeError):
                line_errors.append("extraction_timestamp must be valid ISO format")
        
        # Validate metrics structure
        if 'metrics' in thread_obj:
            self.validate_metrics(thread_obj['metrics'], line_errors)
        
        # Validate raw_scores structure  
        if 'raw_scores' in thread_obj:
            self.validate_raw_scores(thread_obj['raw_scores'], line_errors)
        
        # Validate top_keywords structure
        if 'top_keywords' in thread_obj:
            self.validate_keywords(thread_obj['top_keywords'], line_errors)
        
        # Validate top_entities structure
        if 'top_entities' in thread_obj:
            self.validate_entities(thread_obj['top_entities'], line_errors)
        
        # Validate message arrays
        if 'full_thread_message_ids' in thread_obj:
            if not isinstance(thread_obj['full_thread_message_ids'], list):
                line_errors.append("full_thread_message_ids must be a list")
        
        # Validate message_map structure
        if 'message_map' in thread_obj:
            self.validate_message_map(thread_obj['message_map'], line_errors)
        
        # Validate month_summary structure
        if 'month_summary' in thread_obj:
            self.validate_month_summary(thread_obj['month_summary'], line_errors)
        
        # Add line-specific errors
        for error in line_errors:
            self.errors.append(f"Line {line_num}: {error}")
        
        return len(line_errors) == 0
    
    def validate_metrics(self, metrics: Dict[str, Any], line_errors: List[str]) -> None:
        """Validate metrics structure."""
        required_metric_fields = [
            'message_count_month', 'message_count_total',
            'unique_participants_month', 'unique_participants_total',
            'max_depth_month', 'max_depth_total',
            'span_days_month', 'span_days_total'
        ]
        
        if not isinstance(metrics, dict):
            line_errors.append("metrics must be a dictionary")
            return
        
        for field in required_metric_fields:
            if field not in metrics:
                line_errors.append(f"Missing metric field: {field}")
            elif not isinstance(metrics[field], (int, float)):
                line_errors.append(f"Metric {field} must be numeric")
            elif metrics[field] < 0:
                line_errors.append(f"Metric {field} cannot be negative")
    
    def validate_raw_scores(self, raw_scores: Dict[str, Any], line_errors: List[str]) -> None:
        """Validate raw_scores structure."""
        required_score_fields = [
            'size_score', 'participants_score', 'depth_score', 
            'span_score', 'keyword_score'
        ]
        
        if not isinstance(raw_scores, dict):
            line_errors.append("raw_scores must be a dictionary")
            return
        
        for field in required_score_fields:
            if field not in raw_scores:
                line_errors.append(f"Missing raw score field: {field}")
            elif not isinstance(raw_scores[field], (int, float)):
                line_errors.append(f"Raw score {field} must be numeric")
            elif raw_scores[field] < 0:
                line_errors.append(f"Raw score {field} cannot be negative")
    
    def validate_keywords(self, keywords: List[Dict], line_errors: List[str]) -> None:
        """Validate top_keywords structure."""
        if not isinstance(keywords, list):
            line_errors.append("top_keywords must be a list")
            return
        
        for i, keyword in enumerate(keywords):
            if not isinstance(keyword, dict):
                line_errors.append(f"Keyword {i} must be a dictionary")
                continue
            
            required_keyword_fields = ['token', 'score', 'tf', 'idf']
            for field in required_keyword_fields:
                if field not in keyword:
                    line_errors.append(f"Keyword {i} missing field: {field}")
                elif field == 'token' and not isinstance(keyword[field], str):
                    line_errors.append(f"Keyword {i} token must be string")
                elif field != 'token' and not isinstance(keyword[field], (int, float)):
                    line_errors.append(f"Keyword {i} {field} must be numeric")
    
    def validate_entities(self, entities: List[Dict], line_errors: List[str]) -> None:
        """Validate top_entities structure."""
        if not isinstance(entities, list):
            line_errors.append("top_entities must be a list")
            return
        
        for i, entity in enumerate(entities):
            if not isinstance(entity, dict):
                line_errors.append(f"Entity {i} must be a dictionary")
                continue
            
            required_entity_fields = ['entity_text', 'type', 'count']
            for field in required_entity_fields:
                if field not in entity:
                    line_errors.append(f"Entity {i} missing field: {field}")
                elif field == 'count' and not isinstance(entity[field], int):
                    line_errors.append(f"Entity {i} count must be integer")
                elif field != 'count' and not isinstance(entity[field], str):
                    line_errors.append(f"Entity {i} {field} must be string")
                elif field == 'count' and entity[field] <= 0:
                    line_errors.append(f"Entity {i} count must be positive")
    
    def validate_message_map(self, message_map: Dict[str, Dict], line_errors: List[str]) -> None:
        """Validate message_map structure."""
        if not isinstance(message_map, dict):
            line_errors.append("message_map must be a dictionary")
            return
        
        for msg_id, msg_info in message_map.items():
            if not isinstance(msg_info, dict):
                line_errors.append(f"Message map entry {msg_id} must be dictionary")
                continue
            
            required_msg_fields = ['file_path', 'date_iso', 'sender']
            for field in required_msg_fields:
                if field not in msg_info:
                    line_errors.append(f"Message {msg_id} missing field: {field}")
    
    def validate_month_summary(self, month_summary: Dict[str, Any], line_errors: List[str]) -> None:
        """Validate month_summary structure."""
        if not isinstance(month_summary, dict):
            line_errors.append("month_summary must be a dictionary")
            return
        
        required_summary_fields = [
            'total_messages_month', 'total_threads_month', 
            'avg_thread_size_month', 'median_thread_size_month',
            'threads_ge_10_msgs', 'top_month_tokens'
        ]
        
        for field in required_summary_fields:
            if field not in month_summary:
                line_errors.append(f"Month summary missing field: {field}")
            elif field == 'top_month_tokens' and not isinstance(month_summary[field], list):
                line_errors.append("top_month_tokens must be a list")
            elif field != 'top_month_tokens' and not isinstance(month_summary[field], (int, float)):
                line_errors.append(f"Month summary {field} must be numeric")
    
    def print_report(self) -> None:
        """Print validation report."""
        print("\n" + "="*60)
        print("JSONL VALIDATION REPORT")
        print("="*60)
        
        if not self.errors and not self.warnings:
            print("✅ VALIDATION PASSED - No errors or warnings")
            return
        
        if self.errors:
            print(f"\n❌ ERRORS ({len(self.errors)}):")
            for error in self.errors:
                print(f"  • {error}")
        
        if self.warnings:
            print(f"\n⚠️  WARNINGS ({len(self.warnings)}):")
            for warning in self.warnings:
                print(f"  • {warning}")
        
        print(f"\nSUMMARY: {len(self.errors)} errors, {len(self.warnings)} warnings")
        print("="*60)


def main():
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(
        description='Validate Phase 3 JSONL export files',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python scripts/validate_export.py data/exports/2025-08-debian-devel.jsonl
  python scripts/validate_export.py data/exports/*.jsonl
        """
    )
    
    parser.add_argument('files', nargs='+', help='JSONL files to validate')
    parser.add_argument('--strict', action='store_true',
                       help='Treat warnings as errors')
    
    args = parser.parse_args()
    
    # Validate each file
    all_valid = True
    
    for file_pattern in args.files:
        files = list(Path('.').glob(file_pattern))
        
        if not files:
            logger.error(f"No files found matching: {file_pattern}")
            all_valid = False
            continue
        
        for file_path in files:
            validator = JSONLValidator()
            valid = validator.validate_file(file_path)
            
            if not valid:
                all_valid = False
            elif args.strict and validator.warnings:
                all_valid = False
            
            validator.print_report()
    
    if all_valid:
        logger.info("All files passed validation")
        return 0
    else:
        logger.error("Some files failed validation")
        return 1


if __name__ == '__main__':
    exit(main())