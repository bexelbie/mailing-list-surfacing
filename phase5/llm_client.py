"""
LLM client interface for Phase 5 digest generation.
Supports Azure OpenAI and can be extended for other providers.
"""

import os
import json
import time
from typing import Dict, List, Optional, Any
from abc import ABC, abstractmethod
import yaml
from pathlib import Path


class LLMClient(ABC):
    """Abstract base class for LLM clients."""
    
    @abstractmethod
    def generate_completion(self, prompt: str, **kwargs) -> str:
        """Generate a completion for the given prompt."""
        pass
    
    @abstractmethod
    def generate_json_completion(self, prompt: str, **kwargs) -> Dict:
        """Generate a JSON completion for the given prompt."""
        pass

    def _maybe_log(self, operation: str, prompt: str, response: object, extra: Optional[Dict] = None) -> None:
        """If the client has a _log_dir attribute, write a JSON log of the exchange.

        The file is named with the session id and timestamp so debugging runs can
        be inspected later. This is intentionally lightweight and best-effort
        (no exceptions raised on IO errors).
        """
        try:
            log_dir = getattr(self, '_log_dir', None)
            session_id = getattr(self, '_session_id', None)
            if not log_dir:
                return
            from pathlib import Path
            p = Path(log_dir)
            p.mkdir(parents=True, exist_ok=True)

            ts = time.strftime('%Y%m%dT%H%M%S')
            sid = session_id or 'no-session'
            # Use a short random suffix to avoid collisions in fast loops
            import uuid
            suf = uuid.uuid4().hex[:6]

            # Determine filename. We want the explicit operation (e.g.,
            # 'selection-A' or 'summary-3') to be the leading token so
            # forensic scans can easily find selection/summary logs.
            # filename pattern:
            #   <operation>[-<prefix>]-<session>-<ts>-<suf>.json
            op_token = str(operation) if operation else 'llm'
            prefix = getattr(self, '_log_name_prefix', None)

            # Avoid repeating the same token twice when callers set both
            # operation and prefix to the same string (common when callers
            # forwarded the same descriptive token). Build parts and
            # deduplicate adjacent equal tokens.
            parts = [op_token]
            if prefix and prefix != op_token:
                parts.append(prefix)
            name_core = '-'.join(parts)
            fname = p / f"{name_core}-{sid}-{ts}-{suf}.json"

            payload = {
                'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
                'session_id': sid,
                'operation': operation,
                'prompt': prompt if isinstance(prompt, str) else str(prompt),
                'response': response,
                'extra': extra or {}
            }

            with open(fname, 'w', encoding='utf-8') as fh:
                json.dump(payload, fh, indent=2, ensure_ascii=False)
        except Exception:
            # Do not allow logging failures to break the pipeline
            return


