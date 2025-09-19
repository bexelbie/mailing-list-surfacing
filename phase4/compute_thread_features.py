#!/usr/bin/env python3
"""
Phase 4: Thread Feature Derivation & Candidate Selection

Converts raw Phase 3 export metrics into higher-order semantic features and 
prepares enriched candidate data for Phase 5 LLM processing.

Based on architecture.md specification - Simplified MVP approach.
"""

import argparse
import json
import logging
import math
import re
import yaml
import sys
import os
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple, Any

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

# Import package validator
from phase4.package_validator import DebianPackageValidator

# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class Phase4Processor:
    """Main processor for Phase 4 feature derivation and candidate selection."""
    
    def __init__(self, month: str, list_name: str, prior_month: Optional[str] = None):
        self.month = month
        self.list_name = list_name
        self.prior_month = prior_month
        
        # Configuration
        self.config = {}
        self.ms_terms = {}
        self.governance_terms = []
        self.adversarial_terms = {}
        
        # Package validator for filtering false positive PACKAGE entities
        self.package_validator = DebianPackageValidator()
        
        # Data
        self.threads = []
        self.prior_month_threads = []
        
        # Statistics for percentile calculations
        self.month_stats = {}
        
        self._load_configuration()
        
    def _load_configuration(self):
        """Load configuration files from data/_configs/"""
        config_dir = Path("data/_configs")
        
        try:
            # Load Microsoft relevance terms
            with open(config_dir / "ms_relevance_terms.yaml", 'r') as f:
                self.ms_terms = yaml.safe_load(f)
                
            # Load governance terms
            with open(config_dir / "governance_terms.yaml", 'r') as f:
                governance_config = yaml.safe_load(f)
                self.governance_terms = [term.lower() for term in governance_config['terms']]
                
            # Load adversarial terms
            with open(config_dir / "adversarial_terms.yaml", 'r') as f:
                self.adversarial_terms = yaml.safe_load(f)
                
            logger.info("Configuration loaded successfully")
            logger.info(f"MS terms: {len(self.ms_terms.get('explicit_terms', []))} explicit, "
                       f"{len(self.ms_terms.get('infrastructure_terms', []))} infrastructure")
            logger.info(f"Governance terms: {len(self.governance_terms)}")
            logger.info(f"Adversarial terms: {len(self.adversarial_terms.get('tokens', []))}")
            
        except Exception as e:
            logger.error(f"Failed to load configuration: {e}")
            raise
    
    def load_phase3_export(self) -> List[Dict]:
        """Load Phase 3 export JSONL file into memory."""
        export_path = Path(f"data/exports/{self.month}-{self.list_name}.jsonl")
        
        if not export_path.exists():
            raise FileNotFoundError(f"Phase 3 export not found: {export_path}")
            
        threads = []
        try:
            with open(export_path, 'r', encoding='utf-8') as f:
                for line_num, line in enumerate(f, 1):
                    if line.strip():
                        try:
                            thread = json.loads(line)
                            threads.append(thread)
                        except json.JSONDecodeError as e:
                            logger.warning(f"Skipping malformed JSON at line {line_num}: {e}")
                            
            logger.info(f"Loaded {len(threads)} threads from Phase 3 export")
            return threads
            
        except Exception as e:
            logger.error(f"Failed to load Phase 3 export: {e}")
            raise
    
    def load_prior_month_export(self) -> List[Dict]:
        """Load prior month Phase 3 export for novelty comparison (optional)."""
        if not self.prior_month:
            logger.info("No prior month specified for novelty comparison")
            return []
            
        export_path = Path(f"data/exports/{self.prior_month}-{self.list_name}.jsonl")
        
        if not export_path.exists():
            logger.warning(f"Prior month export not found: {export_path}")
            return []
            
        try:
            threads = []
            with open(export_path, 'r', encoding='utf-8') as f:
                for line_num, line in enumerate(f, 1):
                    if line.strip():
                        try:
                            thread = json.loads(line)
                            threads.append(thread)
                        except json.JSONDecodeError as e:
                            logger.warning(f"Skipping malformed JSON in prior month at line {line_num}: {e}")
                            
            logger.info(f"Loaded {len(threads)} threads from prior month ({self.prior_month})")
            return threads
            
        except Exception as e:
            logger.warning(f"Failed to load prior month export: {e}")
            return []
    
    def compute_engagement_score(self, thread: Dict) -> float:
        """
        Compute simplified engagement score.
        Formula: ln(1 + message_count_month) * (unique_participants_month ^ 0.7)
        """
        try:
            metrics = thread.get('metrics', {})
            msg_count = metrics.get('message_count_month', 0)
            participants = metrics.get('unique_participants_month', 1)
            
            if msg_count <= 0:
                return 0.0
                
            engagement = math.log(1 + msg_count) * (participants ** 0.7)
            return round(engagement, 3)
            
        except Exception as e:
            logger.warning(f"Error computing engagement score for thread {thread.get('thread_id')}: {e}")
            return 0.0
    
    def detect_microsoft_relevance(self, thread: Dict) -> Tuple[bool, bool, float]:
        """
        Detect Microsoft relevance using keyword matching.
        Returns: (explicit_ms_flag, infra_relevance_flag, ms_relevance_score)
        """
        try:
            # Get text content to search
            subject = thread.get('subject', '').lower()
            top_keywords = thread.get('top_keywords', [])
            top_entities = thread.get('top_entities', [])
            
            # Create searchable text from keywords and entities
            keyword_text = ' '.join([kw.get('token', '') for kw in top_keywords])
            entity_text = ' '.join([ent.get('entity_text', '') for ent in top_entities])
            search_text = f"{subject} {keyword_text} {entity_text}".lower()
            
            # Check for explicit Microsoft terms
            explicit_terms = [term.lower() for term in self.ms_terms.get('explicit_terms', [])]
            explicit_ms_flag = any(term in search_text for term in explicit_terms)
            
            # Check for infrastructure relevance
            infra_terms = [term.lower() for term in self.ms_terms.get('infrastructure_terms', [])]
            infra_matches = sum(1 for term in infra_terms if term in search_text)
            infra_relevance_flag = infra_matches >= 2
            
            # Compute relevance score
            ms_relevance_score = float(explicit_ms_flag) + 0.5 * float(infra_relevance_flag)
            
            return explicit_ms_flag, infra_relevance_flag, ms_relevance_score
            
        except Exception as e:
            logger.warning(f"Error detecting Microsoft relevance for thread {thread.get('thread_id')}: {e}")
            return False, False, 0.0
    
    def detect_governance_flags(self, thread: Dict) -> Tuple[bool, bool]:
        """
        Detect governance and decision flags using term matching.
        Returns: (governance_flag, decision_flag)
        """
        try:
            # Get text content
            subject = thread.get('subject', '').lower()
            top_keywords = thread.get('top_keywords', [])
            keyword_text = ' '.join([kw.get('token', '') for kw in top_keywords])
            search_text = f"{subject} {keyword_text}".lower()
            
            # Check for governance terms
            governance_flag = any(term in search_text for term in self.governance_terms)
            
            # Check for decision indicators using regex patterns
            decision_patterns = [
                r'\bdecided\b', r'\bwill adopt\b', r'\bconsensus\b', 
                r'\bplan to\b', r'\bwill remove\b', r'\bdropping\b',
                r'\bfinalize\b', r'\bmoving forward with\b'
            ]
            
            decision_flag = any(re.search(pattern, search_text, re.IGNORECASE) 
                              for pattern in decision_patterns)
            
            return governance_flag, decision_flag
            
        except Exception as e:
            logger.warning(f"Error detecting governance flags for thread {thread.get('thread_id')}: {e}")
            return False, False
    
    def detect_package_thread_flag(self, thread: Dict) -> bool:
        """
        Detect if thread is package/ecosystem related using validated PACKAGE entities.
        Returns True if valid PACKAGE entity count >= 3 OR subject has transition keywords.
        """
        try:
            # Get and validate PACKAGE entities
            top_entities = thread.get('top_entities', [])
            package_entities = [ent for ent in top_entities if ent.get('type') == 'PACKAGE']
            
            # Filter out false positives using package validator
            valid_package_entities = self.package_validator.validate_entities(package_entities)
            valid_package_count = len(valid_package_entities)
            
            if valid_package_count >= 3:
                return True
                
            # Check subject for transition keywords
            subject = thread.get('subject', '').lower()
            transition_patterns = [
                r'\btransition\b', r'\bdeprecate?\b', r'\bremov\w*\b',
                r'\brename\b', r'\babi\b', r'\bmigration\b'
            ]
            
            return any(re.search(pattern, subject, re.IGNORECASE) 
                      for pattern in transition_patterns)
            
        except Exception as e:
            logger.warning(f"Error detecting package thread flag for thread {thread.get('thread_id')}: {e}")
            return False
    
    def compute_contentious_flag(self, thread: Dict) -> bool:
        """
        Detect contentious discussions.
        Returns True if (reply_velocity_peak >= 4 OR max_depth_month >= 6) 
        AND adversarial_term_ratio >= 0.02
        """
        try:
            metrics = thread.get('metrics', {})
            max_depth = metrics.get('max_depth_month', 0)
            
            # For MVP, we'll estimate reply velocity from message count and span
            msg_count = metrics.get('message_count_month', 0)
            span_days = metrics.get('span_days_month', 1)
            reply_velocity_peak = msg_count / max(span_days, 1) * 24  # Rough estimate
            
            # Check burst activity threshold
            burst_activity = reply_velocity_peak >= 4 or max_depth >= 6
            
            if not burst_activity:
                return False
                
            # Compute adversarial term ratio
            top_keywords = thread.get('top_keywords', [])
            keyword_tokens = [kw.get('token', '') for kw in top_keywords]
            
            adversarial_tokens = [term.lower() for term in self.adversarial_terms.get('tokens', [])]
            adversarial_hits = sum(1 for token in keyword_tokens 
                                 if token.lower() in adversarial_tokens)
            
            total_tokens = len(keyword_tokens)
            adversarial_ratio = adversarial_hits / max(total_tokens, 1)
            
            return adversarial_ratio >= 0.02
            
        except Exception as e:
            logger.warning(f"Error computing contentious flag for thread {thread.get('thread_id')}: {e}")
            return False
    
    def compute_novelty_score(self, thread: Dict) -> Tuple[int, List[str]]:
        """
        Compute novelty score based on high IDF tokens absent from prior month.
        Returns: (novelty_score, novelty_terms)
        """
        try:
            top_keywords = thread.get('top_keywords', [])

            if not top_keywords:
                return 0, []

            # Get month-level IDF statistics
            month_summary = thread.get('month_summary', {})
            top_month_tokens = month_summary.get('top_month_tokens', [])

            if not top_month_tokens:
                return 0, []

            # Compute IDF statistics for the month
            idf_values = [token.get('idf', 0) for kw in top_keywords
                          for token in top_month_tokens
                          if token.get('token') == kw.get('token')]

            if not idf_values:
                return 0, []

            idf_median = sorted(idf_values)[len(idf_values) // 2]
            idf_mean = sum(idf_values) / len(idf_values)
            idf_std = math.sqrt(sum((x - idf_mean) ** 2 for x in idf_values) / len(idf_values))
            idf_threshold = idf_median + idf_std

            # Find high IDF tokens
            high_idf_tokens = []
            for kw in top_keywords:
                token = kw.get('token', '')
                idf = kw.get('idf', 0)

                if idf >= idf_threshold:
                    high_idf_tokens.append(token.lower())

            # If we have prior month data, filter out tokens that appeared there
            novelty_terms = high_idf_tokens
            if self.prior_month_threads:
                prior_tokens = set()
                for prior_thread in self.prior_month_threads:
                    prior_keywords = prior_thread.get('top_keywords', [])
                    for kw in prior_keywords:
                        prior_tokens.add(kw.get('token', '').lower())

                novelty_terms = [token for token in high_idf_tokens
                                 if token not in prior_tokens]

            return len(novelty_terms), novelty_terms

        except Exception as e:
            logger.warning(f"Error computing novelty score for thread {thread.get('thread_id')}: {e}")
            return 0, []

    def detect_mailing_list_command(self, thread: Dict) -> Optional[Dict]:
        """
        Detect common mailing-list commands or mis-sent one-line replies.

        Rules (MVP): look for short, standalone lines (non-quoted) or
        short quoted replies that contain commands like:
          - unsubscribe
          - remove me
          - help
          - subscribe
          - +1 / thanks / removed

        Returns a dict with code/message/detail when matched, otherwise None.
        """
        try:
            # We'll inspect top_keywords and subject as proxies for message text when
            # full HTML is not loaded here. Prefer message_map snippets if available.
            # Phase 3 export preserves the message_map with file paths; if the parser
            # had extracted plain-text bodies into a future field, prefer that.
            # For now, fall back to scanning top_keywords tokens and subject lines
            # for short matching patterns which commonly appear in single-line commands.

            # Phase 3 now provides message_flags and plain_text_snippets. Consume them
            message_flags = thread.get('message_flags', {}) or {}
            if 'mailing_list_command' in message_flags:
                mf = message_flags['mailing_list_command']
                return {'code': 'mailing_list_command', 'message': f"Mailing-list command detected ({mf.get('rule')})", 'detail': mf}

            # No flag present
            return None
        except Exception as e:
            logger.warning(f"Error detecting mailing list commands for thread {thread.get('thread_id')}: {e}")
            return None
    
    def compute_importance_score(self, engagement_scores: List[float], 
                                decision_flag: bool, continuity_flag: bool) -> float:
        """
        Compute importance score using percentile ranking.
        Formula: PercentileRank(engagement_score) + 0.5*decision_flag + 0.5*continuity_flag
        """
        try:
            if not engagement_scores:
                return 0.0
                
            # Compute percentile rank of current engagement score
            current_engagement = engagement_scores[-1]  # Assuming last one is current
            
            sorted_scores = sorted(engagement_scores)
            n = len(sorted_scores)
            
            # Count values less than current
            less_than = sum(1 for score in sorted_scores if score < current_engagement)
            equal_to = sum(1 for score in sorted_scores if score == current_engagement)
            
            # Percentile rank formula
            percentile_rank = (less_than + 0.5 * equal_to) / n
            
            # Add decision and continuity bonuses
            importance = percentile_rank + 0.5 * decision_flag + 0.5 * continuity_flag
            
            return round(min(importance, 1.0), 3)  # Cap at 1.0
            
        except Exception as e:
            logger.warning(f"Error computing importance score: {e}")
            return 0.0

    def compute_pre_rank_score(self, features: Dict, 
                             importance_norm: float, 
                             engagement_norm: float, 
                             novelty_norm: float) -> Tuple[float, Dict]:
        """
        Compute composite pre-ranking score with transparent weighting.
        
        Args:
            features: Thread features dictionary
            importance_norm: Min-max normalized importance score
            engagement_norm: Min-max normalized engagement score  
            novelty_norm: Min-max normalized novelty score
            
        Returns:
            Tuple of (pre_rank_score, component_scores_dict)
        """
        try:
            # Base weighted score
            base_score = (0.35 * importance_norm + 
                         0.20 * engagement_norm + 
                         0.20 * novelty_norm)
            
            # Compute bonuses
            bonus_sum = 0.0
            if features.get('governance_flag', False):
                bonus_sum += 0.25
            if features.get('decision_flag', False):
                bonus_sum += 0.30
            if features.get('ms_relevance_score', 0) >= 0.5:
                bonus_sum += 0.15
            if features.get('contentious_flag', False):
                bonus_sum += 0.12
            if features.get('package_thread_flag', False):
                bonus_sum += 0.10
            if features.get('continuity_flag', False):
                bonus_sum += 0.08
            
            pre_rank_score = base_score + bonus_sum
            
            component_scores = {
                'importance_norm': round(importance_norm, 3),
                'engagement_norm': round(engagement_norm, 3),
                'novelty_norm': round(novelty_norm, 3),
                'bonus_sum': round(bonus_sum, 3)
            }
            
            return round(pre_rank_score, 4), component_scores
            
        except Exception as e:
            logger.warning(f"Error computing pre-rank score: {e}")
            return 0.0, {}

    def assign_tier(self, pre_rank_score: float, 
                   governance_flag: bool, 
                   decision_flag: bool,
                   rank_position: int) -> str:
        """
        Assign tier (A/B/C) based on pre-rank score and position.
        
        Args:
            pre_rank_score: Composite pre-ranking score
            governance_flag: Whether thread has governance content
            decision_flag: Whether thread has decision content
            rank_position: Position in sorted ranking (0-based)
            
        Returns:
            Tier string: 'A', 'B', or 'C'
        """
        try:
            # Governance/decision threads get priority (A or B minimum)
            if governance_flag or decision_flag:
                if rank_position < 60:
                    return 'A'
                else:
                    return 'B'  # Never below B for governance/decision
            
            # Regular tier assignment
            if rank_position < 60:
                return 'A'
            elif rank_position < 180:  # 60 + 120
                return 'B'
            else:
                return 'C'
                
        except Exception as e:
            logger.warning(f"Error assigning tier: {e}")
            return 'C'
    
    def process_thread(self, thread: Dict, all_engagement_scores: List[float]) -> Dict:
        """Process a single thread and compute all features."""
        try:
            thread_id = thread.get('thread_id', '')
            
            # Compute basic features
            engagement_score = self.compute_engagement_score(thread)
            explicit_ms_flag, infra_relevance_flag, ms_relevance_score = self.detect_microsoft_relevance(thread)
            governance_flag, decision_flag = self.detect_governance_flags(thread)
            package_thread_flag = self.detect_package_thread_flag(thread)
            contentious_flag = self.compute_contentious_flag(thread)
            novelty_score, novelty_terms = self.compute_novelty_score(thread)
            
            # Compute continuity flag (cross-month thread with significant progress)
            months_active = thread.get('months_active', [])
            continuity_flag = len(months_active) > 1
            if continuity_flag:
                metrics = thread.get('metrics', {})
                month_messages = metrics.get('message_count_month', 0)
                total_messages = metrics.get('message_count_total', 1)
                cross_month_progress_ratio = month_messages / max(total_messages, 1)
                continuity_flag = cross_month_progress_ratio >= 0.2
            
            # Compute importance score
            importance_score = self.compute_importance_score(
                all_engagement_scores + [engagement_score], 
                decision_flag, 
                continuity_flag
            )
            
            # Build features dictionary
            features = {
                'engagement_score': engagement_score,
                'ms_relevance_score': ms_relevance_score,
                'importance_score': importance_score,
                'novelty_score': novelty_score,
                'governance_flag': governance_flag,
                'decision_flag': decision_flag,
                'explicit_ms_flag': explicit_ms_flag,
                'infra_relevance_flag': infra_relevance_flag,
                'package_thread_flag': package_thread_flag,
                'contentious_flag': contentious_flag,
                'continuity_flag': continuity_flag
            }
            
            logger.debug(f"Processed thread {thread_id}: {features}")
            return features, novelty_terms
            
        except Exception as e:
            logger.error(f"Error processing thread {thread.get('thread_id')}: {e}")
            return {}, []


def main():
    """Main entry point for Phase 4 processing."""
    parser = argparse.ArgumentParser(
        description='Phase 4: Thread Feature Derivation & Candidate Selection'
    )
    parser.add_argument('--month', required=True, 
                       help='Target month (YYYY-MM format)')
    parser.add_argument('--list', required=True, 
                       help='Mailing list name (e.g., debian-devel)')
    parser.add_argument('--prior-month', 
                       help='Prior month for novelty comparison (YYYY-MM format)')
    parser.add_argument('--output', 
                       help='Output file path (default: data/derived/{month}-{list}-candidates.jsonl)')
    parser.add_argument('--rejects-out', 
                       help='Write rejects JSONL to PATH (default: data/derived/{month}-{list}-rejects.jsonl)')
    parser.add_argument('--rejects-disable', action='store_true',
                       help='Disable writing rejects output (opt-out). By default rejects are written.')
    parser.add_argument('--rejects-verbose', action='store_true',
                       help='Include additional Phase 3 snippets in rejects output (disabled by default)')
    parser.add_argument('--dry-run', action='store_true',
                       help='Validate inputs without generating output')
    parser.add_argument('--verbose', '-v', action='store_true',
                       help='Enable verbose logging')
    
    args = parser.parse_args()
    
    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)
    
    # Set up output path
    if args.output:
        output_path = Path(args.output)
    else:
        output_path = Path(f"data/derived/{args.month}-{args.list}-candidates.jsonl")
    
    # Ensure output directory exists
    output_path.parent.mkdir(parents=True, exist_ok=True)
    
    try:
        # Initialize processor
        logger.info(f"Starting Phase 4 processing for {args.list}/{args.month}")
        processor = Phase4Processor(args.month, args.list, args.prior_month)
        
        # Load data
        logger.info("Loading Phase 3 export...")
        threads = processor.load_phase3_export()
        
        if args.prior_month:
            logger.info("Loading prior month export for novelty comparison...")
            processor.prior_month_threads = processor.load_prior_month_export()
        
        if args.dry_run:
            logger.info(f"Dry run completed successfully. Would process {len(threads)} threads.")
            return
        
        # Pre-compute engagement scores for percentile calculations
        logger.info("Computing engagement scores...")
        engagement_scores = []
        for thread in threads:
            engagement_score = processor.compute_engagement_score(thread)
            engagement_scores.append(engagement_score)
        
        # Process all threads (first pass - compute features)
        logger.info("Processing threads and computing features...")
        all_thread_data = []
        
        for i, thread in enumerate(threads):
            if (i + 1) % 50 == 0:
                logger.info(f"Processed {i + 1}/{len(threads)} threads")
            
            features, novelty_terms = processor.process_thread(thread, engagement_scores[:i])
            
            if not features:
                continue
                
            # Store thread data for second pass
            all_thread_data.append({
                'thread': thread,
                'features': features,
                'novelty_terms': novelty_terms
            })
        
        logger.info(f"Computed features for {len(all_thread_data)} threads")
        
        # Second pass - compute pre-ranking and apply selection
        logger.info("Computing pre-ranking scores and selecting candidates...")
        
        # Extract scores for normalization
        importance_scores = [data['features']['importance_score'] for data in all_thread_data]
        engagement_scores_all = [data['features']['engagement_score'] for data in all_thread_data]
        novelty_scores = [data['features']['novelty_score'] for data in all_thread_data]
        
        # Min-max normalization
        def normalize_scores(scores):
            if not scores or min(scores) == max(scores):
                return [0.5] * len(scores)
            min_score = min(scores)
            max_score = max(scores)
            return [(score - min_score) / (max_score - min_score) for score in scores]
        
        importance_norm = normalize_scores(importance_scores)
        engagement_norm = normalize_scores(engagement_scores_all)
        novelty_norm = normalize_scores(novelty_scores)
        
        # Compute pre-rank scores for all threads
        ranked_threads = []
        for i, data in enumerate(all_thread_data):
            pre_rank_score, component_scores = processor.compute_pre_rank_score(
                data['features'], 
                importance_norm[i], 
                engagement_norm[i], 
                novelty_norm[i]
            )
            
            ranked_threads.append({
                **data,
                'pre_rank_score': pre_rank_score,
                'component_scores': component_scores
            })
        
        # Sort by pre-rank score (descending)
        ranked_threads.sort(key=lambda x: x['pre_rank_score'], reverse=True)
        
        # Assign tiers
        for rank_pos, ranked_thread in enumerate(ranked_threads):
            tier = processor.assign_tier(
                ranked_thread['pre_rank_score'],
                ranked_thread['features']['governance_flag'],
                ranked_thread['features']['decision_flag'],
                rank_pos
            )
            ranked_thread['tier'] = tier
        
        # Apply candidate selection (liberal inclusion)
        candidates = []
        tier_counts = {'A': 0, 'B': 0, 'C': 0}

        # Prepare rejects output (default enabled)
        write_rejects = not args.rejects_disable
        if args.rejects_out:
            rejects_path = Path(args.rejects_out)
        else:
            rejects_path = Path(f"data/derived/{args.month}-{args.list}-rejects.jsonl")

        rejects_fh = None
        if write_rejects:
            rejects_path.parent.mkdir(parents=True, exist_ok=True)
            # Open file lazily; may be closed later after writing
            rejects_fh = open(rejects_path, 'w', encoding='utf-8')

        def emit_reject(thread, features, failed_checks, fh, verbose=False):
            """Write a single reject JSON line to fh."""
            if not fh:
                return
            record = {
                'thread_id': thread.get('thread_id'),
                'month': args.month,
                'list': args.list,
                'message_count_month': thread.get('metrics', {}).get('message_count_month'),
                'features': {
                    'engagement_score': features.get('engagement_score'),
                    'importance_score': features.get('importance_score'),
                    'novelty_score': features.get('novelty_score'),
                    'governance_flag': features.get('governance_flag'),
                    'decision_flag': features.get('decision_flag'),
                    'ms_relevance_score': features.get('ms_relevance_score'),
                    'package_thread_flag': features.get('package_thread_flag'),
                    'contentious_flag': features.get('contentious_flag'),
                    'continuity_flag': features.get('continuity_flag')
                },
                'failed_checks': failed_checks,
                'timestamp_utc': datetime.utcnow().isoformat() + 'Z'
            }
            if verbose:
                # Include compact Phase 3 snippets if requested
                record['phase3_thread_data'] = {
                    'top_keywords': thread.get('top_keywords', []),
                    'top_entities': thread.get('top_entities', [])
                }
            fh.write(json.dumps(record, ensure_ascii=False) + '\n')
        
        for ranked_thread in ranked_threads:
            features = ranked_thread['features']
            thread = ranked_thread['thread']
            
            # Apply selection rules
            inclusion_reasons = []
            
            # Compute P70 threshold for importance score
            p70_threshold = sorted(importance_scores)[int(0.7 * len(importance_scores))] if importance_scores else 0
            
            if features['importance_score'] >= p70_threshold:
                inclusion_reasons.append('importance_score_p70')
            if features['governance_flag']:
                inclusion_reasons.append('governance_flag')
            if features['ms_relevance_score'] >= 0.5:
                inclusion_reasons.append('ms_relevance_score')
            if features['package_thread_flag']:
                inclusion_reasons.append('package_thread_flag')
            if features['novelty_score'] >= 3:  # Simplified novelty threshold
                inclusion_reasons.append('novelty_score')
            if features['contentious_flag']:
                inclusion_reasons.append('contentious_flag')
            
            # Include if any criteria met
            if inclusion_reasons:
                tier_counts[ranked_thread['tier']] += 1
                
                # Build candidate record following updated schema
                root_message_id = thread.get('root_message_id', '')
                if root_message_id and len(root_message_id) >= 5:
                    root_url = f"https://lists.debian.org/{args.list}/{args.month[:4]}/{args.month[5:]}/msg{root_message_id[-5:]}.html"
                else:
                    # Fallback URL construction from thread_id or first message
                    message_ids = thread.get('full_thread_message_ids', [])
                    if message_ids:
                        # Extract message number from first message ID
                        first_msg = message_ids[0]
                        msg_num = "00000"  # Default
                        if '@' in first_msg:
                            # Try to extract from reportbug format
                            parts = first_msg.split('@')[0].split('.')
                            if len(parts) > 1 and parts[1].isdigit():
                                msg_num = f"{int(parts[1]):05d}"
                        root_url = f"https://lists.debian.org/{args.list}/{args.month[:4]}/{args.month[5:]}/msg{msg_num}.html"
                    else:
                        root_url = f"https://lists.debian.org/{args.list}/{args.month[:4]}/{args.month[5:]}/"
                        # Extract message number from first message ID
                        first_msg = message_ids[0]
                        msg_num = "00000"  # Default
                        if '@' in first_msg:
                            # Try to extract from reportbug format
                            parts = first_msg.split('@')[0].split('.')
                            if len(parts) > 1 and parts[1].isdigit():
                                msg_num = f"{int(parts[1]):05d}"
                        root_url = f"https://lists.debian.org/{args.list}/{args.month[:4]}/{args.month[5:]}/msg{msg_num}.html"
                        root_url = f"https://lists.debian.org/{args.list}/{args.month[:4]}/{args.month[5:]}/"
                        
                candidate = {
                    'thread_id': thread['thread_id'],
                    'month': args.month,
                    'root_subject': thread.get('subject', ''),
                    'root_url': root_url,
                    
                    # Raw Phase 3 metrics (passed through)
                    'metrics': thread.get('metrics', {}),
                    
                    # Derived Phase 4 features
                    'features': features,
                    
                    # Pre-ranking information (NEW)
                    'pre_rank': {
                        'pre_rank_score': ranked_thread['pre_rank_score'],
                        'tier': ranked_thread['tier'],
                        'component_scores': ranked_thread['component_scores']
                    },
                    
                    # Supporting data
                    'novelty_terms': ranked_thread['novelty_terms'],
                    'inclusion_reason': ','.join(inclusion_reasons),
                    'prior_month_available': bool(processor.prior_month_threads),
                    
                    # Links to full Phase 3 thread data
                    'phase3_thread_data': {
                        'top_keywords': thread.get('top_keywords', []),
                        'top_entities': thread.get('top_entities', []),
                        'full_thread_message_ids': thread.get('full_thread_message_ids', []),
                        'message_map': thread.get('message_map', {}),
                        # Preserve Phase 3 emitted flags for observability (e.g. mailing_list_command)
                        'message_flags': thread.get('message_flags', {}),
                        # Include any compact plain-text snippets extracted in Phase 3
                        'plain_text_snippets': thread.get('plain_text_snippets', [])
                    }
                }
                
                candidates.append(candidate)
            else:
                # Build failed_checks by inverting the inclusion tests for diagnostics
                failed_checks = []
                # importance
                if not (features['importance_score'] >= p70_threshold):
                    failed_checks.append({'code': 'importance_below_p70', 'message': 'Importance score below 70th percentile', 'detail': {'importance_score': features.get('importance_score')}})
                # governance or decision
                if not features['governance_flag'] and not features['decision_flag']:
                    failed_checks.append({'code': 'no_governance_or_decision', 'message': 'No governance or decision indicators'})
                # ms relevance
                if not (features['ms_relevance_score'] >= 0.5):
                    failed_checks.append({'code': 'ms_irrelevant', 'message': 'Not Microsoft relevant (below relevance threshold)', 'detail': {'ms_relevance_score': features.get('ms_relevance_score')}})
                # package
                if not features['package_thread_flag']:
                    failed_checks.append({'code': 'package_not_flagged', 'message': 'Not package-related'})
                # novelty
                if not (features['novelty_score'] >= 3):
                    failed_checks.append({'code': 'novelty_below_threshold', 'message': 'Insufficient novelty', 'detail': {'novelty_score': features.get('novelty_score')}})
                # contentious
                if not features['contentious_flag']:
                    failed_checks.append({'code': 'not_contentious', 'message': 'Not contentious'})

                # Additional negative indicators
                if thread.get('metrics', {}).get('message_count_month', 0) <= 0:
                    failed_checks.append({'code': 'min_messages', 'message': 'Too few messages in month', 'detail': {'message_count_month': thread.get('metrics', {}).get('message_count_month')}})

                # If no failed checks captured (unexpected), add other
                if not failed_checks:
                    failed_checks.append({'code': 'other', 'message': 'No inclusion reasons matched and no specific failure captured'})

                # Check for mailing-list commands / mis-sent list commands and add reject reason
                try:
                    mlc = processor.detect_mailing_list_command(thread)
                    if mlc:
                        failed_checks.append(mlc)
                except Exception:
                    # Non-fatal; continue emitting existing failed_checks
                    logger.debug(f"Mailing-list command detection failed for {thread.get('thread_id')}")

                emit_reject(thread, features, failed_checks, rejects_fh, verbose=args.rejects_verbose)
        
        # Write output
        logger.info(f"Writing {len(candidates)} candidates to {output_path}")
        
        with open(output_path, 'w', encoding='utf-8') as f:
            for candidate in candidates:
                f.write(json.dumps(candidate, ensure_ascii=False) + '\n')

        # Close rejects file handle if open
        if rejects_fh:
            try:
                rejects_fh.close()
            except Exception:
                logger.warning("Failed to close rejects file handle cleanly")
        
        # Summary statistics
        total_threads = len(threads)
        candidate_count = len(candidates)
        selection_rate = (candidate_count / total_threads) * 100 if total_threads > 0 else 0
        
        logger.info(f"Phase 4 processing completed successfully")
        logger.info(f"Selected {candidate_count}/{total_threads} threads ({selection_rate:.1f}%)")
        logger.info(f"Tier distribution: A={tier_counts['A']}, B={tier_counts['B']}, C={tier_counts['C']}")
        logger.info(f"Output written to: {output_path}")
        
    except Exception as e:
        # Ensure rejects file handle is closed on error
        try:
            if 'rejects_fh' in locals() and rejects_fh:
                rejects_fh.close()
        except Exception:
            logger.warning("Failed to close rejects file handle on exception")
        logger.error(f"Phase 4 processing failed: {e}")
        raise


if __name__ == '__main__':
    main()