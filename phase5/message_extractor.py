"""
Message content extraction and processing for Phase 5.
Reuses and extends logic from build_database.py for HTML parsing.
"""

import json
from pathlib import Path
from typing import Dict, List, Optional
from bs4 import BeautifulSoup
import re
from datetime import datetime


class MessageExtractor:
    """Extract and clean message content from HTML files."""
    
    def __init__(self):
        self.signature_patterns = [
            r'^--\s*$',
            r'^_{5,}$',
            r'^={5,}$', 
            r'^-{5,}$',
            r'.*unsubscribe.*',
            r'.*mailing list.*'
        ]
    
    def extract_thread_content(self, candidate: Dict) -> Dict:
        """
        Load full message content for a thread candidate.
        
        Args:
            candidate: Thread candidate from Phase 4 with message_map
            
        Returns:
            Dict with thread metadata and timeline events
        """
        thread_id = candidate['thread_id']
        message_map = candidate['phase3_thread_data']['message_map']
        
        timeline_events = []
        messages_loaded = 0
        
        for message_id, msg_info in message_map.items():
            try:
                content = self._load_message_content(msg_info['file_path'])
                event = {
                    'timestamp': msg_info['date_iso'],
                    'sender': msg_info['sender'],
                    'content_preview': content[:200] + ('...' if len(content) > 200 else ''),
                    'full_content': content,
                    'message_id': message_id,
                    'action_type': self._detect_action_type(content, len(timeline_events) == 0)
                }
                timeline_events.append(event)
                messages_loaded += 1
            except Exception as e:
                print(f"Warning: Failed to load message {message_id}: {e}")
                # Add placeholder event
                timeline_events.append({
                    'timestamp': msg_info['date_iso'],
                    'sender': msg_info['sender'],
                    'content_preview': '(content unavailable)',
                    'full_content': '',
                    'message_id': message_id,
                    'action_type': 'replied'
                })
        
        # Sort by timestamp
        timeline_events.sort(key=lambda x: x['timestamp'])
        
        return {
            'thread_id': thread_id,
            'root_subject': candidate['root_subject'],
            'timeline_events': timeline_events,
            'messages_loaded': messages_loaded,
            'total_messages': len(message_map),
            'tier': candidate['pre_rank']['tier'],
            'flags': {k: v for k, v in candidate['features'].items() if k.endswith('_flag')},
            'scores': {
                'pre_rank_score': candidate['pre_rank']['pre_rank_score'],
                'importance_score': candidate['features']['importance_score'],
                'engagement_score': candidate['features']['engagement_score']
            }
        }
    
    def _load_message_content(self, file_path: str) -> str:
        """Load and clean content from HTML message file."""
        try:
            # Try multiple candidate locations for the message HTML file.
            candidates = []

            p = Path(file_path)
            # 1) as-provided (relative to repo root)
            candidates.append(p)

            # 2) under data/lists/<provided path>
            candidates.append(Path('data') / 'lists' / p)

            # 3) if the filename appears directly under month dir (no msgs/), try inserting 'msgs/'
            # e.g. debian-devel/2025-08/msg00333.html -> data/lists/debian-devel/2025-08/msgs/msg00333.html
            parts = list(p.parts)
            if len(parts) >= 2:
                # insert 'msgs' before the last part if it looks like 'msgNNNN.html'
                last = parts[-1]
                if last.lower().startswith('msg') and 'msgs' not in parts:
                    candidates.append(Path('data') / 'lists' / Path(*parts[:-1]) / 'msgs' / last)

            # 4) also try if file_path already contains 'debian-devel' base but is relative to data/lists
            candidates.append(Path('data') / p)

            html_content = None
            tried = []
            for c in candidates:
                c_str = str(c)
                tried.append(c_str)
                if c.exists():
                    with open(c, 'r', encoding='utf-8', errors='ignore') as f:
                        html_content = f.read()
                    # keep the first successful candidate
                    used_path = c
                    break

            if html_content is None:
                # None found; raise to be handled by caller
                raise FileNotFoundError(f"Tried paths: {tried}")
            
            soup = BeautifulSoup(html_content, 'html.parser')
            
            # Try to extract content between X-Body-of-Message markers
            content = self._extract_body_markers(html_content)
            if content:
                return self._clean_content(content)
            
            # Fallback to pre tags
            pre_tags = soup.find_all('pre')
            if pre_tags:
                content = '\n'.join(tag.get_text() for tag in pre_tags)
                return self._clean_content(content)
            
            # Final fallback to all text
            content = soup.get_text()
            return self._clean_content(content)
            
        except Exception as e:
            print(f"Error loading {file_path}: {e}")
            return ""
    
    def _extract_body_markers(self, html_content: str) -> Optional[str]:
        """Extract content between X-Body-of-Message markers."""
        start_marker = '<!--X-Body-of-Message-->'
        end_marker = '<!--X-Body-of-Message-End-->'
        
        start_idx = html_content.find(start_marker)
        if start_idx == -1:
            return None
            
        start_idx += len(start_marker)
        end_idx = html_content.find(end_marker, start_idx)
        
        if end_idx == -1:
            # Take everything after start marker
            content = html_content[start_idx:]
        else:
            content = html_content[start_idx:end_idx]
        
        # Parse HTML in this section
        soup = BeautifulSoup(content, 'html.parser')
        return soup.get_text()
    
    def _clean_content(self, content: str) -> str:
        """Clean message content for LLM consumption."""
        lines = content.split('\n')
        cleaned_lines = []
        
        # Remove excessive quotes (keep first quote block if <= 3 lines)
        quote_count = 0
        first_quote_lines = 0
        
        for line in lines:
            stripped = line.strip()
            
            # Skip empty lines at start
            if not stripped and not cleaned_lines:
                continue
                
            # Handle quotes
            if stripped.startswith('>'):
                quote_count += 1
                if quote_count <= 3:  # Keep first few quote lines for context
                    cleaned_lines.append(line)
                    first_quote_lines += 1
                continue
            else:
                quote_count = 0
            
            # Check for signature patterns
            if self._is_signature_line(stripped):
                break  # Stop processing at signature
                
            cleaned_lines.append(line)
        
        # Join and clean up whitespace
        content = '\n'.join(cleaned_lines)
        content = re.sub(r'\n{3,}', '\n\n', content)  # Max 2 consecutive newlines
        
        return content.strip()
    
    def _is_signature_line(self, line: str) -> bool:
        """Check if line starts a signature block."""
        for pattern in self.signature_patterns:
            if re.match(pattern, line, re.IGNORECASE):
                return True
        return False
    
    def _detect_action_type(self, content: str, is_first_message: bool) -> str:
        """Detect the type of action in this message."""
        if is_first_message:
            return "started_thread"
        
        content_lower = content.lower()
        
        # Decision indicators
        decision_keywords = ['decide', 'consensus', 'vote', 'adopt', 'approved', 'resolved']
        if any(keyword in content_lower for keyword in decision_keywords):
            return "decision_made"
        
        # Question indicators
        if '?' in content or any(phrase in content_lower for phrase in ['should we', 'what about', 'how do we']):
            return "question_raised"
        
        return "replied"


if __name__ == "__main__":
    # Test with a sample candidate
    import sys
    sys.path.append(str(Path(__file__).parent.parent.parent))
    
    # Load Phase 4 data
    candidates_file = Path("data/derived/2025-08-debian-devel-candidates.jsonl")
    if candidates_file.exists():
        extractor = MessageExtractor()
        
        with open(candidates_file, 'r') as f:
            first_candidate = json.loads(f.readline())
        
        print(f"Testing with thread: {first_candidate['thread_id']}")
        result = extractor.extract_thread_content(first_candidate)
        
        print(f"Loaded {result['messages_loaded']}/{result['total_messages']} messages")
        print(f"Timeline events: {len(result['timeline_events'])}")
        
        for event in result['timeline_events'][:2]:  # Show first 2 events
            print(f"  {event['timestamp']}: {event['action_type']} - {event['content_preview'][:100]}...")
    else:
        print("No Phase 4 candidates file found. Run compute_thread_features.py first.")