class AzureOpenAIClient(LLMClient):
    """Azure OpenAI client implementation."""
    
    def __init__(self, config: Dict, api_key_override: Optional[str] = None):
        self.endpoint = config['endpoint']
        # Allow an explicit API key to be passed (e.g., from CLI); otherwise read from env var
        if api_key_override:
            self.api_key = api_key_override
        else:
            self.api_key = os.getenv(config['api_key_env'])
        self.deployment_name = config['deployment_name']
        self.api_version = config['api_version']
        self.model_config = config.get('model_config', {})
        # Load model capability mapping (prefer explicit mapping over heuristics)
        self.capabilities = {}
        caps_path = Path(self.model_config.get('capabilities_path', 'data/_configs/model_capabilities.yaml'))
        try:
            if caps_path.exists():
                with caps_path.open('r', encoding='utf-8') as fh:
                    caps_doc = yaml.safe_load(fh) or {}
                    model_caps = caps_doc.get('model_capabilities', {})

                    # Selector precedence:
                    # 1) explicit capability_selector in model_config or top-level config
                    # 2) deployment_name
                    selector = self.model_config.get('capability_selector') or config.get('capability_selector') or self.deployment_name
                    sel_key = (selector or '').lower()

                    # Try exact match, lower-case keys, or substring match
                    match = None
                    if sel_key in model_caps:
                        match = model_caps[sel_key]
                    else:
                        # try case-insensitive exact match
                        for k, v in model_caps.items():
                            if k.lower() == sel_key:
                                match = v
                                break
                        # substring fallback
                        if not match:
                            for k, v in model_caps.items():
                                if k.lower() in sel_key or sel_key in k.lower():
                                    match = v
                                    break

                    if match:
                        self.capabilities = match
        except Exception:
            # If capability file is malformed or unreadable, continue with heuristics
            self.capabilities = {}

        # Default to legacy param names unless overridden by model_config or capabilities
        self.token_param_name = self.model_config.get('token_param') or self.capabilities.get('token_param') or 'max_tokens'
        self.supports_temperature = self.model_config.get('supports_temperature') if 'supports_temperature' in self.model_config else self.capabilities.get('supports_temperature', True)
        self.supports_top_p = self.model_config.get('supports_top_p') if 'supports_top_p' in self.model_config else self.capabilities.get('supports_top_p', True)

        # Backwards-compatible heuristics for unspecified cases
        dn = (self.deployment_name or '').lower()
        if not self.model_config.get('token_param') and not self.capabilities:
            if 'gpt-5' in dn or 'gpt-4o' in dn or (dn.startswith('gpt-') and 'mini' in dn):
                self.token_param_name = 'max_completion_tokens'
                if 'supports_temperature' not in self.model_config:
                    self.supports_temperature = False
        
        if not self.api_key:
            raise ValueError(f"API key not found in environment variable: {config['api_key_env']}")
        
        # Try to import Azure OpenAI client
        try:
            from openai import AzureOpenAI
            self.client = AzureOpenAI(
                api_key=self.api_key,
                api_version=self.api_version,
                azure_endpoint=self.endpoint
            )
        except ImportError:
            raise ImportError("Azure OpenAI client not installed. Run: pip install openai")
        # Optional runtime attributes for logging
        # Consumers (e.g., generate_digest) may set _log_dir and _session_id on
        # the returned client to enable saving prompts/responses for diagnostics.
        self._log_dir = None
        self._session_id = None
    
    def generate_completion(self, prompt: str, **kwargs) -> str:
        """Generate a text completion."""
        # Build chat params for chat.completions
        params = {
            'model': self.deployment_name,
            'messages': [{'role': 'user', 'content': prompt}]
        }

        # Conditionally add temperature if model supports it.
        # Be conservative: only include temperature when explicitly provided
        # via kwargs or when the model_config explicitly defines it. Avoid
        # injecting a default sampling value which may be rejected by some
        # deployments (e.g. temperature=0.2 causing a 400 unsupported_value).
        if self.supports_temperature:
            if 'temperature' in kwargs:
                params['temperature'] = kwargs['temperature']
            elif 'temperature' in self.model_config:
                params['temperature'] = self.model_config['temperature']

        # Conditionally add top_p if supported (also conservative)
        if getattr(self, 'supports_top_p', True):
            if 'top_p' in kwargs:
                params['top_p'] = kwargs['top_p']
            elif 'top_p' in self.model_config:
                params['top_p'] = self.model_config['top_p']

        # Use configured token param name
        token_param = self.token_param_name or 'max_tokens'
        if token_param in kwargs:
            params[token_param] = kwargs[token_param]
        else:
            params[token_param] = self.model_config.get(token_param, self.model_config.get('max_tokens', 2000))

        max_retries = kwargs.get('max_retries', 3)

        for attempt in range(max_retries):
            try:
                response = self.client.chat.completions.create(**params)
                # Try to return standard chat content
                try:
                    return response.choices[0].message.content.strip()
                except Exception:
                    try:
                        return response.choices[0].text.strip()
                    except Exception:
                        return ''
            except Exception as e:
                err_text = str(e)

                # Try to extract structured error details if possible
                parsed_err = None
                try:
                    # often the exception string contains a JSON-like dict; try to find and load it
                    import re
                    m = re.search(r"\{\s*'error'\s*:\s*\{.*\}\s*\}", err_text.replace('"', "'"), re.DOTALL)
                    json_text = None
                    if m:
                        json_text = m.group(0).replace("'", '"')
                    else:
                        # fallback: try to parse any {...} block
                        m2 = re.search(r"\{.*\}", err_text, re.DOTALL)
                        if m2:
                            json_text = m2.group(0)

                    if json_text:
                        import json as _json
                        parsed_err = _json.loads(json_text)
                except Exception:
                    parsed_err = None

                # Inspect parsed_err to determine offending param or code
                param_name = None
                err_code = None
                if parsed_err and isinstance(parsed_err, dict):
                    err = parsed_err.get('error') or parsed_err
                    if isinstance(err, dict):
                        param_name = err.get('param')
                        err_code = err.get('code')

                # Additional heuristic: if the exception text mentions temperature/top_p but wasn't JSON,
                # try to detect it from the raw message (some providers return plain text errors)
                if not parsed_err:
                    lower = err_text.lower()
                    if 'temperature' in lower and ('does not support' in lower or 'unsupported value' in lower or 'not supported' in lower):
                        param_name = 'temperature'
                    if 'top_p' in lower or 'top p' in lower:
                        if 'does not support' in lower or 'unsupported value' in lower or 'not supported' in lower:
                            # prefer top_p if mentioned
                            param_name = 'top_p'

                # If the API complains about max_tokens unsupported, translate to max_completion_tokens
                handled = False
                if param_name == 'max_tokens' or (err_code == 'unsupported_parameter' and param_name == 'max_tokens'):
                    if 'max_tokens' in params:
                        val = params.pop('max_tokens')
                        params['max_completion_tokens'] = val
                        handled = True

                # If API complains about temperature unsupported value, remove or set to default allowed value
                if param_name == 'temperature' or (err_code == 'unsupported_value' and param_name == 'temperature'):
                    # Some models only accept default; remove to let API use default
                    if 'temperature' in params:
                        # Optionally set to 1 if config indicates default-only; safer to remove
                        params.pop('temperature', None)
                        handled = True

                # If we handled an issue, retry immediately (without waiting full backoff) up to remaining retries
                if handled:
                    try:
                        response = self.client.chat.completions.create(**params)
                        return response.choices[0].message.content.strip()
                    except Exception:
                        # fall through to normal retry/backoff
                        pass

                if attempt == max_retries - 1:
                    # Log the failure if logging is enabled
                    try:
                        self._maybe_log('completion_error', prompt, {'error': str(e)})
                    except Exception:
                        pass
                    raise e
                print(f"LLM attempt {attempt + 1} failed: {e}")
                time.sleep(2 ** attempt)  # Exponential backoff

        raise Exception("All LLM attempts failed")

    def generate_completion_with_usage(self, prompt: str, include_token_param: bool = True, **kwargs) -> tuple:
        """Generate a text completion and return (text, usage_object).

        This helper requests the completion from the API and returns the
        assistant text plus the usage object (if available) so callers can
        inspect prompt/completion token counts.
        """
        params = {
            'model': self.deployment_name,
            'messages': [{'role': 'user', 'content': prompt}]
        }

        # Include sampling params only if explicitly provided or configured
        if self.supports_temperature and 'temperature' in kwargs:
            params['temperature'] = kwargs['temperature']
        elif self.supports_temperature and 'temperature' in self.model_config:
            params['temperature'] = self.model_config['temperature']

        if getattr(self, 'supports_top_p', True) and 'top_p' in kwargs:
            params['top_p'] = kwargs['top_p']
        elif getattr(self, 'supports_top_p', True) and 'top_p' in self.model_config:
            params['top_p'] = self.model_config['top_p']

        # token param handling
        token_param = self.token_param_name or 'max_tokens'
        if include_token_param:
            if token_param in kwargs:
                params[token_param] = kwargs[token_param]
            elif token_param in self.model_config:
                params[token_param] = self.model_config.get(token_param)

        response = self.client.chat.completions.create(**params)

        # Extract text
        text = ''
        try:
            text = response.choices[0].message.content or ''
        except Exception:
            try:
                text = response.choices[0].text or ''
            except Exception:
                text = ''

        usage = getattr(response, 'usage', None)
        return (text.strip(), usage)

    def probe_deployment(self, timeout_seconds: int = 10) -> bool:
        """Run a minimal echo probe against the selected deployment to validate basic request params.

        Returns True if the probe succeeded and the deployment accepted the request shape; False otherwise.
        Results are cached on the instance to avoid repeated probes.
        """
        # Cache probe result
        if hasattr(self, '_probe_ok') and self._probe_ok is not None:
            return bool(self._probe_ok)

        probe_prompt = "Echo: PROBE-LLM-PING-20250919"

        # Build base probe params (no token param)
        base_params = {
            'model': self.deployment_name,
            'messages': [{'role': 'user', 'content': probe_prompt}]
        }

        # Optionally include sampling only if explicitly configured
        if self.supports_temperature and 'temperature' in self.model_config:
            base_params['temperature'] = self.model_config.get('temperature')
        if getattr(self, 'supports_top_p', False) and 'top_p' in self.model_config:
            base_params['top_p'] = self.model_config.get('top_p')

        # Prepare a list of candidate param shapes to try, ordered by
        # conservative preference: omit token param first (o4-mini echoes on
        # no token param), then try the explicit token param.
        token_param = self.token_param_name or 'max_tokens'
        shapes = [dict(base_params), dict(base_params)]
        shapes[1][token_param] = 10

        last_exc = None
        for params in shapes:
            try:
                response = self.client.chat.completions.create(**params)

                # Try to extract content and usage details
                content = None
                completion_tokens = None
                try:
                    content = response.choices[0].message.content
                except Exception:
                    content = None
                try:
                    completion_tokens = getattr(response, 'usage', None) and getattr(response.usage, 'completion_tokens', None)
                except Exception:
                    completion_tokens = None

                # Accept if the probe string is present OR if the model produced
                # nonzero completion tokens (some deployments return empty
                # assistant message but still consume completion tokens).
                ok = False
                if content and 'PROBE-LLM-PING-20250919' in content:
                    ok = True
                elif completion_tokens and completion_tokens > 0:
                    ok = True

                if ok:
                    self._probe_ok = True
                    return True

            except Exception as e:
                last_exc = e
                # try the next shape
                continue

        # If none succeeded, cache failure and return False
        self._probe_ok = False
        if last_exc:
            # For visibility in callers, attach last exception string
            try:
                self._probe_last_exception = str(last_exc)
            except Exception:
                self._probe_last_exception = None
        return False
    
    def generate_json_completion(self, prompt: str, **kwargs) -> Dict:
        """Generate a JSON completion."""
        # Add JSON formatting instruction to prompt
        json_prompt = f"{prompt}\n\nPlease respond with valid JSON only."

        # Optional explicit log name for diagnostics (operation token)
        log_name = kwargs.pop('log_name', None)

        response_text = self.generate_completion(json_prompt, **kwargs)
        # Log raw prompt/response if logging is enabled. The explicit
        # log_name (if provided) will be used as the leading token in the
        # filename; otherwise we fallback to 'json_raw'.
        try:
            self._maybe_log(log_name or 'json_raw', json_prompt, response_text)
        except Exception:
            pass
        
        # Try to parse JSON from response
        try:
            return json.loads(response_text)
        except json.JSONDecodeError:
            # Try to extract JSON from markdown code blocks
            import re
            json_match = re.search(r'```json\n(.*?)\n```', response_text, re.DOTALL)
            if json_match:
                return json.loads(json_match.group(1))
            
            # Try to extract JSON from the response
            json_match = re.search(r'\{.*\}', response_text, re.DOTALL)
            if json_match:
                return json.loads(json_match.group(0))
            # If parsing still fails, return a helpful fallback dict so callers
            # (summarizer/selector) can continue operating rather than raising.
            # Heuristic fallback:
            #  - summary: first 1-2 sentences or first paragraph from the raw text
            #  - key_points: try to pull bullet lines, else empty list
            #  - decision_points: attempt to extract sentences containing 'decis' or 'decision'
            #  - citations: none (caller may fill or ignore)
            raw = response_text.strip()

            # Extract first paragraph (split by blank line)
            para = raw.split('\n\n', 1)[0]

            # Heuristic: take up to first two sentences. Use a simple sentence
            # splitter (avoid heavy NLP dependencies) — split on punctuation
            sents = [s.strip() for s in re.split(r'(?<=[.!?])\s+', para) if s.strip()]

            summary_text = ' '.join(sents[:2]) if sents else para

            # Extract bullet-like lines starting with -, * or numbered lists
            bullets = re.findall(r'^(?:[-*\u2022]\s+|\d+\.)(.+)$', raw, flags=re.MULTILINE)
            key_points = [b.strip() for b in bullets[:5]] if bullets else []

            # Decision sentences heuristics
            decision_sents = [s for s in sents if 'decis' in s.lower() or 'decision' in s.lower() or 'consensus' in s.lower()]

            fallback = {
                'summary': summary_text or raw[:300],
                'key_points': key_points,
                'decision_points': decision_sents or ["No formal decisions made in this thread"],
                'implications': '',
                'citations': [],
                '__raw_text': raw
            }

            return fallback


