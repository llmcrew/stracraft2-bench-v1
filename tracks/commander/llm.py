"""OpenAI-compatible HTTP transport for a single Terran Commander with env-only credentials."""
import asyncio
import json
import os
import re
import time

import aiohttp

from .schema import (
    ABILITY_CATALOG,
    BUILD_CATALOG,
    CATALOG_VERSION,
    GROUPS,
    GROUP_SELECTORS,
    LANDMARKS,
    MAX_ORDERS_PER_ROUND,
    RESEARCH_CATALOG,
    TRAIN_CATALOG,
    sha256_text,
)

ENV_NAME_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]{0,127}$')

SYSTEM_PROMPT = (
    'You are the Terran Commander in StarCraft II. Every 336 game_loop (~15 game seconds) you receive '
    'a neutral observation of your own side and bounded round history, and return at most '
    f'{MAX_ORDERS_PER_ROUND} orders as one JSON object.\n'
    'Return ONLY JSON matching {"orders": [...]} with optional public string "rationale" (at most 1200 characters): '
    'briefly assess the situation, summarize your plan, and explain why you chose these orders.\n'
    'Each order requires unique string "order_id" (repeating an identical order with the same order_id is deduplicated), '
    '"type", and optional integer "priority" (1..100).\n'
    'Supported order types and fields:\n'
    '- set_economy: {"order_id", "type": "set_economy", "target_scvs": 0..100, "gas_workers": 0..12}\n'
    f'- build: {{"order_id", "type": "build", "item": one of {sorted(BUILD_CATALOG)}, "count": 1..4, "target": landmark or [x,y]}}\n'
    f'- train: {{"order_id", "type": "train", "item": one of {sorted(TRAIN_CATALOG)}, "count": 1..20, "group": one of {list(GROUPS)}}}\n'
    f'- research: {{"order_id", "type": "research", "item": one of {sorted(RESEARCH_CATALOG)}}}\n'
    f'- assign_group: {{"order_id", "type": "assign_group", "group": one of {list(GROUPS)}, "unit_type": unit|"all_combat", "count": 1..100, "from_group": group}}\n'
    '- scout: {"order_id", "type": "scout", "unit_type": "scv"|"marine", "target": landmark or [x,y], "group": "scout"}\n'
    f'- move / retreat: {{"order_id", "type": "move"|"retreat", "group": one of {list(GROUP_SELECTORS)}, "target": landmark or [x,y]}}\n'
    '- attack: {"order_id", "type": "attack", "group": selector, "target": landmark or [x,y]} OR {"target_tag": visible_enemy_tag}\n'
    '- siege: {"order_id", "type": "siege", "group": selector, "mode": "siege"|"unsiege"}\n'
    f'- use_ability: {{"order_id", "type": "use_ability", "ability": one of {sorted(ABILITY_CATALOG)}, "target": landmark or [x,y] (for scan/mule), "group": selector (for stim)}}\n'
    f'Landmarks: {list(LANDMARKS)}. Remembered contacts represent last-seen positions, not live positions.'
)


def _redact(text, secret):
    if secret and len(secret) >= 4 and secret in text:
        return text.replace(secret, '<REDACTED>')
    return text


