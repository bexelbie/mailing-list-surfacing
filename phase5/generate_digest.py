"""
Phase 5 MVP: Generate monthly digest from pre-ranked thread candidates.

Simple 3-stage pipeline:
1. LOAD: Take top 15 Tier A candidates from Phase 4 data
2. SUMMARIZE: LLM generates summary for each thread 
3. ASSEMBLE: Create basic digest with thread summaries
"""

import json
import argparse
from pathlib import Path
import pathlib
from typing import Dict, List
import yaml
from datetime import datetime

try:
    # When run as a package (python -m phase5.generate_digest)
    from .message_extractor import MessageExtractor
    from .llm_client import create_llm_client, ThreadSummarizer, ThreadSelector
except Exception:
    # When run as a script from the phase5 directory or via run_path
    from message_extractor import MessageExtractor
    from llm_client import create_llm_client, ThreadSummarizer, ThreadSelector


class DigestGenerator:
    """Main orchestrator for Phase 5 digest generation."""
    
    def __init__(self, config_path: str = "config/phase5_config.yaml", use_stub_llm: bool = False, azure_key: str | None = None):
        """Initialize the digest generator."""
        self.config_path = config_path
        self.use_stub_llm = use_stub_llm
        self.azure_key = azure_key
        # Resolve config path: prefer explicit path, then repo data/_configs, then phase5/config
        cfg_candidates = [
            pathlib.Path(config_path),
            pathlib.Path('data') / '_configs' / 'phase5_config.yaml',
            pathlib.Path(__file__).parent / 'config' / 'phase5_config.yaml'
        ]

        cfg_file = None
        for p in cfg_candidates:
            if p and p.exists():
                cfg_file = p
                break

        if cfg_file is None:
            raise FileNotFoundError(f"Phase5 config not found. Tried: {cfg_candidates}")

        # Load configuration
        with open(cfg_file, 'r', encoding='utf-8') as f:
            self.config = yaml.safe_load(f)
        
        # Initialize components
        self.message_extractor = MessageExtractor()
        # Use the resolved config file when creating the LLM client
        # Pass through optional azure_key to LLM client creator if provided
        # Create LLM client, passing optional azure_key override
        self.llm_client = create_llm_client(str(cfg_file), use_stub=use_stub_llm, azure_key_override=self.azure_key)
        self.thread_summarizer = ThreadSummarizer(self.llm_client)
        # Thread selector to choose which Tier A threads to summarize
        self.thread_selector = ThreadSelector(self.llm_client)

        # Maximum threads to process from Tier A
        self.max_tier_a_threads = self.config.get('pipeline', {}).get('max_tier_a_threads', 15)
    
    def generate_digest(self, month: str, list_name: str, output_dir: str = "data/digests") -> str:
        """
        Generate a monthly digest for the specified month and list.
        
        Args:
            month: Month in YYYY-MM format (e.g., "2025-08")
            list_name: Mailing list name (e.g., "debian-devel")
            output_dir: Directory to write digest files
            
        Returns:
            Path to generated digest file
        """
        print(f"\n=== Generating Phase 5 Digest: {list_name} {month} ===")

        # Stage 1: Load candidates
        print('Starting: load candidates')
        candidates = self._load_candidates(month, list_name)
        print(f"Finished: load candidates ({len(candidates)} total candidates)")

        # Prepare output path and per-run LLM log directory BEFORE any LLM calls
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
        try:
            import time
            session_id = f"run-{time.strftime('%Y%m%dT%H%M%S')}"
            llm_log_dir = output_path / 'llm_logs'
            llm_log_dir.mkdir(parents=True, exist_ok=True)
            try:
                setattr(self.llm_client, '_log_dir', str(llm_log_dir))
                setattr(self.llm_client, '_session_id', session_id)
            except Exception:
                pass
        except Exception:
            session_id = None

        # Stage 2: Run batch LLM selection in two passes (A and B) to avoid input-size issues
        print(f"Starting: batch selection over {len(candidates)} candidates in chunked mode (A then B)")

        # Build candidate buckets by tier
        tier_a = [c for c in candidates if c.get('pre_rank', {}).get('tier') == 'A']
        tier_b = [c for c in candidates if c.get('pre_rank', {}).get('tier') == 'B']

        # Evaluate Tier A first (we'll use A's selection for summaries)
        print(f"  - Evaluating Tier A ({len(tier_a)} candidates)")
        # Set a descriptive log prefix so llm_logs contain useful names
        try:
            setattr(self.llm_client, '_log_name_prefix', f"selection-A-{list_name}-{month}")
        except Exception:
            pass
        batch_result_a = self.thread_selector.evaluate_batch(
            tier_a,
            max_select=self.config.get('pipeline', {}).get('max_selected_threads', 20),
            log_name=f"selection-A-{list_name}-{month}"
        )
        print('  - Finished Tier A selection')

        # Evaluate Tier B separately and persist as its own selection report
        print(f"  - Evaluating Tier B ({len(tier_b)} candidates)")
        try:
            setattr(self.llm_client, '_log_name_prefix', f"selection-B-{list_name}-{month}")
        except Exception:
            pass
        batch_result_b = self.thread_selector.evaluate_batch(
            tier_b,
            max_select=self.config.get('pipeline', {}).get('max_selected_threads', 20),
            log_name=f"selection-B-{list_name}-{month}"
        )
        print('  - Finished Tier B selection')

        # Build selection report objects for A and B
        selection_report_a = {
            'month': month,
            'list': list_name,
            'selected': batch_result_a.get('selected', []),
            'borderline': batch_result_a.get('borderline', []),
            'excluded': batch_result_a.get('excluded', []),
            'raw_response': batch_result_a.get('raw_response')
        }

        selection_report_b = {
            'month': month,
            'list': list_name,
            'selected': batch_result_b.get('selected', []),
            'borderline': batch_result_b.get('borderline', []),
            'excluded': batch_result_b.get('excluded', []),
            'raw_response': batch_result_b.get('raw_response')
        }

        # Build a decisions map for auditing from Tier A selection (used for summaries)
        # If the LLM provided a raw_response with detailed reasons, try to
        # extract per-thread rationales. Otherwise, synthesize from lists.
        decisions = {}
        raw = batch_result_a.get('raw_response') or {}

        # Helper to create decision entry
        def make_decision_entry(tid: str, decision: str, reason: str = '', score: float | None = None, by: str = 'model', evidence: str = ''):
            entry = {
                'decision': decision,
                'by': by,
                'decision_reason': reason or '',
                'decision_score': float(score) if score is not None else None,
                'evidence_snippet': evidence
            }
            return entry

        # If raw is a dict containing lists, try to map reasons
        try:
            # raw may contain structured lists with reasons
            for sel in selection_report_a['selected']:
                tid = sel.get('thread_id')
                if tid:
                    decisions[tid] = make_decision_entry(tid, 'include', sel.get('reason') or '')
            for bor in selection_report_a['borderline']:
                tid = bor.get('thread_id')
                if tid:
                    decisions[tid] = make_decision_entry(tid, 'borderline', bor.get('reason') or '')
            for exc in selection_report_a['excluded']:
                tid = exc.get('thread_id')
                if tid:
                    decisions[tid] = make_decision_entry(tid, 'reject', exc.get('reason') or '')

            # If raw had per-thread raw_response details, attach scores
            if isinstance(raw, dict):
                # Some models may return more detailed mapping in raw_response
                # Attempt to read per-thread entries from raw['selected'/'excluded'/'borderline']
                try:
                    for list_bucket in ('selected', 'borderline', 'excluded'):
                        entries = raw.get(list_bucket, []) if isinstance(raw, dict) else []
                        for e in entries:
                            tid = e.get('thread_id')
                            if not tid:
                                continue
                            # possible score fields
                            score = None
                            for k in ('score', 'confidence', 'prob', 'score_value'):
                                if k in e:
                                    try:
                                        score = float(e.get(k))
                                    except Exception:
                                        score = None
                                    break
                            if tid in decisions:
                                # only attach if we don't already have a score
                                if decisions[tid].get('decision_score') is None and score is not None:
                                    decisions[tid]['decision_score'] = score
                                # attach raw evidence if present
                                evidence = e.get('evidence') or e.get('snippet') or ''
                                if evidence:
                                    decisions[tid]['evidence_snippet'] = evidence
                except Exception:
                    pass
        except Exception:
            # Fall back: ensure decisions map at least covers all ids seen
            pass

        selection_report_a['decisions'] = decisions

        # Build a mapping of candidates by thread_id for quick lookup
        candidates_by_id = {c['thread_id']: c for c in candidates}

        included_candidates = []
        for sel in selection_report_a['selected']:
            tid = sel.get('thread_id')
            if tid and tid in candidates_by_id:
                candidate = candidates_by_id[tid]
                print(f"Including thread: {candidate['root_subject'][:80]}...")
                content = self.message_extractor.extract_thread_content(candidate)
                included_candidates.append((candidate, content, sel))

        # Write selection report for review
        # Write A and B selection reports next to the digest file (same output_dir)
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        # Create per-run LLM log directory so all prompts/responses are captured
        # alongside the digest. Use a predictable subdirectory 'llm_logs'. The
        # generator may be invoked multiple times; include a run-specific
        # session id in the client so logs are grouped.
        try:
            import time
            session_id = f"run-{time.strftime('%Y%m%dT%H%M%S')}"
            llm_log_dir = output_path / 'llm_logs'
            llm_log_dir.mkdir(parents=True, exist_ok=True)
            # If the client supports logging attributes, set them
            try:
                setattr(self.llm_client, '_log_dir', str(llm_log_dir))
                setattr(self.llm_client, '_session_id', session_id)
            except Exception:
                pass
        except Exception:
            session_id = None

        # Persist selection A
        sel_a_file = output_path / f"{month}-{list_name}-selection-A.json"
        with open(sel_a_file, 'w', encoding='utf-8') as f:
            json.dump(selection_report_a, f, indent=2, ensure_ascii=False)
        print(f"Selection A report written: {sel_a_file}")

        # Persist selection B
        sel_b_file = output_path / f"{month}-{list_name}-selection-B.json"
        with open(sel_b_file, 'w', encoding='utf-8') as f:
            json.dump(selection_report_b, f, indent=2, ensure_ascii=False)
        print(f"Selection B report written: {sel_b_file}")

        # Stage 4: Extract thread content for included candidates (we already have content)
        thread_contents = [content for (_c, content, _sel) in included_candidates]

        # Stage 4: Generate LLM summaries
        thread_summaries = []
        token_usage_report = []
        for i, thread_content in enumerate(thread_contents):
            tid = thread_content['thread_id']
            print(f"Generating summary {i+1}/{len(thread_contents)}: {tid}")

            # If token-scan mode is requested, perform a conservative text completion
            # with no explicit token cap and capture usage for tuning.
            if getattr(self, 'token_scan', False):
                prompt = self.thread_summarizer._build_summary_prompt(thread_content)
                try:
                    # For token-scan, omit the token param so we measure the model's
                    # natural completion behavior without an explicit cap.
                    text, usage = self.llm_client.generate_completion_with_usage(prompt, include_token_param=False)
                except Exception as e:
                    print(f"Token-scan call failed for {tid}: {e}")
                    text, usage = ('', None)

                # record usage
                token_usage_report.append({
                    'thread_id': tid,
                    'subject': thread_content.get('subject', '')[:140],
                    'completion_text_sample': (text or '')[:300],
                    'usage': repr(usage)
                })

                # create a minimal summary object so downstream writing works
                summary = {
                    'thread_id': tid,
                    'tier': thread_content.get('tier', ''),
                    'subject': thread_content.get('subject', ''),
                    'pre_rank_score': thread_content.get('pre_rank_score', 0.0),
                    'summary': text or "",
                    'key_points': [],
                    'decision_points': [],
                    'citations': [],
                    'generation_timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                }
            else:
                # Normal structured summarization path
                # Set a per-summary log prefix to capture prompt/response for this thread
                try:
                    setattr(self.llm_client, '_log_name_prefix', f"summary-{i+1}-{tid}")
                except Exception:
                    pass
                # Pass an explicit log_name so the per-summary log filename
                # begins with the 'summary-<n>-<tid>' token.
                summary = self.thread_summarizer.summarize_thread(thread_content, log_name=f"summary-{i+1}-{tid}")
                try:
                    # clear prefix after call to avoid leaking to other ops
                    setattr(self.llm_client, '_log_name_prefix', None)
                except Exception:
                    pass

            # attach selection info if available
            sel_info = None
            for (_c, _cont, sel) in included_candidates:
                if _cont['thread_id'] == thread_content['thread_id']:
                    sel_info = sel
                    break
            if sel_info:
                summary['selection_reason'] = sel_info.get('reason')
            thread_summaries.append(summary)

        # Stage 5: Assemble digest
        digest_content = self._assemble_digest(month, list_name, thread_summaries)

        # Stage 6: Write output files
        output_path = self._write_digest_files(month, list_name, digest_content, thread_summaries, output_dir)

        # If token-scan was enabled, write token usage report alongside selection report
        if getattr(self, 'token_scan', False):
            usage_dir = Path(output_dir) / 'selection_reports'
            usage_dir.mkdir(parents=True, exist_ok=True)
            usage_file = usage_dir / f"{month}-{list_name}-token-usage.json"
            with open(usage_file, 'w', encoding='utf-8') as f:
                json.dump(token_usage_report, f, indent=2, ensure_ascii=False)
            print(f"Token usage report written: {usage_file}")

        print(f"\nDigest generated successfully: {output_path}")
        return output_path
    
    def _load_candidates(self, month: str, list_name: str) -> List[Dict]:
        """Load Phase 4 candidates."""
        candidates_file = Path(f"data/derived/{month}-{list_name}-candidates.jsonl")
        
        if not candidates_file.exists():
            raise FileNotFoundError(f"Phase 4 candidates file not found: {candidates_file}")
        
        candidates = []
        with open(candidates_file, 'r') as f:
            for line in f:
                candidates.append(json.loads(line))
        
        return candidates
    
    def _select_tier_a_threads(self, candidates: List[Dict]) -> List[Dict]:
        """Select top Tier A threads for analysis."""
        # Filter for Tier A
        tier_a = [c for c in candidates if c['pre_rank']['tier'] == 'A']
        
        # Sort by pre_rank_score (descending)
        tier_a.sort(key=lambda x: x['pre_rank']['pre_rank_score'], reverse=True)
        
        # Take top N
        selected = tier_a[:self.max_tier_a_threads]
        
        print(f"Tier A threads available: {len(tier_a)}")
        print(f"Selected for analysis: {len(selected)}")
        
        return selected
    
    def _assemble_digest(self, month: str, list_name: str, summaries: List[Dict]) -> str:
        """Assemble the final digest in Markdown format."""
        
        # Sort summaries by tier score
        summaries.sort(key=lambda x: x.get('pre_rank_score', 0), reverse=True)
        
        # Calculate stats
        total_threads = len(summaries)
        governance_threads = len([s for s in summaries if s['flags'].get('governance_flag', False)])
        decision_threads = len([s for s in summaries if s['flags'].get('decision_flag', False)])
        
        # Build digest
        digest = f"""# Debian Developer Mailing List Digest – {month}

**List**: {list_name}  
**Generated**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  
**Threads Analyzed**: {total_threads}  
**Governance Threads**: {governance_threads}  
**Decision Threads**: {decision_threads}  

## Executive Summary

This digest covers the top {total_threads} most important discussions from the {list_name} mailing list in {month}. The selection focuses on governance decisions, technical innovations, and high-engagement community discussions.

"""
        
        # Add governance/decision section if any exist
        if governance_threads > 0 or decision_threads > 0:
            digest += "## Key Decisions & Governance\n\n"
            
            for summary in summaries:
                if summary['flags'].get('governance_flag', False) or summary['flags'].get('decision_flag', False):
                    flags = []
                    if summary['flags'].get('governance_flag', False):
                        flags.append('GOV')
                    if summary['flags'].get('decision_flag', False):
                        flags.append('DEC')
                    
                    digest += f"### {summary.get('subject', summary['thread_id'])} [{', '.join(flags)}]\n\n"
                    digest += f"{summary['summary']}\n\n"
                    
                    if summary.get('decision_points') and summary['decision_points'][0] != "No formal decisions made in this thread":
                        digest += "**Decisions Made:**\n"
                        for decision in summary['decision_points']:
                            digest += f"- {decision}\n"
                        digest += "\n"
            
            digest += "\n"
        
        # Add technical discussions section
        digest += "## Technical Discussions\n\n"
        
        technical_summaries = [s for s in summaries 
                             if not (s['flags'].get('governance_flag', False) or s['flags'].get('decision_flag', False))]
        
        for summary in technical_summaries:
            flags = []
            if summary['flags'].get('package_thread_flag', False):
                flags.append('PKG')
            if summary['flags'].get('contentious_flag', False):
                flags.append('DEBATE')
            
            flag_text = f" [{', '.join(flags)}]" if flags else ""
            
            digest += f"### {summary.get('subject', summary['thread_id'])}{flag_text}\n\n"
            digest += f"{summary['summary']}\n\n"
            
            if summary.get('key_points'):
                digest += "**Key Points:**\n"
                for point in summary['key_points'][:3]:  # Top 3 points
                    digest += f"- {point}\n"
                digest += "\n"
        
        # Add appendix with thread references
        digest += "## Thread References\n\n"
        digest += "| Thread | Tier | Flags | Score |\n"
        digest += "|--------|------|-------|-------|\n"
        
        for summary in summaries:
            flags_list = [flag.replace('_flag', '').upper() for flag, active in summary['flags'].items() if active]
            flags_str = ', '.join(flags_list) if flags_list else 'None'
            score = summary.get('pre_rank_score', 0)
            
            digest += f"| {summary['thread_id'][:20]}... | {summary['tier']} | {flags_str} | {score:.3f} |\n"
        
        digest += "\n---\n"
        digest += f"*Generated by Phase 5 MVP pipeline on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*\n"
        
        return digest
    
    def _write_digest_files(self, month: str, list_name: str, digest_content: str, 
                           summaries: List[Dict], output_dir: str) -> str:
        """Write digest and supporting files."""
        
        output_path = Path(output_dir)
        output_path.mkdir(exist_ok=True, parents=True)
        
        # Main digest file
        digest_file = output_path / f"{month}-{list_name}-digest.md"
        with open(digest_file, 'w', encoding='utf-8') as f:
            f.write(digest_content)
        
        # Thread summaries JSON
        summaries_file = output_path / f"{month}-{list_name}-summaries.json"
        with open(summaries_file, 'w', encoding='utf-8') as f:
            json.dump(summaries, f, indent=2, ensure_ascii=False)
        
        # Generation metadata
        metadata = {
            'month': month,
            'list_name': list_name,
            'generated_at': datetime.now().isoformat(),
            'threads_analyzed': len(summaries),
            'llm_client': 'stub' if self.use_stub_llm else 'azure_openai',
            'config_file': self.config_path
        }
        
        metadata_file = output_path / f"{month}-{list_name}-metadata.json"
        with open(metadata_file, 'w') as f:
            json.dump(metadata, f, indent=2)
        
        print(f"Files written:")
        print(f"  - {digest_file}")
        print(f"  - {summaries_file}")
        print(f"  - {metadata_file}")
        
        return str(digest_file)


def main():
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(description="Generate Phase 5 digest from Phase 4 candidates")
    parser.add_argument('--month', required=True, help='Month in YYYY-MM format (e.g., 2025-08)')
    parser.add_argument('--list', required=True, help='Mailing list name (e.g., debian-devel)')
    parser.add_argument('--output-dir', default='data/digests', help='Output directory')
    parser.add_argument('--config', default='config/phase5_config.yaml', help='Configuration file')
    parser.add_argument('--stub-llm', action='store_true', help='Use stub LLM client for testing')
    parser.add_argument('--azure-key', default=None, help='Azure OpenAI API key (overrides env var AZURE_OPENAI_KEY)')
    parser.add_argument('--azure-deployment', default=None, help='Named Azure deployment to use (overrides config)')
    parser.add_argument('--require-llm', action='store_true', help='Fail-fast if LLM probe does not succeed')
    parser.add_argument('--token-scan', action='store_true', help='Request completions with no explicit token cap and record usage per included thread')
    
    args = parser.parse_args()
    
    # Generate digest
    generator = DigestGenerator(args.config, use_stub_llm=args.stub_llm, azure_key=args.azure_key)

    # Recreate llm_client with explicit deployment selection and probe behavior
    # (DigestGenerator already created an llm_client during init; replace it)
    generator.llm_client = create_llm_client(str(args.config), use_stub=args.stub_llm, azure_key_override=args.azure_key, azure_deployment_override=args.azure_deployment)

    # Ensure thread_selector and thread_summarizer reference the recreated client
    try:
        generator.thread_selector.llm_client = generator.llm_client
    except Exception:
        pass
    try:
        generator.thread_summarizer.llm_client = generator.llm_client
    except Exception:
        pass

    # Startup logging: selected deployment and inferred capability tokens
    try:
        dep_name = getattr(generator.llm_client, 'deployment_name', None)
        token_param = getattr(generator.llm_client, 'token_param_name', None)
        supports_temp = getattr(generator.llm_client, 'supports_temperature', None)
        supports_top_p = getattr(generator.llm_client, 'supports_top_p', None)
        print(f"Using LLM deployment: {dep_name}; token_param={token_param}; supports_temperature={supports_temp}; supports_top_p={supports_top_p}")
    except Exception:
        pass

    # If require-llm is set, and the client is an AzureOpenAIClient, probe and fail-fast
    if args.require_llm:
        try:
            probe_ok = False
            # Some clients implement probe_deployment
            if hasattr(generator.llm_client, 'probe_deployment'):
                probe_ok = generator.llm_client.probe_deployment()

            if not probe_ok:
                print('LLM probe failed; --require-llm was specified. Aborting.')
                raise SystemExit(2)
        except Exception as e:
            print(f'LLM probe raised an exception: {e}'); raise
    # Propagate token-scan flag into generator
    generator.token_scan = args.token_scan
    digest_path = generator.generate_digest(args.month, args.list, args.output_dir)

    # If token-scan was requested, print a short note where the usage report is
    if args.token_scan:
        print('Token-scan mode: per-thread usage report written alongside selection report (see data/digests/selection_reports)')
    
    print(f"\n🎉 Digest generation complete!")
    print(f"View your digest: {digest_path}")


if __name__ == "__main__":
    main()