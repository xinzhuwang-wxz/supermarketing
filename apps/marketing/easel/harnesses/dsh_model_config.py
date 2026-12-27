"""Marketing model settings over DSH's existing configuration and credential APIs.

Only ``supermarketing-`` routes belong to this editor. Secrets travel write-only;
DSH owns their storage. A failed multi-step save reports acknowledged stages and
never retries an uncertain write or deletes credentials it might share.
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
from hashlib import sha256
from ipaddress import ip_address
import json
import re
from time import monotonic
from typing import Mapping, Sequence
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from .base import HarnessError
from .dsh import _Peer

PREFIX = 'supermarketing-'
OLLAMA_LOCAL_REF = 'SUPERMARKETING_OLLAMA_LOCAL_ONLY'
OLLAMA_LOCAL_PLACEHOLDER = 'ollama-local-only'
OLLAMA_LOCAL_URL = 'http://127.0.0.1:11434/v1'


def _local_endpoint(route, base, api):
    return (route == PREFIX + 'ollama' and base == OLLAMA_LOCAL_URL
            and api == 'openai-completions')


def _local_environment(credential):
    return (credential.get('configured') is True and credential.get('source') == 'env'
            and not credential.get('masked'))


def _require_local_environment(state):
    if not _local_environment(state['credentials'].get(OLLAMA_LOCAL_REF, {})):
        raise _invalid('本机免密通道未就绪，请核对保留引用并重启工作台后重新保存 Ollama')


PROTOCOLS = {
    'openai': 'openai-completions',
    'responses': 'openai-responses',
    'anthropic': 'anthropic-messages',
}


class DSHModelConfigError(HarnessError):
    """Safe failure metadata; upstream messages and submitted secrets are excluded."""

    def __init__(self, message: str, *, stage: str, committed_stages: tuple[str, ...] = (),
                 code: str = '', outcome_unknown: bool = False):
        super().__init__(message)
        self.stage = stage
        self.committed_stages = committed_stages
        self.code = code
        self.outcome_unknown = outcome_unknown


def _invalid(message: str) -> DSHModelConfigError:
    return DSHModelConfigError(message, stage='validate')


async def _rpc(peer, endpoint: str, args: dict):
    # Reuse _Peer's authentication/lifetime. Its task RPC intentionally hides
    # settings codes; this configuration surface must retain conflict semantics.
    rpc_id = str(uuid4())
    try:
        response = await peer.http.post(peer.url + '/api/' + endpoint, json={
            'type': 'client-request', 'rpcId': rpc_id, 'method': endpoint,
            'payload': {'args': args}})
        if response.status_code != 200:
            raise DSHModelConfigError('DSH 配置请求失败；请重新读取状态，不会自动重试',
                                      stage=endpoint, outcome_unknown=True)
        body = response.json()
        if body.get('type') != 'server-response' or body.get('rpcId') != rpc_id:
            raise ValueError('invalid envelope')
        result = body['result']
        if result.get('ok') is not True:
            code = result.get('error', {}).get('code')
            if code not in {'settings/conflict', 'settings/rejected', 'credential/rejected',
                            'gateway/bad-request', 'gateway/forbidden',
                            'llm/model-discovery-rejected'}:
                code = 'unknown'
            message = ('配置已被其他操作修改，请重新读取后保存' if code == 'settings/conflict'
                       else 'DSH 拒绝配置请求，请检查输入及服务配置')
            raise DSHModelConfigError(message, stage=endpoint, code=code)
        return result.get('value')
    except DSHModelConfigError:
        raise
    except httpx.TimeoutException:
        raise DSHModelConfigError('DSH 配置请求超时，未自动重试', stage=endpoint,
                                  code='timeout', outcome_unknown=True) from None
    except Exception:
        raise DSHModelConfigError('DSH 配置响应或连接异常；结果可能未知，未自动重试',
                                  stage=endpoint, outcome_unknown=True) from None


def _schema_node(schema: dict, path: Sequence[str]) -> dict:
    refs = schema.get('refs', {})
    def resolve(value):
        return value if isinstance(value, dict) else refs.get(str(value), {})
    node = resolve(schema.get('uid', schema))
    for key in path:
        node = resolve(node.get('inner') if key == '*' else node.get('dict', {}).get(key))
    return node


def _choices(schema: dict, path: Sequence[str]) -> set[str]:
    refs = schema.get('refs', {})
    def values(node):
        if not isinstance(node, dict):
            node = refs.get(str(node), {})
        if node.get('type') == 'const':
            return {node['value']} if isinstance(node.get('value'), str) else set()
        return set().union(*(values(item) for item in node.get('list', [])))
    return values(_schema_node(schema, path))


async def _state(peer) -> dict:
    description = await _rpc(peer, 'settings/describe', {})
    directory = await _rpc(peer, 'llm/listConfigurableProviders', {})
    try:
        namespaces = {item['ns']: item for item in description['namespaces']}
        candidates = {item['settingsNs'] for item in directory
                      if item.get('settingsPath', [])[:1] == ['providers']}
        candidates = {ns for ns in candidates if ns in namespaces
                      and 'openai-completions' in _choices(namespaces[ns]['schema'],
                                                          ['providers', '*', 'api'])}
        owned = {ns for ns in candidates if any(name.startswith(PREFIX)
                 for name in namespaces[ns]['value'].get('providers', {}))}
        if len(owned) > 1 or (not owned and len(candidates) != 1):
            raise ValueError('ambiguous provider namespace')
        ns = next(iter(owned or candidates))
        provider_ns = namespaces[ns]
        default_ns = namespaces['agent-default-model']
        providers = provider_ns['value'].get('providers', {})
        refs = list({OLLAMA_LOCAL_REF} | {profile['apiKeyEnv'] for name, profile in providers.items()
                     if name.startswith(PREFIX) and profile.get('apiKeyEnv')})
        credentials = {}
        for start in range(0, len(refs), 64):
            credentials.update(await _rpc(peer, 'credentials/describe', {'refs': refs[start:start + 64]}))
        return {'writable': description['writable'], 'provider_ns': provider_ns,
                'default_ns': default_ns, 'providers': providers, 'credentials': credentials}
    except DSHModelConfigError:
        raise
    except (KeyError, TypeError, ValueError, StopIteration):
        raise DSHModelConfigError('DSH 未提供唯一可配置的兼容模型通道或默认模型配置',
                                  stage='read') from None


def _revision(state: dict) -> str:
    """Bind the editor to both namespaces, including replacement after a restart."""
    parts = [(ns['ns'], ns['revision'], ns['value']) for ns in (state['provider_ns'], state['default_ns'])]
    # Native credentials are write-only. A rotation creates a new reference in
    # the provider namespace. Include only descriptive status for external changes.
    status = {ref: [entry.get(k) for k in ('configured', 'source', 'masked')]
              for ref, entry in state['credentials'].items()}
    return sha256(json.dumps([parts, status], sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _view(state: dict) -> dict:
    default = state['default_ns']['value']
    primary = (default.get('provider', '') + '/' + default.get('model', '')
               if default.get('provider') and default.get('model') else '')
    rows = []
    for route, profile in state['providers'].items():
        if not route.startswith(PREFIX):
            continue
        models = profile.get('models') or []
        model = next((item for item in models if route == default.get('provider')
                      and item.get('id') == default.get('model')), models[0] if models else {})
        credential = state['credentials'].get(profile.get('apiKeyEnv'), {})
        local = _local_endpoint(route, profile.get('baseURL'), profile.get('api'))
        reserved = profile.get('apiKeyEnv') == OLLAMA_LOCAL_REF
        keyless = local and reserved and _local_environment(credential)
        if reserved and not keyless:
            result = '本机免密通道异常，请核对地址与启动环境'
        elif local and not credential.get('configured'):
            result = '请重新保存以启用本机免密'
        else:
            result = '已配置' if credential.get('configured') else '缺 key'
        compat = {**profile.get('compat', {}), **model.get('compat', {})}
        reasoning = model.get('reasoningEfforts')
        rows.append({'slot': 'custom', 'name': route[len(PREFIX):], 'order': len(rows) + 1,
            'sub': 'DSH', 'type': 'openai', 'protocol': next((key for key, api in PROTOCOLS.items()
                if api == profile.get('api')), profile.get('api', '')),
            'model': model.get('id', ''), 'baseUrl': profile.get('baseURL', ''),
            'keyMasked': credential.get('masked', ''),
            'role': '主' if primary == route + '/' + model.get('id', '') else '备',
            'result': result, 'localKeyless': keyless, 'contextWindow': model.get('contextWindow'),
            'thinking': reasoning is not False and (bool(reasoning) or profile.get('reasoning') not in (None, 'off')),
            'thinkingFormat': compat.get('thinkingFormat', ''),
            'imageInput': 'image' in model['input'] if isinstance(model.get('input'), list) else None,
            'deletable': True})
    return {'rows': rows, 'primary': primary, 'revision': _revision(state)}


async def read_chat_config(env: Mapping[str, str]) -> dict:
    """Read owned chat rows and the actual default without revealing credentials."""
    try:
        async with _Peer(dict(env)) as peer:
            return _view(await _state(peer))
    except DSHModelConfigError:
        raise
    except Exception:
        raise DSHModelConfigError('无法读取 DSH 模型配置，请检查本机连接', stage='read') from None


def receipt_route(route: Mapping) -> dict:
    """Allow only public routing facts. Never persist an endpoint or provider secret."""
    result = {}
    protocol = route.get('protocol')
    if isinstance(protocol, str) and protocol in PROTOCOLS:
        result['protocol'] = protocol
    revision = route.get('revision')
    if isinstance(revision, str) and re.fullmatch(r'[0-9a-f]{12,64}', revision):
        result['revision'] = revision[:12]
    if type(route.get('imageInput')) is bool:
        result['imageInput'] = route['imageInput']
    address = route.get('endpoint')
    tag = route.get('endpointId')
    if isinstance(address, str) and address:
        result['endpointId'] = sha256(address.encode()).hexdigest()[:12]
    elif isinstance(tag, str) and re.fullmatch('[a-f0-9]{12}', tag):
        result['endpointId'] = tag
    return result


async def admission_route(env: Mapping[str, str], selected: str) -> dict:
    """Capture the editor's route before admission. Never retain keys or infer historical routes later."""
    try:
        config = await read_chat_config(env)
        route = selected or config['primary']
        for row in config['rows']:
            if PREFIX + row['name'] + '/' + row['model'] == route:
                facts = receipt_route(dict(endpoint=_base(row['baseUrl']), protocol=row['protocol'],
                                           revision=config['revision'], imageInput=row['imageInput']))
                return {'model': route, **facts}
    except DSHModelConfigError:
        # Native profiles may not expose an editable provider namespace.
        pass
    return {}


