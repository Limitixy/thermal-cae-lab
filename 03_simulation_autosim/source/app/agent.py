"""Multi-provider AI client for the AutoSim assistant.

Supported out of the box (OpenAI-compatible unless noted):

    deepseek   DeepSeek        https://api.deepseek.com
    openai     OpenAI GPT      https://api.openai.com/v1
    anthropic  Anthropic Claude (Messages API, not OpenAI-compatible)
    kimi       Moonshot Kimi   https://api.moonshot.cn/v1
    qwen       Alibaba Qwen    https://dashscope.aliyuncs.com/compatible-mode/v1
    zhipu      Zhipu GLM       https://open.bigmodel.cn/api/paas/v4
    custom     any OpenAI-compatible endpoint

Configuration lives in ``app/agent_config.json`` and can be overridden with
environment variables (``AUTOSIM_API_KEY`` / ``AUTOSIM_BASE_URL`` /
``AUTOSIM_MODEL`` plus the classic ``DEEPSEEK_*`` ones for DeepSeek).

The assistant only *talks*: it proposes next steps, it never executes
commands by itself.  The window decides when to wake it (on failures, on
"diagnose", or when the user sends a message).
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent
if getattr(sys, 'frozen', False):
    # A packaged EXE may live under Program Files (not writable): keep the
    # key/config in the user's roaming profile instead.
    ROOT = Path(sys.executable).resolve().parent
    CONFIG_PATH = Path(os.environ.get('APPDATA', str(Path.home()))) / 'AutoSim' / 'agent_config.json'
else:
    CONFIG_PATH = APP_DIR / 'agent_config.json'

# --------------------------------------------------------------------------
# provider presets
# --------------------------------------------------------------------------
# style      : 'openai' (chat/completions) or 'anthropic' (messages API)
# reasoning  : '' (no thinking knob), 'effort' (reasoning_effort) or
#              'budget' (Anthropic thinking budget_tokens)
PROVIDERS = {
    'deepseek': {
        'label': 'DeepSeek 深度求索', 'style': 'openai',
        'base_url': 'https://api.deepseek.com', 'model': 'deepseek-chat',
        'env': 'DEEPSEEK_API_KEY', 'reasoning': '',
    },
    'openai': {
        'label': 'OpenAI GPT', 'style': 'openai',
        'base_url': 'https://api.openai.com/v1', 'model': 'gpt-4o-mini',
        'env': 'OPENAI_API_KEY', 'reasoning': 'effort',
    },
    'anthropic': {
        'label': 'Anthropic Claude', 'style': 'anthropic',
        'base_url': 'https://api.anthropic.com', 'model': 'claude-3-5-sonnet-latest',
        'env': 'ANTHROPIC_API_KEY', 'reasoning': 'budget',
    },
    'kimi': {
        'label': 'Kimi 月之暗面', 'style': 'openai',
        'base_url': 'https://api.moonshot.cn/v1', 'model': 'moonshot-v1-8k',
        'env': 'MOONSHOT_API_KEY', 'reasoning': '',
    },
    'qwen': {
        'label': '通义千问 Qwen', 'style': 'openai',
        'base_url': 'https://dashscope.aliyuncs.com/compatible-mode/v1',
        'model': 'qwen-plus', 'env': 'DASHSCOPE_API_KEY', 'reasoning': '',
    },
    'zhipu': {
        'label': '智谱 GLM', 'style': 'openai',
        'base_url': 'https://open.bigmodel.cn/api/paas/v4', 'model': 'glm-4-flash',
        'env': 'ZHIPU_API_KEY', 'reasoning': '',
    },
    'custom': {
        'label': '自定义（OpenAI 兼容）', 'style': 'openai',
        'base_url': '', 'model': '', 'env': 'AUTOSIM_API_KEY', 'reasoning': 'effort',
    },
}
DEFAULT_PROVIDER = 'deepseek'

DEFAULT_CONFIG = {
    'provider': DEFAULT_PROVIDER,
    'api_key': '',
    'base_url': PROVIDERS[DEFAULT_PROVIDER]['base_url'],
    'model': PROVIDERS[DEFAULT_PROVIDER]['model'],
    'temperature': 0.3,
    'timeout_s': 120,
    'max_tokens': 2048,
    'reasoning_effort': '',      # '', minimal, low, medium, high
    'api_port': 8765,            # local REST API for other tools
    'api_token': '',             # optional; empty = no auth (127.0.0.1 only)
    'pause_on_low_mem': True,    # 并行运行时内存不足自动暂停最新方案
    'mem_min_free_mb': 1024,     # 可用内存低于该值（MB）时触发
}

EFFORT_LEVELS = ['', 'minimal', 'low', 'medium', 'high']
EFFORT_TOKENS = {'minimal': 1024, 'low': 2048, 'medium': 4096, 'high': 8192}

SYSTEM_PROMPT = """你是 AutoSim 的工程助理。AutoSim 是一条 nTop → 网格 → 人工审核 →
Fluent CHT 求解 → 结果的自动化流水线，参数由两份 YAML 参数表驱动
（nTop 参数表 + Fluent 参数表）。