class StubLLMClient(LLMClient):
    """Stub LLM client for testing without API costs."""
    
    def __init__(self, config: Dict):
        self.config = config
        print("Using stub LLM client - no real API calls will be made")
        # Stub also supports optional logging attributes to mirror real client
        self._log_dir = None
        self._session_id = None
    
    def generate_completion(self, prompt: str, **kwargs) -> str:
        """Generate a mock completion."""
        # Extract thread info from prompt if possible
        if "governance" in prompt.lower():
            return "This thread discusses important governance matters for the Debian project, including policy decisions and procedural updates."
        elif "package" in prompt.lower():
            return "This thread focuses on package management, including new package introductions, maintenance issues, and ecosystem changes."
        else:
            text = "This thread contains technical discussion among Debian developers about project improvements and best practices."
            try:
                self._maybe_log('completion', prompt, text)
            except Exception:
                pass
            return text
    
    def generate_json_completion(self, prompt: str, **kwargs) -> Dict:
        """Generate a mock JSON completion.

        Accepts an optional kwarg 'log_name' which will be used as the
        leading token in the log filename. Ensures the stub logs using the
        provided operation token so filenames start with that token.
        """
        log_name = kwargs.pop('log_name', None)
        # Heuristic: if the prompt asks for a selection decision, return a decision JSON
        low = prompt.lower()
        # Detect batch selection prompt
        if 'review the following' in low and 'selected' in low:
            import re
            ids = re.findall(r'Thread:\s*(\S+)', prompt)
            selected_ids = ids[:10]
            selected = [{'thread_id': tid, 'reason': 'High pre-rank score / governance relevance (stub)'} for tid in selected_ids]
            borderline = []
            excluded = [{'thread_id': tid, 'reason': 'Low impact (stub)'} for tid in ids[10:]]

            result = {
                'selected': selected,
                'borderline': borderline,
                'excluded': excluded
            }
            try:
                self._maybe_log(log_name or 'selection', prompt, result)
            except Exception:
                pass
            return result

        # Simple heuristic based on keywords in the prompt for single-thread selection
        if 'decide whether a candidate thread should be included' in low or 'decide whether a mailing-list thread should be included' in low:
            if 'governance' in low or 'decision' in low:
                result = {
                    'decision': 'include',
                    'reason': 'Flags indicate governance/decision relevance',
                    'score': 0.95,
                    'tags': ['governance']
                }
                try:
                    self._maybe_log(log_name or 'selection', prompt, result)
                except Exception:
                    pass
                return result
            if 'package' in low:
                result = {
                    'decision': 'include',
                    'reason': 'Technical package discussion of broader interest',
                    'score': 0.85,
                    'tags': ['package']
                }
                try:
                    self._maybe_log(log_name or 'selection', prompt, result)
                except Exception:
                    pass
                return result
            result = {
                'decision': 'reject',
                'reason': 'Low-impact or routine coordination',
                'score': 0.2,
                'tags': []
            }
            try:
                self._maybe_log(log_name or 'selection', prompt, result)
            except Exception:
                pass
            return result

        # Otherwise, behave like the summarizer stub
        result = {
            "summary": self.generate_completion(prompt, **kwargs),
            "key_points": [
                "Important technical decision discussed",
                "Community consensus being built",
                "Implementation details clarified"
            ],
            "decision_points": ["No formal decisions made in this thread"],
            "citations": ["msg00001", "msg00002"]
        }
        try:
            # Record the stubbed prompt/response for parity with real client logs
            self._maybe_log(log_name or 'json_raw', prompt, result)
        except Exception:
            pass

        return result