def _route(name: str) -> str:
    if name.startswith(PREFIX):
        name = name[len(PREFIX):]
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', name):
        raise _invalid('供应商名称需为小写字母、数字、连字符或下划线，且不超过 64 字符')
    return PREFIX + name


def _base(value: str) -> str:
    value = value.strip().rstrip('/')
    try:
        parsed = urlsplit(value)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment or any(c.isspace() for c in value)):
            raise ValueError('invalid URL')
        parsed.port
    except ValueError:
        raise _invalid('Base URL 需为不含凭据、查询或片段的 http(s) 地址') from None
    return value


def _key(value: str, masked: str = '') -> str:
    if value and (value == masked or any(c.isspace() for c in value)
                  or any(c in value for c in '*…•') or any(ord(c) < 32 for c in value)):
        raise _invalid('请填写原始 API Key，不能使用掩码或包含空白字符')
    if len(value) > 4096:
        raise _invalid('API Key 过长')
    return value


def _plan(state: dict, rows: Sequence[Mapping[str, object]]) -> tuple[list, list, dict | None]:
    if not state['writable']:
        raise _invalid('当前 DSH 配置为只读')
    if len(rows) > 64:
        raise _invalid('一次最多保存 64 个聊天供应商')
    namespace = state['provider_ns']
    schema = namespace['schema']
    profiles = state['providers']
    seen, ops, secrets, selected = set(), [], [], None
    for row in rows:
        slot = str(row.get('slot') or 'custom')
        name = str(row.get('name') or (slot if slot != 'custom' else '')).strip().lower()
        route = _route(name if slot == 'custom' else slot)
        if route in seen:
            raise _invalid('供应商名称重复')
        seen.add(route)
        previous = profiles.get(route, {})
        profile = deepcopy(previous)
        model = row.get('model', '')
        if not isinstance(model, str) or not model.strip() or len(model) > 240 or any(ord(c) < 32 for c in model):
            raise _invalid('请填写有效模型 ID')
        model = model.strip()
        base = _base(str(row.get('baseUrl') or previous.get('baseURL') or ''))
        protocol = str(row.get('protocol') or ('anthropic' if slot == 'anthropic' else '') or
                       next((key for key, api in PROTOCOLS.items() if api == previous.get('api')), 'openai'))
        if protocol not in PROTOCOLS or PROTOCOLS[protocol] not in _choices(schema, ['providers', '*', 'api']):
            raise _invalid('当前 DSH 不支持所选聊天协议')
        ref = previous.get('apiKeyEnv')
        credential = state['credentials'].get(ref, {})
        value = row.get('key') or ''
        if not isinstance(value, str):
            raise _invalid('API Key 必须为字符串')
        value = _key(value, credential.get('masked', ''))
        if previous and base != str(previous.get('baseURL', '')).rstrip('/') and not value:
            raise _invalid('更换 Base URL 时必须重新填写 API Key')
        local = _local_endpoint(route, base, PROTOCOLS[protocol])
        if ref == OLLAMA_LOCAL_REF and not local and not value:
            raise _invalid('本机免密仅用于 Ollama 回环地址和 Chat Completions，请为新通道提供独立密钥')
        if value:
            ref = 'SUPERMARKETING_CHAT_' + route[len(PREFIX):].upper().replace('-', '_') + '_' + uuid4().hex.upper() + '_KEY'
            secrets.append((ref, value))
        elif local and (not ref or ref == OLLAMA_LOCAL_REF or credential.get('configured') is False):
            _require_local_environment(state)
            ref = OLLAMA_LOCAL_REF
        elif not ref:
            # An explicit unconfigured reference prevents unrelated ambient provider auth.
            ref = 'SUPERMARKETING_CHAT_' + uuid4().hex.upper() + '_KEY'
        old_models = profile.get('models') or []
        current = next((deepcopy(item) for item in old_models if item.get('id') == model), {})
        current.update({'id': model})
        if previous and (base != str(previous.get('baseURL', '')).rstrip('/')
                         or PROTOCOLS[protocol] != previous.get('api')):
            # A model ID alone does not establish capabilities on another endpoint.
            current.pop('input', None)
        image_input = row.get('imageInput')
        if image_input is not None:
            if not isinstance(image_input, bool):
                raise _invalid('图片输入设置必须为布尔值')
            current['input'] = ['text', 'image'] if image_input else ['text']

        thinking = row.get('thinking')
        fmt = row.get('thinkingFormat')
        if thinking is not None and not isinstance(thinking, bool):
            raise _invalid('thinking 必须为布尔值')
        if fmt is not None and not isinstance(fmt, str):
            raise _invalid('thinkingFormat 必须为字符串')
        fmt = (fmt or '').strip()
        if fmt and (protocol != 'openai' or thinking is None):
            raise _invalid('思考格式仅用于显式声明思考的 OpenAI 兼容协议')
        if fmt and fmt not in _choices(schema, ['providers', '*', 'models', '*', 'compat', 'thinkingFormat']):
            raise _invalid('当前 DSH 不支持该思考格式')
        compat = dict(current.get('compat', {}))
        if thinking is False or protocol != 'openai':
            for field in ('thinkingFormat', 'supportsReasoningEffort'):
                compat.pop(field, None)
            for field in ('thinkingFormat', 'supportsReasoningEffort'):
                if isinstance(profile.get('compat'), dict):
                    profile['compat'].pop(field, None)
        if thinking is False:
            current['reasoningEfforts'] = False
            profile['reasoning'] = 'off'
        elif thinking is True:
            levels = _choices(schema, ['providers', '*', 'reasoning'])
            if not {'off', 'high'} <= levels:
                raise _invalid('当前 DSH 未声明所需思考级别')
            current['reasoningEfforts'] = {'off': None, 'high': 'high'}
            profile['reasoning'] = 'high'
            if protocol == 'openai':
                compat['supportsReasoningEffort'] = True
                if fmt:
                    compat['thinkingFormat'] = fmt
        if compat:
            current['compat'] = compat
        else:
            current.pop('compat', None)
        if _schema_node(schema, ['providers', '*', 'leadingRuntimeContext']).get('type') == 'boolean':
            hostname = urlsplit(base).hostname or ''
            try:
                loopback = ip_address(hostname).is_loopback
            except ValueError:
                loopback = hostname == 'localhost'
            if protocol == 'openai' and loopback:
                profile['leadingRuntimeContext'] = True
            else:
                profile.pop('leadingRuntimeContext', None)
        profile.update({'displayName': name, 'apiKeyEnv': ref, 'api': PROTOCOLS[protocol],
                        'baseURL': base, 'models': [current]})
        profile.pop('modelOverrides', None)
        if profile != previous:
            ops.append({'op': 'set', 'path': ['providers', route], 'value': profile})
        if row.get('primary') is True:
            if selected is not None:
                raise _invalid('只能选择一个主模型')
            selected = {'provider': route, 'model': model}
            # Non-reasoning models reject every explicit effort, including "off".
            if current.get('reasoningEfforts') is not False and profile.get('reasoning'):
                selected['reasoningEffort'] = profile['reasoning']
    removed = {route for route in profiles if route.startswith(PREFIX) and route not in seen}
    inherited = namespace.get('base', {}).get('providers', {})
    if removed & inherited.keys():
        raise _invalid('无法从此页面删除部署预置的供应商')
    default = state['default_ns']['value']
    if default.get('provider') in removed and selected is None:
        raise _invalid('删除当前主供应商前请选择新的主模型')
    ops.extend({'op': 'unset', 'path': ['providers', route]} for route in sorted(removed))
    return ops, secrets, selected