你的职责：
- 结合用户提供的运行状态和日志，判断问题出在哪一层（参数 / 网格 / nTop / 审阅 / Fluent）；
- 给出 2~4 条具体可执行的建议（要写清楚改哪个参数、在哪个文件、运行什么命令）；
- 如果信息不足，明确列出需要用户确认的 1~2 个问题；
- 不要假装执行过任何操作，不要编造数值；回答简洁、中文、可用 markdown 列表。
"""


class AgentError(RuntimeError):
    """The AI API call failed."""


# --------------------------------------------------------------------------
# config helpers
# --------------------------------------------------------------------------
def preset(provider: str | None) -> dict:
    return PROVIDERS.get(str(provider or '').strip(), PROVIDERS[DEFAULT_PROVIDER])


def preset_labels() -> list[tuple[str, str]]:
    """[(key, label)] in menu order."""
    return [(k, v['label']) for k, v in PROVIDERS.items()]


def apply_provider(cfg: dict, provider: str) -> dict:
    """Fill base_url/model from the preset unless the user customised them."""
    cfg = dict(cfg)
    p = preset(provider)
    cfg['provider'] = provider if provider in PROVIDERS else DEFAULT_PROVIDER
    if p['base_url']:
        cfg['base_url'] = p['base_url']
    if p['model']:
        cfg['model'] = p['model']
    return cfg


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.is_file():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                cfg.update({k: v for k, v in data.items() if k in DEFAULT_CONFIG})
        except (OSError, ValueError):
            pass
    # general overrides first, then the provider-specific env var
    if os.environ.get('AUTOSIM_API_KEY'):
        cfg['api_key'] = os.environ['AUTOSIM_API_KEY']
    if os.environ.get('AUTOSIM_BASE_URL'):
        cfg['base_url'] = os.environ['AUTOSIM_BASE_URL']
    if os.environ.get('AUTOSIM_MODEL'):
        cfg['model'] = os.environ['AUTOSIM_MODEL']
    env_name = preset(cfg.get('provider')).get('env') or ''
    if env_name and os.environ.get(env_name):
        cfg['api_key'] = os.environ[env_name]
    cfg['api_key'] = str(cfg.get('api_key') or '').strip()
    cfg['base_url'] = str(cfg.get('base_url') or preset(cfg.get('provider'))['base_url'] or '').rstrip('/')
    cfg['model'] = str(cfg.get('model') or preset(cfg.get('provider'))['model'] or '').strip()
    cfg['provider'] = str(cfg.get('provider') or DEFAULT_PROVIDER)
    if cfg['provider'] not in PROVIDERS:
        cfg['provider'] = DEFAULT_PROVIDER
    try:
        cfg['api_port'] = int(cfg.get('api_port') or DEFAULT_CONFIG['api_port'])
    except (TypeError, ValueError):
        cfg['api_port'] = DEFAULT_CONFIG['api_port']
    raw_pause = cfg.get('pause_on_low_mem', DEFAULT_CONFIG['pause_on_low_mem'])
    if isinstance(raw_pause, bool):
        cfg['pause_on_low_mem'] = raw_pause
    else:
        cfg['pause_on_low_mem'] = str(raw_pause).strip().lower() in (
            '1', 'true', 'yes', 'on', '是', '开')
    try:
        cfg['mem_min_free_mb'] = max(64, int(float(cfg.get('mem_min_free_mb')
                                                   or DEFAULT_CONFIG['mem_min_free_mb'])))
    except (TypeError, ValueError):
        cfg['mem_min_free_mb'] = DEFAULT_CONFIG['mem_min_free_mb']
    return cfg


def save_config(cfg: dict) -> None:
    data = {k: cfg.get(k, DEFAULT_CONFIG[k]) for k in DEFAULT_CONFIG}
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n',
                           encoding='utf-8')


def config_rows(cfg: dict) -> list[tuple[str, str]]:
    """Flat (key, value-as-text) rows for the parameter table dialog."""
    return [
        ('provider', str(cfg.get('provider') or DEFAULT_PROVIDER)),
        ('api_key', str(cfg.get('api_key') or '')),
        ('base_url', str(cfg.get('base_url') or '')),
        ('model', str(cfg.get('model') or '')),
        ('temperature', str(cfg.get('temperature') or 0.3)),
        ('timeout_s', str(cfg.get('timeout_s') or 120)),
        ('max_tokens', str(cfg.get('max_tokens') or 2048)),
        ('reasoning_effort', str(cfg.get('reasoning_effort') or '')),
        ('api_port', str(cfg.get('api_port') or 8765)),
        ('api_token', str(cfg.get('api_token') or '')),
        ('pause_on_low_mem', 'true' if cfg.get('pause_on_low_mem', True) else 'false'),
        ('mem_min_free_mb', str(cfg.get('mem_min_free_mb') or 1024)),
    ]


def is_ready(cfg: dict | None = None) -> bool:
    cfg = cfg or load_config()
    return bool(str(cfg.get('api_key') or '').strip())


# --------------------------------------------------------------------------
# chat
# --------------------------------------------------------------------------
def _post(url: str, payload: dict, headers: dict, timeout_s: float) -> str:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
        headers={'Content-Type': 'application/json', **headers},
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return resp.read().decode('utf-8', errors='replace')
    except urllib.error.HTTPError as exc:
        body = exc.read().decode('utf-8', errors='replace')[:600]
        raise AgentError(f'AI 服务返回 HTTP {exc.code}: {body}') from exc
    except urllib.error.URLError as exc:
        raise AgentError(f'无法连接 AI 服务: {exc.reason}') from exc
    except TimeoutError as exc:
        raise AgentError('AI 请求超时') from exc


def chat(messages: list[dict], cfg: dict | None = None,
         timeout_s: float | None = None) -> str:
    """One non-streaming completion; returns the assistant text."""
    cfg = cfg or load_config()
    key = str(cfg.get('api_key') or '').strip()
    p = preset(cfg.get('provider'))
    if not key:
        raise AgentError(
            f'未配置 {p["label"]} 的 API key（点击“API 设置”，或设置环境变量 '
            f'{p.get("env") or "AUTOSIM_API_KEY"}）')
    base = str(cfg.get('base_url') or p['base_url']).rstrip('/')
    if not base:
        raise AgentError('未配置 Base URL（API 设置里填写）')
    model = str(cfg.get('model') or p['model'] or '').strip()
    timeout = float(timeout_s or cfg.get('timeout_s') or 120)
    effort = str(cfg.get('reasoning_effort') or '').strip().lower()
    if effort not in EFFORT_LEVELS:
        effort = ''
    temperature = float(cfg.get('temperature') or 0.3)
    max_tokens = int(cfg.get('max_tokens') or 2048)

    if p['style'] == 'anthropic':
        system = ''
        conv = []
        for m in messages:
            if m.get('role') == 'system':
                system += ('\n\n' if system else '') + str(m.get('content') or '')
            else:
                conv.append({'role': m.get('role'), 'content': str(m.get('content') or '')})
        payload = {
            'model': model,
            'messages': conv,
            'max_tokens': max_tokens,
            'temperature': temperature,
        }
        if system:
            payload['system'] = system
        if effort and p['reasoning'] == 'budget':
            payload['thinking'] = {
                'type': 'enabled',
                'budget_tokens': EFFORT_TOKENS.get(effort, 2048),
            }
            payload['temperature'] = 1.0  # required by the thinking mode
        raw = _post(base + '/v1/messages', payload,
                    {'x-api-key': key, 'anthropic-version': '2023-06-01'}, timeout)
        try:
            data = json.loads(raw)
            parts = [str(b.get('text') or '') for b in data.get('content') or []
                     if isinstance(b, dict)]
            text = '\n'.join(parts).strip()
            if not text:
                raise KeyError('content')
            return text
        except (ValueError, KeyError, TypeError) as exc:
            raise AgentError(f'AI 返回内容无法解析: {raw[:300]}') from exc

    # OpenAI-compatible providers
    payload = {
        'model': model,
        'messages': messages,
        'temperature': temperature,
        'max_tokens': max_tokens,
        'stream': False,
    }
    if effort and p['reasoning'] == 'effort':
        payload['reasoning_effort'] = effort
    raw = _post(base + '/chat/completions', payload,
                {'Authorization': f'Bearer {key}'}, timeout)
    try:
        data = json.loads(raw)
        return str(data['choices'][0]['message']['content']).strip()
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise AgentError(f'AI 返回内容无法解析: {raw[:300]}') from exc


def status_prompt(case_id: str | None, stage: str, log_tail: str) -> str:
    """Prompt used when the window wakes the assistant by itself."""
    case = case_id or '（尚未开始）'
    return (
        f'当前案例：{case}\n当前阶段：{stage or "未知"}\n'
        f'最近的运行日志（末尾）：\n```\n{log_tail[-4000:]}\n```\n\n'
        '请判断这是否是真正的阻塞：如果是，指出阻塞发生在哪一层（参数/网格/nTop/审阅/Fluent），'
        '给出 2~4 条具体修复动作；如果只是正常中间输出，请说明。'
    )
