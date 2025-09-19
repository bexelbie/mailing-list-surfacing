"""Utility to probe Phase 5 LLM deployments.

Creates a client using the same config lookup as the pipeline, runs a conservative echo probe,
and prints raw response and a short parsed preview. Intended for interactive debugging.

Usage examples (PowerShell):

# Use env var for key (recommended)
# $env:AZURE_OPENAI_KEY = '...'
# python -m phase5.tools.model_probe --deployment gpt-5-chat

# Or pass key on CLI (avoids persisting in env)
# python -m phase5.tools.model_probe --deployment gpt-5-chat --azure-key YOUR_KEY_HERE

This script intentionally does NOT hardcode or store API keys.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from phase5.llm_client import create_llm_client


def main(argv=None):
    p = argparse.ArgumentParser(description="Probe a Phase5 LLM deployment for basic request compatibility")
    p.add_argument('--deployment', '-d', help='Named deployment key from phase5_config.yaml', required=True)
    p.add_argument('--azure-key', help='Azure OpenAI API key (overrides env var)')
    p.add_argument('--config-path', help='Optional path to phase5_config.yaml', default='config/phase5_config.yaml')
    p.add_argument('--timeout', type=int, default=10, help='Probe timeout seconds')
    p.add_argument('--use-stub', action='store_true', help='Use stub client instead of real API')
    p.add_argument('--param-tests', action='store_true', help='Run systematic parameter-shape tests (token param names, sampling flags)')

    args = p.parse_args(argv)

    # Use provided key or env var; don't print keys
    api_key = args.azure_key or os.getenv('AZURE_OPENAI_KEY') or os.getenv('AZURE_OPENAI_KEY_EASTUS2')

    if not api_key and not args.use_stub:
        print('No API key provided via --azure-key or AZURE_OPENAI_KEY / AZURE_OPENAI_KEY_EASTUS2 env vars. Use --use-stub to run without a key.')
        sys.exit(2)

    # Create LLM client using shared factory
    try:
        client = create_llm_client(config_path=args.config_path, use_stub=args.use_stub, azure_key_override=api_key, azure_deployment_override=args.deployment)
    except FileNotFoundError as e:
        print(f'Config file not found: {e}')
        sys.exit(2)
    except Exception as e:
        print(f'Error creating LLM client: {e}')
        sys.exit(2)

    print(f'Created client for deployment: {args.deployment} (stub={args.use_stub})')

    # Run the probe_deployment method if available
    probe_ok = False
    try:
        probe_ok = client.probe_deployment(timeout_seconds=args.timeout)
    except Exception as e:
        print(f'Probe raised exception: {e}')

    print(f'Probe result: {probe_ok}')
    # If probe succeeded, perform a diagnostic call printing raw structure
    if probe_ok or args.use_stub:
        test_prompt = "Echo: PROBE-LLM-PING-20250919\nPlease include the phrase PROBE-LLM-PING-20250919 in your response."
        print('\nSending a diagnostic generation request (conservative) ...')
        try:
            # Try to call generate_completion and also generate_json_completion to see behavior
            text = client.generate_completion(test_prompt, max_retries=1, max_tokens=40)
            print('\nParsed text output:')
            print(text[:1000])
        except Exception as e:
            print(f'generate_completion failed: {e}')

        # Attempt JSON completion as well (may fail for some providers)
        try:
            json_probe_prompt = '{"probe":"please reply with a JSON containing \'probe\': \'ok\' and \'echo\': \'PROBE-LLM-PING-20250919\' }'
            j = client.generate_json_completion(json_probe_prompt, max_retries=1, max_tokens=200)
            print('\nParsed JSON output:')
            print(json.dumps(j, indent=2)[:4000])
        except Exception as e:
            print(f'generate_json_completion failed: {e}')

        # Optional param-shape tests
    # Run param-tests regardless of whether the conservative probe passed (useful for diagnostics)
    if args.param_tests:
        run_param_tests(client)
    else:
        print('Probe failed; skipping diagnostic generation requests.')


def run_param_tests(client):
    """Run low-level parameter-shape tests against the provided client's chat completion endpoint."""
    print('\nRunning systematic parameter-shape tests...')
    base = {'model': client.deployment_name, 'messages': [{'role': 'user', 'content': 'Echo PROBE-LLM-PING-20250919'}]}

    tests = [
        ("max_tokens + temperature", dict(base, **{'max_tokens': 10, 'temperature': 0.0})),
        ("max_completion_tokens only", dict(base, **{'max_completion_tokens': 10})),
        ("no token param", dict(base)),
        ("max_completion_tokens + top_p", dict(base, **{'max_completion_tokens': 10, 'top_p': 1.0})),
    ]

    for label, params in tests:
        print(f"\n--- TEST: {label}")
        print('params:', params)
        try:
            resp = client.client.chat.completions.create(**params)
            print('raw repr:', repr(resp)[:4000])
            try:
                msg = resp.choices[0].message.content
                print('message.content:', repr(msg)[:1000])
            except Exception:
                print('No message.content available')
            try:
                print('usage:', getattr(resp, 'usage', None))
            except Exception:
                pass
        except Exception as e:
            print('Exception:', e)


if __name__ == '__main__':
    main()