class OpenAICompatibleCommander:
    """Async `/chat/completions` client; diagnostic reasoning is separate from the decision payload."""

    def __init__(
        self,
        *,
        model,
        base_url=None,
        api_key_env='SC2_COMMANDER_API_KEY',
        temperature=0.0,
        max_tokens=1024,
        reasoning_effort=None,
        input_cost_per_million=None,
        output_cost_per_million=None,
        system_prompt=SYSTEM_PROMPT,
    ):
        if not isinstance(model, str) or not model.strip():
            raise ValueError('model must be a non-empty string')
        resolved_url = (base_url if base_url is not None else os.environ.get('SC2_COMMANDER_API_BASE', '')).strip()
        if not resolved_url or not resolved_url.startswith(('http://', 'https://')):
            raise ValueError('base_url must be an http:// or https:// OpenAI-compatible API base URL')
        if not isinstance(api_key_env, str) or not ENV_NAME_RE.match(api_key_env):
            raise ValueError('api_key_env must be an environment variable name, never a raw secret')

        self.model = model.strip()
        self.base_url = resolved_url.rstrip('/')
        self.api_key_env = api_key_env
        self.temperature = float(temperature)
        self.max_tokens = int(max_tokens)
        self.reasoning_effort = reasoning_effort
        self.input_cost_per_million = input_cost_per_million
        self.output_cost_per_million = output_cost_per_million
        self.system_prompt = system_prompt
        self.prompt_sha256 = sha256_text(system_prompt)

    def _read_api_key(self):
        secret = os.environ.get(self.api_key_env, '').strip()
        if not secret:
            raise RuntimeError(f'missing API key in environment variable {self.api_key_env}')
        return secret

    def check_readiness(self):
        has_key = bool(os.environ.get(self.api_key_env, '').strip())
        return {
            'kind': 'openai_compatible',
            'model': self.model,
            'base_url': self.base_url,
            'api_key_env': self.api_key_env,
            'api_key_present': has_key,
            'catalog_version': CATALOG_VERSION,
            'prompt_sha256': self.prompt_sha256,
        }

    def manifest_info(self):
        return {
            'kind': 'openai_compatible',
            'model': self.model,
            'base_url': self.base_url,
            'api_key_env': self.api_key_env,
            'temperature': self.temperature,
            'max_tokens': self.max_tokens,
            'reasoning_effort': self.reasoning_effort,
            'prompt_sha256': self.prompt_sha256,
        }

    async def decide(self, request):
        secret = self._read_api_key()
        user_payload = {
            'round_index': request['round_index'],
            'game_loop': request['game_loop'],
            'max_orders': request['max_orders'],
            'observation': request['observation'],
            'history': request['history'],
        }
        body = {
            'model': self.model,
            'messages': [
                {'role': 'system', 'content': self.system_prompt},
                {'role': 'user', 'content': json.dumps(user_payload, ensure_ascii=False, separators=(',', ':'))},
            ],
            'temperature': self.temperature,
            'max_tokens': self.max_tokens,
        }
        if self.reasoning_effort is not None:
            body['reasoning_effort'] = self.reasoning_effort
        headers = {
            'Authorization': f'Bearer {secret}',
            'Content-Type': 'application/json',
            # OpenCode Go rejects generic HTTP-library agents and requests without a stable per-conversation session.
            'User-Agent': 'sc2-commander/1.0',
            'x-opencode-session': request['round_id'].rsplit(':', 2)[0],
        }
        endpoint = f'{self.base_url}/chat/completions'
        t0 = time.perf_counter()
        try:
            async with aiohttp.ClientSession(trust_env=False) as session:
                async with session.post(endpoint, json=body, headers=headers) as resp:
                    raw_bytes = await resp.read()
                    status = resp.status
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise RuntimeError(_redact(f'{type(exc).__name__}: {exc}', secret)) from None

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if status >= 400:
            snippet = _redact(raw_bytes.decode('utf-8', errors='replace'), secret)[:240]
            raise RuntimeError(f'HTTP {status}: {snippet}')

        try:
            data = json.loads(raw_bytes.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f'invalid API JSON response: {exc}') from None

        choices = data.get('choices')
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise RuntimeError('missing choices[0] in chat completion response')

        message = choices[0].get('message')
        if not isinstance(message, dict):
            raise RuntimeError('missing choices[0].message in chat completion response')

        content = message.get('content')
        reasoning_source = None
        reasoning = None
        for key in ('reasoning_content', 'reasoning', 'reasoning_details', 'thinking'):
            if message.get(key):
                reasoning_source, reasoning = key, message[key]
                break
        if isinstance(content, list):
            text_parts = []
            reasoning_parts = []
            for part in content:
                if not isinstance(part, dict):
                    continue
                kind = part.get('type')
                text = part.get('text')
                if kind in ('text', 'output_text') and isinstance(text, str):
                    text_parts.append(text)
                elif kind in ('reasoning', 'thinking') and reasoning_source is None:
                    text = text or part.get(kind)
                    if isinstance(text, str) and text:
                        reasoning_parts.append(text)
            content = '\n'.join(text_parts)
            if reasoning_parts:
                reasoning_source, reasoning = 'content', '\n'.join(reasoning_parts)

        # Redact before either clipping diagnostics or handing the complete decision to a controller.
        secrets = {secret, os.environ.get('SC2_API_KEY', '').strip(), os.environ.get('SC2_COMMANDER_API_KEY', '').strip()}
        spellings = sorted({
            spelling
            for value in secrets if len(value) >= 4
            for spelling in (value, json.dumps(value, ensure_ascii=False)[1:-1], json.dumps(value)[1:-1])
        }, key=lambda value: (-len(value), value))

        def redact_reply(text):
            for spelling in spellings:
                text = _redact(text, spelling)
            return text

        content = redact_reply(content) if isinstance(content, str) else None
        provider_reasoning = None
        if reasoning_source is not None:
            if not isinstance(reasoning, str):
                reasoning = json.dumps(reasoning, ensure_ascii=False)
            reasoning = redact_reply(reasoning)
            provider_reasoning = {
                'source': reasoning_source, 'text': reasoning[:20000], 'truncated': len(reasoning) > 20000,
            }

        usage = data.get('usage') if isinstance(data.get('usage'), dict) else {}
        prompt_tokens = usage.get('prompt_tokens') if isinstance(usage.get('prompt_tokens'), int) else None
        completion_tokens = usage.get('completion_tokens') if isinstance(usage.get('completion_tokens'), int) else None
        total_tokens = usage.get('total_tokens') if isinstance(usage.get('total_tokens'), int) else None

        cost_usd = None
        if prompt_tokens is not None and completion_tokens is not None:
            if self.input_cost_per_million is not None and self.output_cost_per_million is not None:
                cost_usd = round(
                    (prompt_tokens * float(self.input_cost_per_million) + completion_tokens * float(self.output_cost_per_million)) / 1_000_000.0,
                    6,
                )

        return {
            'round_id': request['round_id'],
            'game_loop': request['game_loop'],
            'decision_payload': content,
            'raw_payload': content[:8000] if content is not None else None,
            'provider_reasoning': provider_reasoning,
            'latency_ms': latency_ms,
            'prompt_tokens': prompt_tokens,
            'completion_tokens': completion_tokens,
            'total_tokens': total_tokens,
            'cost_usd': cost_usd,
        }