def create_llm_client(config_path: str = "config/phase5_config.yaml", use_stub: bool = False, azure_key_override: Optional[str] = None, azure_deployment_override: Optional[str] = None) -> LLMClient:
    """Create an LLM client based on configuration.

    This function will try several candidate locations for the phase5 config file in order:
      1) the provided config_path
      2) data/_configs/phase5_config.yaml
      3) <package>/config/phase5_config.yaml

    This mirrors the lookup logic used by DigestGenerator.
    """

    # Resolve configuration path candidates
    cfg_candidates = [Path(config_path), Path('data') / '_configs' / 'phase5_config.yaml', Path(__file__).parent / 'config' / 'phase5_config.yaml']
    cfg_file = None
    for p in cfg_candidates:
        if p and p.exists():
            cfg_file = p
            break

    if cfg_file is None:
        raise FileNotFoundError(f"Phase5 config not found. Tried: {cfg_candidates}")

    with cfg_file.open('r', encoding='utf-8') as f:
        config = yaml.safe_load(f)
    
    if use_stub:
        return StubLLMClient(config)

    # Resolve which named deployment to use
    azure_cfg = config.get('azure_openai', {})
    deployments = azure_cfg.get('deployments', {})
    selected = azure_deployment_override or os.getenv('AZURE_DEPLOYMENT') or azure_cfg.get('selected_deployment')
    deployment_cfg = None
    if selected:
        # prefer exact key match
        deployment_cfg = deployments.get(selected) or deployments.get(selected.lower())

    # if not found, but there is exactly one deployment, use it
    if not deployment_cfg and len(deployments) == 1:
        deployment_cfg = list(deployments.values())[0]

    if not deployment_cfg:
        print("Azure deployment not selected or not found in config; falling back to stub client")
        return StubLLMClient(config)

    # Merge top-level model_config into deployment config for convenience
    merged_cfg = dict(deployment_cfg)
    merged_cfg['model_config'] = config.get('model_config', {})

    # Try to create Azure OpenAI client
    try:
        return AzureOpenAIClient(merged_cfg, api_key_override=azure_key_override)
    except Exception as e:
        print(f"Failed to create Azure OpenAI client: {e}")
        print("Falling back to stub client")
        return StubLLMClient(config)