async def save_chat_config(env: Mapping[str, str], rows: Sequence[Mapping[str, object]],
                           expected_revision: str | None = None) -> dict:
    """Save an owned-row edit. Web callers pass the read revision or an empty legacy marker."""
    committed: list[str] = []
    stage = 'connect'
    try:
        async with _Peer(dict(env)) as peer:
            stage = 'read'
            state = await _state(peer)
            if expected_revision and expected_revision != _revision(state):
                raise DSHModelConfigError('模型设置已在其他窗口变更，请查回最新配置后核对',
                                          stage='validate', code='settings/conflict')
            ops, secrets, selected = _plan(state, rows)
            if expected_revision == '':
                # Older HTTP clients can initialize a new configuration. A
                # blind complete-list write must not erase or modify another row.
                overwrites = any(op['path'][1] in state['providers'] for op in ops)
                default = state['default_ns']['value']
                if overwrites or (selected and default.get('provider')):
                    raise DSHModelConfigError('请先读取模型配置，保存时携带当前版本号',
                                              stage='validate', code='settings/conflict')
            old_default = state['default_ns']['value'].get('provider')
            old_provider_removal = {'op': 'unset', 'path': ['providers', old_default]}
            defer_removal = old_provider_removal in ops
            if defer_removal:
                ops.remove(old_provider_removal)
            for index, (ref, value) in enumerate(secrets):
                stage = 'credential'
                await _rpc(peer, 'credentials/set', {'ref': ref, 'value': value})
                committed.append(f'credential:{index + 1}')
            if ops:
                stage = 'providers'
                view = await _rpc(peer, 'settings/mutate', {'ns': state['provider_ns']['ns'],
                    'ops': ops, 'expectedRevision': state['provider_ns']['revision']})
                state['provider_ns'] = view
                committed.append('providers')
            if selected is not None:
                default_ops = [{'op': 'set', 'path': [key], 'value': value} for key, value in selected.items()]
                if 'reasoningEffort' not in selected:
                    default_ops.append({'op': 'unset', 'path': ['reasoningEffort']})
                stage = 'default'
                await _rpc(peer, 'settings/mutate', {'ns': state['default_ns']['ns'],
                    'ops': default_ops, 'expectedRevision': state['default_ns']['revision']})
                committed.append('default')
            if defer_removal:
                # A conflict switching the default must leave the previous route usable.
                stage = 'providers'
                await _rpc(peer, 'settings/mutate', {'ns': state['provider_ns']['ns'],
                    'ops': [old_provider_removal], 'expectedRevision': state['provider_ns']['revision']})
                if 'providers' not in committed:
                    committed.append('providers')
            stage = 'readback'
            result = _view(await _state(peer))
            result['note'] = 'DSH 聊天模型配置已保存；后续请求生效，无需重启。备用项可手动切换，未启用自动回退。'
            return result
    except DSHModelConfigError as error:
        error.stage = error.stage if error.stage == 'validate' else stage
        error.committed_stages = tuple(committed)
        raise
    except Exception:
        raise DSHModelConfigError('DSH 配置未完整保存，请重新读取状态核对；未自动重试',
                                  stage=stage, committed_stages=tuple(committed),
                                  outcome_unknown=stage in ('credential', 'providers', 'default')) from None