class ThreadSummarizer:
    """Generate LLM-powered summaries for individual threads."""
    
    def __init__(self, llm_client: LLMClient):
        self.llm_client = llm_client
    
    def summarize_thread(self, thread_data: Dict, log_name: Optional[str] = None) -> Dict:
        """Generate a comprehensive summary for a single thread."""
        
        prompt = self._build_summary_prompt(thread_data)
        
        try:
            # Request structured JSON response. Accept an optional log_name so
            # per-summary logs can be written with filenames starting with the
            # provided token (e.g., 'summary-3-<threadid>').
            summary = self.llm_client.generate_json_completion(prompt, log_name=log_name)
            
            # Ensure required fields exist
            required_fields = ['summary', 'key_points', 'decision_points', 'citations']
            for field in required_fields:
                if field not in summary:
                    summary[field] = []
            
            # Add metadata
            summary['thread_id'] = thread_data['thread_id']
            summary['tier'] = thread_data['tier']
            summary['flags'] = thread_data['flags']
            summary['subject'] = thread_data['root_subject']
            summary['pre_rank_score'] = thread_data['scores']['pre_rank_score']
            summary['generation_timestamp'] = time.strftime('%Y-%m-%d %H:%M:%S')
            
            return summary
            
        except Exception as e:
            print(f"Error summarizing thread {thread_data['thread_id']}: {e}")
            # Return fallback summary
            return {
                'thread_id': thread_data['thread_id'],
                'tier': thread_data['tier'],
                'subject': thread_data['root_subject'],
                'pre_rank_score': thread_data['scores']['pre_rank_score'],
                'summary': f"Thread about: {thread_data['root_subject']}",
                'key_points': ["Summary generation failed"],
                'decision_points': ["Unable to analyze decisions"],
                'citations': [event['message_id'] for event in thread_data['timeline_events'][:2]],
                'error': str(e),
                'generation_timestamp': time.strftime('%Y-%m-%d %H:%M:%S')
            }
    
    def _build_summary_prompt(self, thread_data: Dict) -> str:
        """Build the prompt for thread summarization."""
        
        # Extract key information
        subject = thread_data['root_subject']
        timeline = thread_data['timeline_events']
        flags = thread_data['flags']
        
        # Build timeline text
        timeline_text = ""
        for i, event in enumerate(timeline[:5]):  # Max 5 events for prompt
            timeline_text += f"{i+1}. [{event['timestamp']}] {event['sender']}\n"
            timeline_text += f"   Action: {event['action_type']}\n"
            timeline_text += f"   Content: {event['content_preview']}\n\n"
        
        # Build flags text
        active_flags = [flag for flag, active in flags.items() if active]
        flags_text = ", ".join(active_flags) if active_flags else "None"
        
        prompt = f"""Analyze this Debian mailing list thread and provide a structured summary.

THREAD SUBJECT: {subject}

THREAD FLAGS: {flags_text}

TIMELINE OF MESSAGES:
{timeline_text}

Please analyze this thread and respond with JSON containing:
{{
  "summary": "2-3 sentence overview of the thread's main topic and outcome",
  "key_points": ["list", "of", "3-5", "most", "important", "points"],
  "decision_points": ["list", "of", "any", "decisions", "made", "or", "consensus", "reached"],
  "implications": "What this means for Debian developers or users",
  "citations": ["list", "of", "message_ids", "that", "support", "key", "claims"]
}}

Focus on:
- Technical decisions and their rationale
- Policy or governance implications
- Impact on the Debian ecosystem
- Unresolved questions or ongoing discussions

Be concise but informative. Include message IDs in citations for verification."""

        return prompt


class ThreadSelector:
    """Use the LLM to decide whether a candidate thread should be included in the digest.

    The selector returns a dict with keys:
      - decision: 'include' or 'reject'
      - reason: short human-readable rationale
      - score: optional numeric confidence (0-1)
      - tags: list of reasons/labels (e.g., ['governance','decision'])
    """

    def __init__(self, llm_client: LLMClient):
        self.llm_client = llm_client

    def evaluate_candidate(self, thread_data: Dict) -> Dict:
        prompt = self._build_selection_prompt(thread_data)
        raw_response = None
        try:
            # request JSON response from LLM
            response = self.llm_client.generate_json_completion(prompt)
            raw_response = response
        except Exception as e:
            # Save exception as raw_response for debugging
            response = {}
            raw_response = {'error': str(e)}

        # Attempt to extract a decision from the response
        decision = None
        reason = None
        score = 0.0
        tags = []

        if isinstance(response, dict):
            # Common keys we might expect
            if 'decision' in response:
                decision = str(response.get('decision')).lower()
            elif 'selected' in response and isinstance(response.get('selected'), bool):
                decision = 'include' if response.get('selected') else 'reject'
            elif response.get('include') in (True, False):
                decision = 'include' if response.get('include') else 'reject'

            reason = response.get('reason') or response.get('explanation')
            score = float(response.get('score', 0.0) or 0.0)
            tags = response.get('tags', []) or []

        # If LLM didn't return a clear decision, try to infer from textual fields
        if not decision:
            text_blob = ''
            try:
                text_blob = json.dumps(raw_response) if raw_response is not None else ''
            except Exception:
                text_blob = str(raw_response)

            text_lower = text_blob.lower()
            # Look for stronger, unambiguous incl/excl signals rather than single-word 'no'
            include_indicators = ['include', 'selected', 'recommend include', 'should be included', 'select for inclusion', 'yes include']
            reject_indicators = ['reject', 'exclude', 'do not include', "don't include", 'do not select', 'not include', 'skip this thread']

            if any(ind in text_lower for ind in include_indicators):
                decision = 'include'
                reason = reason or 'Inferred include from LLM text'
            elif any(ind in text_lower for ind in reject_indicators):
                decision = 'reject'
                reason = reason or 'Inferred reject from LLM text'

        # Final fallback heuristics: prefer including high pre-rank or governance/decision-flagged threads
        flags = thread_data.get('flags', {})
        pre_rank = thread_data.get('scores', {}).get('pre_rank_score', 0.0)
        if not decision:
            if flags.get('governance_flag') or flags.get('decision_flag') or pre_rank >= 0.8:
                decision = 'include'
                reason = reason or 'Fallback: high pre-rank score or governance/decision flag'
                score = max(score, 0.6)
                tags = tags or [k.replace('_flag', '') for k, v in flags.items() if v]
            else:
                decision = 'reject'
                reason = reason or 'LLM returned no actionable decision; fallback reject'

        # Normalize decision values
        if decision not in ('include', 'reject'):
            decision = 'reject'

        return {
            'decision': decision,
            'reason': reason or 'No reason provided',
            'score': float(score),
            'tags': tags,
            'raw_response': raw_response
        }

    def _build_selection_prompt(self, thread_data: Dict) -> str:
        subject = thread_data.get('root_subject', '')
        flags = thread_data.get('flags', {})
        scores = thread_data.get('scores', {})

        flags_text = ', '.join([k for k, v in flags.items() if v]) or 'None'

        timeline_preview = ''
        for i, ev in enumerate(thread_data.get('timeline_events', [])[:4]):
            timeline_preview += f"{i+1}. [{ev.get('timestamp')}] {ev.get('sender')} - {ev.get('content_preview')[:140]}\n"
        # Soft-prompt tuning: give the model extra guidance about edge cases we want
        # to exclude (boilerplate external inquiries, unsubscribe/mailing-list
        # commands, novice 'how-to' questions) while ensuring that clear security
        # or archive-impact signals still pass through. The selector is not a
        # prefilter; it should still explain its decision and provide a numeric
        # score and short reason for auditing.

        prompt = f"""You are an assistant that decides whether a mailing-list thread should be included in a concise monthly digest for Debian developers.

THREAD SUBJECT: {subject}
THREAD FLAGS: {flags_text}
PRE-RANK SCORES: {scores}

TIMELINE PREVIEW:
{timeline_preview}

Soft guidance (use as heuristics, but always explain):
- Do NOT select threads that are clearly templated external inquiries or legal/consultation boilerplate (phrases like "please consult", "by consulting", contact form instructions) unless the thread explicitly mentions security vulnerabilities (CVE, vulnerability, exploit, remote code execution, privilege escalation) or concrete maintainer action items.
- Do NOT select one-line mailing-list commands or mis-sent commands like "unsubscribe", "subscribe", "remove me".
- Prefer rejecting basic beginner "how do I compile" or other 101-level how‑tos that are pure user troubleshooting without packaging or security context.
- Prefer selecting threads that mention governance, project-level policy changes, archive/infrastructure impact (wanna-build, FTP Master, dak), mass maintainer actions (mass bug filing), or confirmed security discussions.

Return a JSON object only with the following fields (respond with valid JSON only):
{
    "decision": "include" or "reject",
    "reason": "A short rationale (1-2 sentences) explaining the choice",
    "score": 0.0,  # confidence between 0 and 1
    "tags": ["optional", "labels", "like_governance_or_decision"]
}

If you reject a thread, include a concise reason mentioning which soft-guidance rule applied (e.g., "templated external inquiry", "mailing-list command", "novice how-to"). If you include a thread, prefer short tags like [governance, security, maintainer-impact]. Be brief and explicit."""

        return prompt

    def evaluate_batch(self, candidates: List[Dict], max_select: int = 20, log_name: str | None = None) -> Dict:
        """Evaluate a batch of candidates and return grouped decisions.

        Returns dict with keys: selected, borderline, excluded — each a list of entries with thread_id and reason.
        """
        # Build fact cards for each candidate
        fact_cards = []
        for c in candidates:
            flags = [k for k, v in c.get('features', {}).items() if k.endswith('_flag') and v]
            card = {
                'thread_id': c['thread_id'],
                'subject': c.get('root_subject', ''),
                'tier': c.get('pre_rank', {}).get('tier'),
                'pre_rank_score': c.get('pre_rank', {}).get('pre_rank_score', 0.0),
                'flags': flags,
                'message_count': c.get('phase3_thread_data', {}).get('message_count', 0)
            }
            fact_cards.append(card)

        # Create a batch prompt
        fact_cards_text = ''
        for fc in fact_cards:
            fact_cards_text += f"Thread: {fc['thread_id']}\nSubject: {fc['subject']}\nTier: {fc['tier']} | Score: {fc['pre_rank_score']}\nFlags: {', '.join(fc['flags'])}\nMessages: {fc['message_count']}\n\n"

        prompt = f"""You are an expert analyst. Review the following {len(fact_cards)} thread candidates and select up to {max_select} for inclusion in a monthly digest. Return JSON with three lists: selected, borderline, excluded. Each list item should include thread_id and a one-sentence reason.

Candidates:
{fact_cards_text}

Respond with JSON only.
"""

        try:
            # Forward explicit log_name so logs are named usefully
            response = self.llm_client.generate_json_completion(prompt, log_name=log_name)
            # Validate shape: if the response is a generic fallback dict (e.g., from
            # generate_json_completion when parsing failed) it may not contain the
            # expected 'selected'/'borderline'/'excluded' lists. In that case, raise
            # to trigger the fallback heuristic below.
            if not isinstance(response, dict) or not any(k in response for k in ('selected', 'borderline', 'excluded')):
                raise ValueError('Malformed selection response; falling back to local heuristic')
        except Exception as e:
            # Fallback simple heuristic
            selected = []
            borderline = []
            excluded = []
            # Include all Tier A with high score
            for c in candidates:
                tier = c.get('pre_rank', {}).get('tier')
                score = c.get('pre_rank', {}).get('pre_rank_score', 0.0)
                entry = {'thread_id': c['thread_id'], 'reason': 'Fallback include based on tier/score' if score >= 0.8 else 'Fallback excluded'}
                if tier == 'A' and score >= 0.8:
                    selected.append(entry)
                else:
                    excluded.append(entry)

            return {'selected': selected, 'borderline': borderline, 'excluded': excluded, 'raw_response': {'error': str(e)}}

        # Normalize response into expected lists
        selected = response.get('selected') or []
        borderline = response.get('borderline') or []
        excluded = response.get('excluded') or []

        # If the model returned a single list of thread_ids, try to coerce
        if isinstance(selected, list) and selected and isinstance(selected[0], str):
            selected = [{'thread_id': tid, 'reason': ''} for tid in selected]

        return {'selected': selected, 'borderline': borderline, 'excluded': excluded, 'raw_response': response}


if __name__ == "__main__":
    # Test the LLM client
    print("Testing LLM client...")
    
    # Test with real Azure client first
    try:
        client = create_llm_client(use_stub=False)
        
        test_prompt = "Summarize this technical discussion about Debian package management."
        print("Testing real Azure OpenAI client...")
        response = client.generate_completion(test_prompt)
        print(f"Azure response: {response}")
        
        # Test JSON completion
        json_response = client.generate_json_completion(test_prompt)
        print(f"Azure JSON response: {json_response}")
        
    except Exception as e:
        print(f"Azure client failed: {e}")
        print("Falling back to stub client...")
        
        # Test with stub client
        client = create_llm_client(use_stub=True)
        
        test_prompt = "Summarize this technical discussion about Debian package management."
        response = client.generate_completion(test_prompt)
        print(f"Stub response: {response}")
        
        # Test JSON completion
        json_response = client.generate_json_completion(test_prompt)
        print(f"Stub JSON response: {json_response}")
    
    print("\nLLM client test completed!")