def _discovery_request(state, *, name, base_url, key, protocol):
    route = _route(name.strip().lower())
    base = _base(base_url)
    if protocol not in PROTOCOLS:
        raise _invalid('请选择支持的聊天协议（' + '、'.join(PROTOCOLS) + '）')
    profile = state['providers'].get(route)
    masked = state['credentials'].get((profile or {}).get('apiKeyEnv'), {}).get('masked', '')
    key = _key(key, masked)
    if not key and _local_endpoint(route, base, PROTOCOLS[protocol]):
        ref = (profile or {}).get('apiKeyEnv')
        if not ref or ref == OLLAMA_LOCAL_REF or state['credentials'].get(ref, {}).get('configured') is False:
            _require_local_environment(state)
            return {'baseURL': base, 'api': PROTOCOLS[protocol], 'apiKey': OLLAMA_LOCAL_PLACEHOLDER}
    if not key and (profile or {}).get('apiKeyEnv') == OLLAMA_LOCAL_REF:
        raise _invalid('请核对本机 Ollama 地址与协议，其他通道需独立密钥')
    if not key and (profile is None or base != str(profile.get('baseURL', '')).rstrip('/')
                    or PROTOCOLS[protocol] != profile.get('api')):
        raise _invalid('新供应商或更换地址/协议时，拉取模型必须填写 API Key')
    request = {'baseURL': base, 'api': PROTOCOLS[protocol]}
    if key:
        request['apiKey'] = key
    elif profile is not None:
        request['provider'] = route
    return request


async def discover_chat_models(env: Mapping[str, str], *, name: str, base_url: str,
                               key: str = '', protocol: str = 'openai') -> list[str]:
    """Discover model IDs through DSH; existing credentials never leave its host."""
    try:
        async with _Peer(dict(env)) as peer:
            state = await _state(peer)
            request = _discovery_request(state, name=name, base_url=base_url, key=key, protocol=protocol)
            models = await _rpc(peer, 'llm/discoverModels', {
                'settingsNs': state['provider_ns']['ns'], 'request': request})
            return list(dict.fromkeys(item['id'] for item in models))
    except DSHModelConfigError:
        raise
    except Exception:
        raise DSHModelConfigError('无法从 DSH 获取模型目录', stage='discover') from None


async def selftest_chat_config(env: Mapping[str, str]) -> list[dict]:
    """Probe configured model listings only; no generation or stored-key reads."""
    try:
        async with _Peer(dict(env)) as peer:
            state = await _state(peer)
            limit = asyncio.Semaphore(4)

            async def probe(route, profile):
                async with limit:
                    started = monotonic()
                    base_url = profile.get('baseURL', '')
                    row = {'baseUrl': base_url, 'ok': False, 'ms': 0}
                    try:
                        if profile.get('apiKeyEnv') == OLLAMA_LOCAL_REF:
                            if not _local_endpoint(route, base_url, profile.get('api')):
                                raise _invalid('本机免密通道地址或协议不符')
                            _require_local_environment(state)
                        await _rpc(peer, 'llm/discoverModels', {'settingsNs': state['provider_ns']['ns'],
                            'request': {'provider': route, 'baseURL': base_url, 'api': profile.get('api')}})
                        row['ok'] = True
                        row['detail'] = 'DSH 模型目录查询成功（未执行生成）'
                    except DSHModelConfigError as error:
                        row['detail'] = ('DSH 模型目录查询超时，请检查网络后重试' if error.code == 'timeout'
                                         else 'DSH 模型目录查询失败，请检查地址、凭据与协议')
                    row['ms'] = round((monotonic() - started) * 1000)
                    return row

            return await asyncio.gather(*(probe(route, profile) for route, profile in state['providers'].items()
                                          if route.startswith(PREFIX)))
    except DSHModelConfigError:
        raise
    except Exception:
        raise DSHModelConfigError('无法连接 DSH 执行配置自测', stage='selftest') from None
