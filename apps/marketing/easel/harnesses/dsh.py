# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
"""DSH Web Remote transport and the marketing Adapter projection.

DSH owns execution and durable Sessions. Each run owns an authenticated API peer,
not a DSH process. Disconnects never resubmit a prompt. Configuration is supplied
by the local administrator through SUPERMARKETING_DSH_URL/TOKEN.
"""
from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import logging
import re
import socket
import ssl
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from uuid import uuid4

import httpx
import websocket

from .base import Descriptor, HarnessError, RunRequest
from .workspace import harness_instructions


# Skip code before recognizing only explicit Markdown link destinations.
_DELIVERY_MARKDOWN = re.compile(
    r"^ {0,3}(?P<fence>`{3,}|~{3,})[^\n]*\n.*?(?:^ {0,3}(?P=fence)[ \t]*$|\Z)"
    r"|`[^`\n]*`"
    r"|(?<![!\\])\[[^\]\n]+\]\((?:<(?P<angle>[^>\n]+)>|(?P<target>[^\s()]+))\)",
    re.MULTILINE | re.DOTALL,
)


class _StreamEnded(HarnessError):
    pass


class _MuxDisconnected(HarnessError):
    """The event socket closed before its streams settled."""


class _RpcTransportError(HarnessError):
    """The unary exchange did not yield a trustworthy result."""


class _SessionExecutionError(HarnessError):
    """The native session emitted an error outside the durable follow stream."""


def connection_settings(env: dict[str, str]) -> tuple[str, str]:
    """Validate a local DSH endpoint without putting its credential in errors."""
    url = env.get('SUPERMARKETING_DSH_URL', '').rstrip('/')
    token = env.get('SUPERMARKETING_DSH_TOKEN', '')
    try:
        parsed = urlsplit(url)
        local = parsed.hostname == 'localhost' or ipaddress.ip_address(parsed.hostname or '').is_loopback
        valid = (parsed.scheme in ('http', 'https') and local and parsed.port is not None
                 and not parsed.username and not parsed.password and not parsed.query
                 and not parsed.fragment and parsed.path in ('', '/'))
    except ValueError:
        valid = False
    if not valid or not token or any(ord(char) < 32 for char in token):
        raise HarnessError('请配置本机 DSH Web 地址和访问令牌（SUPERMARKETING_DSH_URL/TOKEN）')
    return url, token


class _Peer:
    """One independent DSH API cookie, mux socket, and bounded stream queues."""

    def __init__(self, env, *, interactions='answer', connect_timeout=15, auth_timeout=30):
        self.url, self.token = connection_settings(env)
        self.interactions = interactions
        self.connect_timeout = connect_timeout
        self.auth_timeout = auth_timeout
        self.http = httpx.AsyncClient(
            trust_env=False, follow_redirects=False, timeout=30,
            limits=httpx.Limits(max_keepalive_connections=0),
        )
        self.socket = None
        self.reader = None
        self.closing = False
        self.queues: dict[str, asyncio.Queue] = {}
        self.send_lock = asyncio.Lock()
        self.failure = None

    async def __aenter__(self):
        try:
            response = await self.http.get(self.url + '/connect', params={
                'token': self.token, 'interactions': self.interactions}, timeout=self.auth_timeout)
            if response.status_code != 302:
                raise HarnessError('DSH 认证失败，请检查本机服务和访问令牌')
            cookie = self.http.build_request('GET', self.url + '/api').headers.get('cookie')
            if not cookie:
                raise HarnessError('DSH 未返回 API 会话凭据')
            ws_url = self.url.replace('http:', 'ws:', 1).replace('https:', 'wss:', 1)
            connecting = asyncio.create_task(asyncio.to_thread(self._connect, ws_url, cookie))
            try:
                self.socket = await asyncio.shield(connecting)
            except asyncio.CancelledError:
                # Cancelling to_thread does not stop the connection attempt. Reap its
                # bounded handshake so a late socket cannot outlive its owning run.
                try:
                    self.socket = await connecting
                except Exception:
                    pass  # No socket was returned; _connect closes its own raw socket.
                raise
            self.reader = asyncio.create_task(self._read())
            return self
        except BaseException as error:
            await self.__aexit__()
            if isinstance(error, (asyncio.CancelledError, HarnessError)):
                raise
            raise HarnessError('无法建立 DSH 连接，请检查服务状态') from None

    def _connect(self, ws_url, cookie):
        # websocket-client ignores http_no_proxy when no proxy_host is set.
        # A caller-owned socket keeps this local control channel off ambient proxies.
        parsed = urlsplit(self.url)
        raw = socket.create_connection((parsed.hostname, parsed.port), timeout=self.connect_timeout)
        try:
            if parsed.scheme == 'https':
                raw = ssl.create_default_context().wrap_socket(raw, server_hostname=parsed.hostname)
            connection = websocket.create_connection(ws_url + '/api/remote.mux', socket=raw,
                cookie=cookie, origin=self.url, timeout=self.connect_timeout, enable_multithread=True)
            connection.settimeout(1)
            return connection
        except BaseException:
            raw.close()
            raise

    async def __aexit__(self, *_):
        self.closing = True
        if self.socket is not None:
            await asyncio.to_thread(self.socket.close)
        if self.reader is not None:
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)
        await self.http.aclose()

    async def call(self, method, args):
        """One unary request; transport failure has unknown outcome and is never retried."""
        rpc_id = str(uuid4())
        try:
            response = await self.http.post(self.url + '/api/' + method, json={
                'type': 'client-request', 'rpcId': rpc_id, 'method': method,
                'payload': {'args': args}})
            if response.status_code == 404 and method == 'session/selectSessionModel':
                raise HarnessError('DSH 未提供会话专用选模，未提交任务。请重新构建、重启配套 DSH 服务')
            if response.status_code != 200:
                raise HarnessError('DSH 请求失败或认证已过期；未自动重试')
            body = response.json()
            if body.get('type') != 'server-response' or body.get('rpcId') != rpc_id:
                raise HarnessError('DSH 返回了不匹配的协议响应')
            result = body['result']
            if result.get('ok') is not True:
                code = result.get('error', {}).get('code')
                if code not in ('session/not-found', 'session/agent-busy', 'session/cwd-conflict',
                                'gateway/bad-request', 'gateway/forbidden', 'session/model-not-found',
                                'session/model-unavailable', 'job/not-found'):
                    code = 'unknown'
                raise HarnessError(f'DSH 请求被拒绝（{code}）；不会重建会话或重发任务')
            return result.get('value')
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as error:
            logging.getLogger(__name__).warning("DSH RPC %s failed (%s)", method, type(error).__name__)
            raise _RpcTransportError('DSH 协议连接失败；请求结果可能未知，未自动重试') from None

    async def send(self, frame):
        async with self.send_lock:
            try:
                await asyncio.to_thread(self.socket.send, json.dumps(frame, ensure_ascii=False))
            except (OSError, websocket.WebSocketException):
                raise HarnessError('DSH 事件连接已断开') from None

    async def open(self, endpoint, args):
        stream_id = str(uuid4())
        queue = asyncio.Queue(maxsize=256)
        self.queues[stream_id] = queue
        if self.failure:
            raise self.failure
        await self.send({'type': 'open', 'streamId': stream_id, 'endpoint': endpoint,
                         'payload': {'args': args}})
        return stream_id, queue

    async def close_stream(self, stream_id):
        self.queues.pop(stream_id, None)
        if not self.failure:
            await self.send({'type': 'cancel', 'streamId': stream_id})

    async def _read(self):
        try:
            while True:
                try:
                    raw = await asyncio.to_thread(self.socket.recv)
                except websocket.WebSocketTimeoutException:
                    continue
                except (websocket.WebSocketConnectionClosedException, OSError) as error:
                    if self.closing:
                        return
                    logging.getLogger(__name__).warning("DSH event socket closed (%s)", type(error).__name__)
                    raise _MuxDisconnected('DSH 事件连接已断开；任务未自动重发') from error
                if not raw:
                    if self.closing:
                        return
                    logging.getLogger(__name__).warning("DSH event socket returned no data")
                    raise _MuxDisconnected('DSH 事件连接已断开；任务未自动重发')
                if len(raw) > 64 * 1024 * 1024:
                    raise HarnessError('DSH 事件超过 64 MiB 协议上限')
                frame = json.loads(raw)
                queue = self.queues.get(frame['streamId'])
                if queue is None:
                    continue
                if frame['type'] == 'item':
                    queue.put_nowait(frame.get('value'))
                elif frame['type'] == 'end':
                    queue.put_nowait(_StreamEnded('DSH 订阅已结束'))
                elif frame['type'] == 'error':
                    queue.put_nowait(HarnessError('DSH 订阅已结束或失败；请重新连接检查任务状态'))
                else:
                    raise HarnessError('DSH 返回未知事件帧')
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if isinstance(error, asyncio.QueueFull):
                self.failure = HarnessError('DSH 事件队列已满，订阅中断。请重新打开原对话核对本轮结果，勿重复提交。')
            else:
                self.failure = error if isinstance(error, HarnessError) else HarnessError('DSH 事件协议无效')
            for queue in self.queues.values():
                # Never dispatch stale approvals from an incomplete event sequence.
                while isinstance(error, asyncio.QueueFull) and not queue.empty():
                    queue.get_nowait()
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(self.failure)


async def gateway_ready(env: dict[str, str]) -> bool:
    """Check the authenticated DSH mux without opening a Session or claiming interactions."""
    try:
        async with _Peer(env, interactions='none', connect_timeout=1, auth_timeout=1):
            return True
    except HarnessError:
        return False


async def _model_catalog(peer):
    catalog = await asyncio.wait_for(peer.call('session/modelCatalog', {}), 3)
    if (not isinstance(catalog, dict) or not isinstance(catalog.get('groups'), list)
            or not isinstance(catalog.get('default') or {}, dict)
            or not isinstance(catalog.get('failures', []), list)
            or any(not isinstance(f, dict) for f in catalog.get('failures', []))
            or any(not isinstance(g, dict) or not isinstance(g.get('models'), list)
                   or any(not isinstance(m, dict) for m in g['models']) for g in catalog['groups'])):
        raise HarnessError('DSH 模型目录返回了无效结构')
    return catalog


def _catalog_lists(catalog: dict, provider: str, model: str) -> bool:
    """Whether the gateway catalog currently offers this provider/model route."""
    return any(group.get('id') == provider
               and any(item.get('id') == model for item in group.get('models', []))
               for group in catalog.get('groups', []))


async def gateway_model_ready(env: dict[str, str], selected_model: str = "") -> tuple[bool, bool | None]:
    """Check the chosen route locally, without creating a session or generating text.

    A saved route that no longer exists falls back to the gateway default instead of
    reporting the product as unconfigured: the default is what a turn actually uses.
    """
    try:
        async with _Peer(env, interactions='none', connect_timeout=1, auth_timeout=1) as peer:
            try:
                catalog = await _model_catalog(peer)
                default = catalog.get('default') or {}
                if selected_model:
                    provider, separator, model = selected_model.partition('/')
                    if separator and _catalog_lists(catalog, provider, model):
                        return True, True
                    if separator and any(failure.get('id') == provider
                                         for failure in catalog.get('failures', [])):
                        return True, None
                if _catalog_lists(catalog, default.get('provider'), default.get('model')):
                    return True, True
                if any(failure.get('id') == default.get('provider')
                       for failure in catalog.get('failures', [])):
                    return True, None
                return True, False
            except (HarnessError, TimeoutError, KeyError, TypeError):
                return True, None
    except HarnessError:
        return False, None


async def gateway_resolved_model(env: dict[str, str], selected_model: str) -> str:
    """Return the saved route when the gateway lists it; otherwise use the gateway default."""
    if not selected_model:
        return ''
    try:
        async with _Peer(env, interactions='none', connect_timeout=1, auth_timeout=1) as peer:
            catalog = await _model_catalog(peer)
    except (HarnessError, TimeoutError, KeyError, TypeError):
        return selected_model
    provider, separator, model = selected_model.partition('/')
    if separator and _catalog_lists(catalog, provider, model):
        return selected_model
    return ''


async def session_is_idle(env: dict[str, str], session_id: str) -> bool:
    """Confirm the persisted native session has no active or queued work."""
    async with _Peer(env, interactions='none', connect_timeout=1, auth_timeout=1) as peer:
        result = await peer.call('session/wait', {'request': {'sessionId': session_id, 'timeoutMs': 750,
                                                              'maxMessages': 1}})
        if not isinstance(result, dict) or result.get('reason') != 'idle':
            return False
        state = result.get('state')
        if not isinstance(state, dict) or state.get('running') is not False or state.get('pendingInput') != []:
            return False
        active, queue = state.get('active'), state.get('queue')
        return (active is False and queue is None) or (active is True and queue == [])


async def _next(queue):
    item = await queue.get()
    if isinstance(item, Exception):
        raise item
    if not isinstance(item, dict):
        raise HarnessError('DSH 返回无效事件内容')
    return item


async def _wait_active(peer, session_id):
    """Follow activation is asynchronous; Agent-lookup RPCs require a live scope."""
    stream_id, queue = await peer.open('session/observeState', {'request': {'sessionId': session_id}})
    try:
        async def wait():
            while True:
                state = await _next(queue)
                if state.get('active') is True:
                    return
        await asyncio.wait_for(wait(), 30)
    finally:
        await peer.close_stream(stream_id)


def _answer(questions, answers):
    """Preserve exact option labels; non-option input is free text, never an approval."""
    result = []
    for question in questions:
        selected = answers.get(question['id'], [])
        labels = {option['label'] for option in question.get('options', [])}
        choices = [value for value in selected if value in labels]
        custom = [value for value in selected if value not in labels]
        item = {'id': question['id'], 'selected': choices}
        if custom:
            item['custom'] = '\n'.join(custom)
        result.append(item)
    return {'answers': result}


NESTED_CLAUDE_CODE_HINT = "当前服务从 Claude Code 会话内启动。请在独立终端重启 SuperMarketing 后重新检查。"


def _terminal_provider_hint(error) -> str | None:
    """Project known failure categories without exposing provider diagnostics."""
    if not isinstance(error, dict) or not isinstance(code := error.get("code"), str):
        return None
    if code in ("TRANSPORT", "STREAM_CLOSED"):
        return "模型连接失败，请检查网络或代理后再试。"
    if code == "TIMEOUT":
        return "模型请求超时，请检查网络或模型服务后再试。"
    if code in ("AUTH", "MISSING_CREDENTIAL", "INVALID_CREDENTIAL",
                "ACCOUNT_SIGN_IN_REQUIRED", "ACCOUNT_TOKEN_INVALID"):
        return "模型鉴权失败，请检查模型设置中的凭据或登录状态。"
    if code in ("RATE_LIMIT", "QUOTA", "ACCOUNT_QUOTA"):
        return "模型请求受限，请检查用量或稍后再试。"
    message = error.get("message")
    if code == "INVALID_CONFIG" and message == "Local CLI launch refused inside a Claude Code session":
        return NESTED_CLAUDE_CODE_HINT
    if code == "UNKNOWN" and isinstance(message, str) and message.startswith("Local CLI failed (exit "):
        return "本机模型 CLI 运行失败，请检查 CLI 登录、模型配置及网络。"
    return None


class _Projection:
    """Current request only; durable seq and attempt indexes prevent duplicate output."""

    def __init__(self, request_id, emit, snapshot, continued_call_id="", *, cwd=None, output_root=None, presented_file=None):
        self.request_id, self.emit = request_id, emit
        self.continued_call_id = continued_call_id
        self.cursor = snapshot['cursor']
        values = snapshot.get('projections', {}).get('values', {})
        self.inbox = {key: list(values.get('inbox', {}).get(key, [])) for key in ('next-step', 'next-turn')}
        self.open_turn = None
        self.own_turn = None
        self.done = asyncio.Event()
        self.reason = None
        self.terminal_error: str | None = None
        self.revision = snapshot.get('assistantStream', {}).get('revision', 0)
        self.attempt = None
        self.next_index = 0
        self.live = {'token': '', 'thinking': ''}
        self.committed: dict[int, dict[str, str]] = {}
        self.tool_names: dict[str, str] = {}
        self.shell_calls: set[str] = set()
        self.owned_jobs: set[str] = set()
        self.job_tracking_uncertain = False
        self.session_id = snapshot['header']['id']
        self.cwd = cwd
        self.output_root = (Path(output_root).resolve() if output_root else
                            (cwd / "outputs").resolve() if cwd is not None else None)
        self.deliveries: dict[str, str] = {}
        self.presented_file = presented_file

    def _accept_deliveries(self, files):
        if self.output_root is None:
            return
        for entry in files:
            if len(self.deliveries) >= 32:
                break
            path = entry.get("path") if isinstance(entry, dict) else None
            if not isinstance(path, str) or any(ord(char) < 32 for char in path):
                continue
            try:
                relative_path = Path(path)
                if relative_path.parts[:1] == ("outputs",):
                    file = (self.output_root / Path(*relative_path.parts[1:])).resolve()
                else:
                    file = (self.cwd / path).resolve()
                relative = file.relative_to(self.output_root)
                if any(part.startswith((".", "_")) for part in relative.parts) or not file.is_file():
                    continue
                key = relative.as_posix()
                if self.presented_file and key not in self.deliveries:
                    self.presented_file(key)
                label = file.name.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
                self.deliveries[key] = f"[{label}](#/outputs/{quote(key)})"
            except (OSError, RuntimeError, ValueError):
                continue

    def _delivery_suffix(self):
        if not self.deliveries:
            return ""
        linked_targets = {
            unquote(target).replace("\\", "/")
            for token in _DELIVERY_MARKDOWN.finditer(self._text("token"))
            if (target := token["angle"] or token["target"]) is not None
        }
        links = [
            link for path, link in self.deliveries.items()
            if linked_targets.isdisjoint((f"outputs/{path}", f"/api/media/{path}", f"#/outputs/{path}"))
        ]
        return "\n\n" + "\n".join(f"- {link}" for link in links) if links else ""


    def _own(self, message):
        source = message.get('source', {})
        if self.continued_call_id:
            return source.get('kind') == 'user-question-reply' and source.get('callId') == self.continued_call_id
        return source.get('rpcId') == self.request_id

    def pending_ids(self):
        return [message['id'] for queue in self.inbox.values() for message in queue if self._own(message)]

    def _text(self, kind, *, include_live=True):
        return ''.join(part[kind] for part in self.committed.values()) + (self.live[kind] if include_live else '')

    def _replace(self):
        self.emit('replace', self._text('token', include_live=False))
        self.emit('thinking_replace', self._text('thinking'))

    def close_unconfirmed_tools(self):
        for name in self.tool_names.values():
            self.emit('activity', f'工具：{name} 结果未确认')
        self.tool_names.clear()

    def accept(self, value):
        if value.get('type') == 'assistant-stream':
            frame = value['frame']
            revision = frame['revision']
            if revision <= self.revision:
                return
            if revision != self.revision + 1:
                raise HarnessError('DSH 实时流出现缺口；请重新读取持久结果')
            self.revision = revision
            if frame['type'] == 'start':
                if self.live['token'] or self.live['thinking']:
                    self.live = {'token': '', 'thinking': ''}
                    self._replace()
                self.attempt = frame['attemptId'] if frame['turn'] == self.own_turn else None
                self.next_index = 0
            elif self.attempt is not None:
                if frame['attemptId'] != self.attempt or frame['index'] != self.next_index:
                    raise HarnessError('DSH 实时分块顺序不匹配')
                if frame['type'] == 'chunk':
                    self.next_index += 1
                    chunk = frame['chunk']
                    kind = {'text-delta': 'token', 'reasoning-delta': 'thinking'}.get(chunk.get('type'))
                    if kind:
                        self.live[kind] += chunk['text']
                        # Settled messages identify tool-associated narration.
                        # Hold prose until then so execution details do not flash as replies.
                        if kind == 'thinking':
                            self.emit(kind, chunk['text'])
                elif frame['type'] == 'end':
                    if frame['outcome']['kind'] == 'abandoned':
                        self.live = {'token': '', 'thinking': ''}
                        self._replace()
                    self.attempt = None
            return
        if value.get('type') != 'event':
            raise HarnessError('DSH 返回未知会话事件')
        event = value['event']
        seq = event['seq']
        if seq <= self.cursor:
            return
        if seq != self.cursor + 1:
            raise HarnessError('DSH 持久事件出现缺口；请重新读取会话')
        self.cursor = seq
        kind, data = event['type'], event['data']
        if kind == 'job/registered' and data.get('owner') == self.session_id:
            call = data.get('toolCall')
            if isinstance(call, dict):
                # A nested dispatch belongs to its root. A contradictory or
                # missing root cannot transfer a job by matching a child id.
                root = call.get('rootCallId', call.get('callId'))
                if isinstance(root, str) and root and root in self.shell_calls:
                    if isinstance(data.get('jobId'), str) and data['jobId']:
                        self.owned_jobs.add(data['jobId'])
                    else:
                        self.job_tracking_uncertain = True
        if kind == 'turn/start':
            self.open_turn = data['turn']
        elif kind == 'agent/inbox/spliced':
            queue = self.inbox[data['target']]
            start, count = data['start'], data.get('removedCount', 0)
            removed = queue[start:start + count]
            queue[start:start + count] = data['inserted']
            if any(self._own(message) for message in removed):
                if data.get('outcome') == 'canceled' and not data['inserted']:
                    self.reason = 'aborted'
                    self.done.set()
                elif self.open_turn is not None:
                    self.own_turn = self.open_turn
        elif kind == 'user/message' and self._own(data):
            self.own_turn = self.open_turn
        elif self.own_turn is not None and data.get('turn') == self.own_turn:
            if kind in ('assistant/message', 'assistant/attempt'):
                before = {key: self._text(key, include_live=key != 'token') for key in self.live}
                self.live = {'token': '', 'thinking': ''}
                question_context = False
                if kind == 'assistant/message':
                    part = {'token': '', 'thinking': ''}
                    for block in data['message']['content']:
                        key = {'text': 'token', 'reasoning': 'thinking'}.get(block.get('type'))
                        if key:
                            part[key] += block['text']
                    tool_calls = [block for block in data['message']['content'] if block.get('type') == 'tool-call']
                    # The prose paired with a user question can be the proposal
                    # the user is being asked to review. Keep it in the reply.
                    if any(call.get('name') != 'ask_user_question' for call in tool_calls):
                        if part['token'].strip():
                            self.emit('activity', part['token'])
                        part['token'] = ''
                    elif tool_calls and part['token'].strip():
                        question_context = True
                        part['token'] = part['token'].rstrip() + '\n\n'
                    op = event.get('surfaceOp')
                    if isinstance(op, dict) and op.get('op') == 'replace':
                        self.committed = {key: value for key, value in self.committed.items()
                                          if not op['startSeq'] <= key <= op['endSeq']}
                    self.committed[seq] = part
                for key in before:
                    now = self._text(key)
                    if now == before[key]:
                        continue
                    if now.startswith(before[key]) and not (key == 'token' and question_context):
                        self.emit(key, now[len(before[key]):])
                    else:
                        self.emit('replace' if key == 'token' else 'thinking_replace', now)
            elif kind == 'tool/call':
                if isinstance(data.get('callId'), str):
                    self.tool_names[data['callId']] = data['name']
                    if data['name'] in ('bash', 'pwsh'):
                        try:
                            arguments = json.loads(data['arguments']) if isinstance(data['arguments'], str) else data['arguments']
                            if not isinstance(arguments, dict) or not isinstance(arguments.get('run_in_background', False), bool):
                                raise ValueError('invalid background flag')
                            if not arguments.get('run_in_background', False):
                                self.shell_calls.add(data['callId'])
                        except (KeyError, TypeError, ValueError):
                            self.job_tracking_uncertain = True
                self.emit('activity', f"工具：{data['name']} running")
            elif kind == 'tool/result':
                message = data['message']
                call_id = message.get('toolCallId') or message.get('callId') or ''
                name = self.tool_names.pop(call_id, call_id or 'unknown')
                self.emit('activity', f"工具：{name} " + ('failed' if message.get('isError') else 'completed'))
            elif kind == 'deliverables/presented':
                self._accept_deliveries(data['files'])
            elif kind == 'turn/end':
                self.close_unconfirmed_tools()
                suffix = self._delivery_suffix()
                if suffix:
                    self.committed[seq] = {'token': suffix, 'thinking': ''}
                    self.emit('token', suffix)
                terminal = data['reason']
                self.reason = terminal['kind']
                cause = terminal.get('reason')
                if self.reason == 'error':
                    self.terminal_error = _terminal_provider_hint(terminal.get('error'))
                elif self.reason == 'aborted' and isinstance(cause, dict) and cause.get('kind') == 'hook':
                    budget_reason = cause.get('reason')
                    if budget_reason == 'SuperMarketing tool budget: enforcement_unavailable':
                        from easel.tool_budget_config import RECOVERY
                        self.terminal_error = RECOVERY
                    elif budget_reason == 'SuperMarketing tool budget: call_budget_exhausted':
                        self.terminal_error = '本轮达到工具调用次数上限。请拆分任务，或请管理员调整工具预算。'
                    elif budget_reason == 'SuperMarketing tool budget: time_budget_exhausted':
                        self.terminal_error = '本轮达到工具执行时间上限。请简化任务，或请管理员调整工具预算。'
                self.done.set()
        if kind == 'turn/end':
            self.open_turn = None


async def _visible_running_jobs(peer, session_id) -> set[str]:
    """Use the live roster only to report other jobs. It has no call ids."""
    try:
        stream_id, queue = await peer.open('job/list', {'request': {'sessionId': session_id}})
        try:
            frame = await asyncio.wait_for(_next(queue), 2)
            if not isinstance(frame, dict) or frame.get('type') != 'rows':
                return set()
            return {job['id'] for job in frame.get('jobs', [])
                    if isinstance(job, dict) and job.get('owner') == session_id
                    and job.get('status') in ('running', 'stopping') and isinstance(job.get('id'), str)}
        finally:
            await peer.close_stream(stream_id)
    except (HarnessError, TimeoutError, KeyError, TypeError, ValueError):
        return set()


async def _stop_owned_jobs(peer, session_id, projection) -> bool:
    """Stop only foreground jobs linked by durable tool and registration events."""
    if projection.session_id != session_id:
        raise HarnessError('DSH 任务所属会话不匹配')
    visible = await _visible_running_jobs(peer, session_id)
    if visible - projection.owned_jobs or projection.job_tracking_uncertain:
        projection.emit('activity', '仅停止本轮已确认的前台任务，其他任务保留运行')
    for job_id in sorted(projection.owned_jobs):
        followable = True
        try:
            receipt = await peer.call('job/kill', {'request': {'sessionId': session_id, 'jobId': job_id}})
        except HarnessError as error:
            # A job that already settled before the stop is gone from the
            # controller; that is a finished job, not an unknown cancellation.
            if 'job/not-found' not in str(error):
                raise
            receipt, followable = {'outcome': 'already-finished'}, False
        if not isinstance(receipt, dict) or receipt.get('outcome') not in ('requested', 'already-finished'):
            raise HarnessError('DSH 后台任务取消结果无法确认')
        if not followable:
            continue
        stream_id, queue = await peer.open('job/follow', {'request': {'sessionId': session_id, 'jobId': job_id}})
        try:
            while True:
                frame = await _next(queue)
                if not isinstance(frame, dict):
                    raise HarnessError('DSH 后台任务状态无效')
                job = frame.get('job')
                if frame.get('type') in ('opened', 'status') and isinstance(job, dict):
                    if job.get('id') != job_id or job.get('owner') != session_id:
                        raise HarnessError('DSH 后台任务归属不匹配')
                    if job.get('status') in ('completed', 'failed', 'killed'):
                        break
                if frame.get('type') == 'status':
                    raise HarnessError('DSH 后台任务终态无法确认')
        finally:
            await peer.close_stream(stream_id)
    if projection.owned_jobs or visible or projection.job_tracking_uncertain:
        # Job settlement only proves the shell's direct process outcome; the
        # Remote does not expose the subprocess owner's whole-range wait.
        return False
    return True


class _Interactions:
    """Asynchronous answers never block the mux reader or another Session."""

    def __init__(self, peer, client_id, session_id, ask, emit):
        self.peer, self.client_id, self.session_id = peer, client_id, session_id
        self.ask, self.emit = ask, emit
        self.pending = {}
        self.unpublished_timed = set()
        self.failure = asyncio.get_running_loop().create_future()

    async def listen(self, queue):
        try:
            while True:
                frame = await _next(queue)
                if frame['type'] == 'cancel':
                    task = self.pending.pop(frame['eventId'], None)
                    if task:
                        task.cancel()
                elif frame['type'] == 'waterfall':
                    if frame['eventId'] in self.pending:
                        raise HarnessError('DSH 重复发送待回答交互')
                    if len(self.pending) >= 64:
                        raise HarnessError('DSH 待回答交互超过并发上限')
                    task = asyncio.create_task(self._answer(frame))
                    self.pending[frame['eventId']] = task
                    task.add_done_callback(lambda done, key=frame['eventId']: self._finished(key, done))
                elif (frame['type'] == 'emit' and frame['event'] == 'api-session/error'
                      and frame['args'][0] == self.session_id):
                    raise _SessionExecutionError('DSH 会话执行或恢复失败，请检查本地诊断')
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if not self.failure.done():
                self.failure.set_result(error)

    def _finished(self, key, task):
        self.pending.pop(key, None)
        if not task.cancelled() and task.exception() and not self.failure.done():
            self.failure.set_result(task.exception())

    async def close(self):
        tasks = list(self.pending.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def reply(self, event_id, outcome):
        await self.peer.call('$events/result', {'clientId': self.client_id,
                                               'eventId': event_id, 'outcome': outcome})

    async def _answer(self, frame):
        event_id, request = frame['eventId'], frame['request']
        if frame['agentId'] != self.session_id or frame['event'] not in ('approval/request', 'user-questions/request'):
            await self.reply(event_id, {'kind': 'next'})
            return
        if frame['event'] == 'approval/request':
            approval = [{'questionId': 'permission', 'header': '执行授权',
                'question': f"DSH 请求工具权限（仅本次）：{request['toolName']}\n{request.get('reason', '')}",
                'options': [{'label': '仅允许本次'}, {'label': '拒绝'}]}]
            try:
                answers = await self.ask(approval)
            except asyncio.TimeoutError:
                await self.reply(event_id, {'kind': 'result', 'value': 'cancelled'})
                raise HarnessError('本次工具授权已超时。请核对原对话，仍需执行时重新发起授权。') from None
            values = answers.get('permission', [])
            value = 'allowed-once' if values == ['仅允许本次'] else 'rejected' if values == ['拒绝'] else 'cancelled'
            await self.reply(event_id, {'kind': 'result', 'value': value})
            return
        questions = request['questions']
        presented = [{**question, 'questionId': question['id']} for question in questions]
        wait = request.get('wait', {})
        wait_id = None
        try:
            timeout = None
            if wait.get('timed'):
                self.unpublished_timed.add(wait['callId'])
                wait_id, queue = await self.peer.open('userQuestions/attachWait', {
                    'agentId': self.session_id, 'callId': wait['callId']})
                try:
                    claim = await asyncio.wait_for(_next(queue), 30)
                except _StreamEnded:
                    return
                timeout = claim['remainingMs'] / 1000
            try:
                answer = (self.ask(presented, context={'native_id': self.session_id, 'call_id': wait['callId']})
                          if wait.get('timed') else self.ask(presented))
                answers = await asyncio.wait_for(answer, timeout)
            except asyncio.TimeoutError:
                await self.reply(event_id, {'kind': 'rejected', 'error': {
                    'name': 'UserQuestionError', 'code': 'ASK_TIMED_OUT',
                    'message': 'ask_user_question timed out before the user answered'}})
                self.emit('question_pending', json.dumps({'sessionId': self.session_id,
                    'callId': wait['callId'], 'questions': presented, 'state': 'continued'}, ensure_ascii=False))
                self.unpublished_timed.discard(wait['callId'])
                return
            await self.reply(event_id, {'kind': 'result', 'value': _answer(questions, answers)})
            self.unpublished_timed.discard(wait.get('callId'))
        finally:
            if wait_id:
                await self.peer.close_stream(wait_id)


async def recover_prompt(env, session_id: str, request_id: str, after_seq: int, *, abandoned_input=(), cwd=None):
    """Find the submitted turn and close an abandoned foreground wait it owns."""
    async with _Peer(env, interactions='none', connect_timeout=1, auth_timeout=1) as peer:
        state = await peer.call('session/state', {'request': {'sessionId': session_id}})
        pending = state.get('pendingInput', [])
        abandoned_wait = bool(pending) and all(kind in abandoned_input for kind in pending)
        if (state['running'] or state['queue']) and not abandoned_wait:
            return 'running', ''
        before = state['cursor'] + 1
        events = []
        while before > after_seq + 1:
            page = await peer.call('session/events', {'request': {
                'address': {'kind': 'session', 'sessionId': session_id},
                'throughSeq': state['cursor'], 'beforeSeq': before, 'maxMessages': 64}})
            batch = [record['event'] for record in page['records'] if 'event' in record]
            if not batch:
                break
            events.extend(event for event in batch if event['seq'] > after_seq)
            oldest = min(event['seq'] for event in batch)
            if not page['hasMore'] or oldest >= before:
                break
            before = oldest

        projection = _Projection(request_id, lambda *_: None, {'cursor': after_seq, 'header': {'id': session_id}}, cwd=cwd,
                                 output_root=env.get('SUPERMARKETING_OUTPUTS_DIR'))
        for event in sorted(events, key=lambda event: event['seq']):
            projection.accept({'type': 'event', 'event': event})
            if projection.done.is_set():
                break
        if state['running'] or state['queue']:
            if (abandoned_wait and not state['queue'] and projection.own_turn is not None
                    and projection.own_turn == projection.open_turn and not projection.done.is_set()):
                current = await peer.call('session/state', {'request': {'sessionId': session_id}})
                if current == state:
                    await peer.call('session/cancel', {'request': {'sessionId': session_id}})
                    settled = await peer.call('session/wait', {'request': {
                        'sessionId': session_id, 'timeoutMs': 1000, 'afterSeq': state['cursor']}})
                    if settled.get('reason') == 'idle':
                        return 'input_cancelled', projection._text('token')
            return 'running', ''
    return projection.reason, projection._text('token')


async def recover_timed_questions(env, session_id: str, cwd: Path) -> list[dict]:
    """Read continued questions from the native session without claiming input."""
    async with _Peer(env, interactions='none', connect_timeout=1, auth_timeout=1) as peer:
        _, queue = await peer.open('session/follow', {'request': {
            'address': {'kind': 'session', 'sessionId': session_id}}})
        snapshot = await _next(queue)
        _validate_snapshot(snapshot, session_id, cwd)
        active = snapshot.get('projections', {}).get('values', {}).get('userQuestions', {}).get('active', [])
        return [question for question in active if question['state'] == 'continued']


async def available_models(request: RunRequest) -> list[dict]:
    """Read configured DSH provider/model routes without creating a Session."""
    async with _Peer(request.env) as peer:
        catalog = await peer.call('session/modelCatalog', {})
        default = catalog.get('default', {})
        return [{'id': group['id'] + '/' + model['id'],
                 'label': group.get('name', group['id']) + ' / ' + model.get('name', model['id']),
                 'default': group['id'] == default.get('provider') and model['id'] == default.get('model')}
                for group in catalog['groups'] for model in group['models']]


async def answer_continued(request: RunRequest, call_id: str, answers: dict[str, list[str]]) -> bool:
    """Answer a still-pending continued question using its durable call identity.

    The caller must authorize the business-session binding before invoking this.
    Missing or already-settled questions return False; no ordinary prompt is sent.
    """
    if not request.native_id:
        raise HarnessError('DSH 问答缺少原生会话绑定')
    async with _Peer(request.env) as peer:
        stream_id, queue = await peer.open('session/follow', {'request': {
            'address': {'kind': 'session', 'sessionId': request.native_id}, 'activate': True}})
        snapshot = await asyncio.wait_for(_next(queue), 30)
        _validate_snapshot(snapshot, request.native_id, request.cwd)
        active = snapshot.get('projections', {}).get('values', {}).get('userQuestions', {}).get('active', [])
        question = next((item for item in active if item['callId'] == call_id and item['state'] == 'continued'), None)
        if question is None:
            return False
        await _wait_active(peer, request.native_id)
        return await peer.call('userQuestions/answer', {'agentId': request.native_id,
            'callId': call_id, 'answer': _answer(question['questions'], answers)})


def _validate_snapshot(snapshot, session_id, cwd):
    if snapshot.get('type') != 'snapshot' or snapshot.get('header', {}).get('id') != session_id:
        raise HarnessError('DSH 返回不同会话，不会替换已有绑定')
    stored = snapshot['header'].get('cwd')
    if not stored or Path(stored).resolve() != cwd.resolve():
        raise HarnessError('DSH 会话工作目录不一致，不会重新绑定')


class DSHAdapter:
    descriptor = Descriptor('dsh', 'DSH', 'DSH Web Remote', '启动 SuperMarketing 的 DSH Web profile 并配置本机连接')

    async def run(self, request: RunRequest, emit, ask, bind):
        if request.review_images and (
            request.sandbox != 'read-only' or not request.node_request_id or request.native_id
            or not request.model or len(request.review_images) > 6
            or any(not data.startswith(b'\xff\xd8') or len(data) > 512_000 for data in request.review_images)
        ):
            raise HarnessError('图片检查需要独立只读会话、明确的模型和最多六张缩略图')
        if request.sandbox not in ('read-only', 'workspace-write'):
            raise HarnessError('DSH 权限设置仅允许只读或工作区写入')
        if request.continued_call_id and not request.native_id:
            raise HarnessError('DSH 待回答问题缺少原生会话绑定')
        from easel.tool_budget_config import require_tool_budget
        async with _Peer(request.env) as peer:
            await require_tool_budget(request.env, peer)
            _, events = await peer.open('$events', {})
            ready = await asyncio.wait_for(_next(events), 30)
            if ready.get('type') != 'ready' or not isinstance(ready.get('clientId'), str):
                raise HarnessError('DSH 交互通道尚未就绪')
            session_id = request.native_id
            if not session_id:
                spec = {'cwd': str(request.cwd.resolve())}
                if request.node_request_id:
                    spec['agentPreset'] = 'marketing-work-copy'
                created = await peer.call('session/create', {'request': spec})
                if request.node_request_id and created.get('agentPreset') != 'marketing-work-copy':
                    raise HarnessError('DSH 未启用禁止工具执行的正文预设，未提交模型请求')
                session_id = created.get('sessionId')
                if not isinstance(session_id, str) or not session_id:
                    raise HarnessError('DSH 未返回原生会话 ID')
                bind(session_id)
                if request.node_request_id:
                    # Pin a local label before prompting so the automatic title generator cannot make a second model request.
                    await peer.call('session/rename', {'request': {'sessionId': session_id,
                        'title': '正文 · ' + request.node_request_id[:8]}})
            _, follow = await peer.open('session/follow', {'request': {
                'address': {'kind': 'session', 'sessionId': session_id},
                'assistantStream': True, 'activate': True}})
            snapshot = await asyncio.wait_for(_next(follow), 30)
            _validate_snapshot(snapshot, session_id, request.cwd)
            continued = None
            if request.continued_call_id:
                questions = snapshot.get('projections', {}).get('values', {}).get('userQuestions', {}).get('active', [])
                continued = next((item for item in questions
                                  if item['callId'] == request.continued_call_id and item['state'] == 'continued'), None)
                if continued is None:
                    emit('question_reply_rejected', '')
                    raise HarnessError('DSH 问题已关闭或已回答，未提交新消息')
            interactions = _Interactions(peer, ready['clientId'], session_id, ask, emit)
            listener = asyncio.create_task(interactions.listen(events))
            prompt_id = request.node_request_id or str(uuid4())
            projection = _Projection(prompt_id, emit, snapshot, request.continued_call_id, cwd=request.cwd,
                                     output_root=request.env.get('SUPERMARKETING_OUTPUTS_DIR'),
                                     presented_file=request.presented_file)
            async def consume():
                while not projection.done.is_set():
                    event = await _next(follow)
                    projection.accept(event)
                    if request.node_request_id and event.get('type') == 'assistant-stream':
                        frame = event['frame']
                        if frame.get('type') == 'start' and frame.get('turn') == projection.own_turn:
                            emit('node_native_identity', json.dumps({'turn': projection.own_turn,
                                'modelAttemptId': frame.get('attemptId')}))
                    if request.node_request_id and projection.own_turn is not None and event.get('type') == 'event':
                        record = event['event']
                        data = record['data']
                        if data.get('turn') == projection.own_turn:
                            emit('node_native_identity', json.dumps({
                                'turn': projection.own_turn,
                                'usage': data.get('usage') if record['type'] == 'assistant/message' else None,
                                'callId': data.get('callId') if record['type'] == 'tool/call' else None,
                            }))
            consumer = asyncio.create_task(consume())
            admitted = False
            try:
                await _wait_active(peer, session_id)
                command = await peer.call('commands/execute', {'agentId': session_id,
                    'line': '/permission ' + request.sandbox, 'submittedAttachments': []})
                if not isinstance(command, dict) or command.get('result', {}).get('kind') != 'success':
                    raise HarnessError('DSH 无法设置请求的权限范围，未发送任务')
                if request.model:
                    provider, separator, model = request.model.partition('/')
                    if not separator or not provider or not model:
                        raise HarnessError('DSH 模型必须使用 provider/model 格式')
                    await peer.call('session/selectSessionModel', {'request': {
                        'sessionId': session_id, 'provider': provider, 'model': model}})
                for question in snapshot.get('projections', {}).get('values', {}).get('userQuestions', {}).get('active', []):
                    if question['state'] == 'continued' and question['callId'] != request.continued_call_id:
                        emit('question_pending', json.dumps({'sessionId': session_id, **question,
                            'questions': [{**item, 'questionId': item['id']} for item in question['questions']]}, ensure_ascii=False))
                if request.continued_call_id:
                    emit('question_reply_submitting', '')
                    admitted = True
                    accepted = await peer.call('userQuestions/answer', {'agentId': session_id,
                        'callId': request.continued_call_id,
                        'answer': _answer(continued['questions'], request.continued_answers)})
                    if not accepted:
                        admitted = False
                        emit('question_reply_rejected', '')
                        raise HarnessError('DSH 问题已关闭或已回答，未提交新消息')
                    emit('question_reply_accepted', '')
                else:
                    if request.node_request_id:
                        fixed_prompt = request.prompt
                    else:
                        fixed_prompt = harness_instructions(request) + '\n\n' + request.prompt
                    if request.expected_route:
                        from .dsh_model_config import admission_route
                        live = await admission_route(request.env, request.model)
                        if (live.get('protocol'), live.get('endpointId')) != request.expected_route:
                            raise HarnessError('正文替代通道的地址或协议已变化，未发送请求')
                    if request.session_key:
                        emit('prompt_identity', json.dumps({'request_id': prompt_id, 'native_id': session_id,
                                                            'after_seq': snapshot['cursor']}))
                    # Treat a lost acknowledgement as uncertain admission; cancellation is still attempted.
                    admitted = True
                    await peer.call('session/prompt', {'request': {'requestId': prompt_id,
                        'sessionId': session_id, 'mode': 'queue',
                        'content': [{'type': 'text', 'text': fixed_prompt}, *(
                            {'type': 'image', 'mediaType': 'image/jpeg', 'data': base64.b64encode(data).decode('ascii')}
                            for data in request.review_images
                        )],
                        'clientTimeZone': request.env.get('TZ', 'Asia/Shanghai')}})
                finished, _ = await asyncio.wait([consumer, interactions.failure], return_when=asyncio.FIRST_COMPLETED)
                if interactions.failure in finished:
                    failure = interactions.failure.result()
                    if not isinstance(failure, _SessionExecutionError):
                        raise failure
                    # Native agent/error can precede its finally block's durable turn/end.
                    logger = logging.getLogger(__name__)
                    try:
                        if projection.own_turn is None:
                            raise failure
                        await asyncio.wait_for(asyncio.shield(consumer), 3)
                    except (HarnessError, TimeoutError) as follow_error:
                        logger.warning('DSH session error relay: turn=%s cursor=%s pending_tools=%s follow=%s',
                                       projection.own_turn, projection.cursor, len(projection.tool_names),
                                       type(follow_error).__name__)
                        raise failure from None
                    logger.warning('DSH session error relay: turn=%s cursor=%s terminal=%s',
                                   projection.own_turn, projection.cursor, projection.reason)
                await consumer
                if projection.reason != 'completed':
                    raise HarnessError(projection.terminal_error or f'DSH 本轮未正常完成（{projection.reason}）')
                # A timeout response can commit turn/end before its HTTP reply
                # returns. Retain the pending-question publication from that task.
                if interactions.pending:
                    await asyncio.wait_for(asyncio.gather(*interactions.pending.values()), 30)
                if interactions.unpublished_timed:
                    stream_id, queue = await peer.open('session/follow', {'request': {
                        'address': {'kind': 'session', 'sessionId': session_id}, 'activate': True}})
                    try:
                        refreshed = await asyncio.wait_for(_next(queue), 30)
                        _validate_snapshot(refreshed, session_id, request.cwd)
                        for question in refreshed.get('projections', {}).get('values', {}).get('userQuestions', {}).get('active', []):
                            if question['callId'] in interactions.unpublished_timed and question['state'] == 'continued':
                                emit('question_pending', json.dumps({'sessionId': session_id, **question,
                                    'questions': [{**item, 'questionId': item['id']} for item in question['questions']]},
                                    ensure_ascii=False))
                    finally:
                        await peer.close_stream(stream_id)
            except BaseException as error:
                if (isinstance(error, (_MuxDisconnected, _RpcTransportError)) and admitted and not request.continued_call_id
                        and not interactions.pending and not interactions.unpublished_timed):
                    try:
                        reason, text = await asyncio.wait_for(recover_prompt(
                            request.env, session_id, prompt_id, snapshot['cursor'], cwd=request.cwd), 3)
                    except asyncio.CancelledError as cancellation:
                        error = cancellation
                        reason = None
                    except (HarnessError, TimeoutError, KeyError, TypeError, ValueError):
                        reason = None  # The original disconnect still owns the error and cleanup.
                    if reason == 'completed':
                        if text != projection._text('token'):
                            emit('replace', text)
                        projection.close_unconfirmed_tools()
                        emit('activity', '连接中断后已找回本轮完整回复')
                        return
                explicit_cancel = isinstance(error, asyncio.CancelledError)
                if admitted and (not projection.done.is_set() or (explicit_cancel and
                        (projection.owned_jobs or projection.job_tracking_uncertain))):
                    async def cancel():
                        removed_before_start = False
                        if not projection.done.is_set():
                            pending = projection.pending_ids()
                            if pending:
                                for item_id in pending:
                                    await peer.call('session/updateQueue', {'request': {
                                        'sessionId': session_id, 'itemId': item_id, 'action': {'kind': 'remove'}}})
                            elif projection.own_turn is None or projection.open_turn != projection.own_turn:
                                # session/cancel addresses whatever turn is active. Never
                                # cancel another request while our admission is uncertain.
                                if explicit_cancel:
                                    raise HarnessError('DSH 尚未确认当前任务所属的会话轮次')
                                return
                            else:
                                await peer.call('session/cancel', {'request': {'sessionId': session_id}})
                            await consumer
                            removed_before_start = bool(pending) and projection.own_turn is None and projection.reason == 'aborted'
                        if explicit_cancel:
                            emit('stop_receipt', 'turn-ended')
                            if removed_before_start:
                                # The durable cancellation names our queued request. Other
                                # turns in the session keep their jobs and may still be busy.
                                emit('stop_receipt', 'not-started')
                                return
                            await _stop_owned_jobs(peer, session_id, projection)
                            # A terminal job or empty roster does not prove that descendants exited.
                            emit('activity', '本轮已结束，所属进程范围未完全确认，待核查')
                        state = await peer.call('session/wait', {'request': {
                            'sessionId': session_id, 'afterSeq': projection.cursor, 'timeoutMs': 5000}})
                        # An observed turn/end proves this turn is over even when
                        # the follow snapshot has no further idle event to report.
                        if not isinstance(state, dict) or state.get('reason') != 'idle':
                            stopped_turn = ((projection.reason in ('aborted', 'completed')
                                             or explicit_cancel) and bool(projection.owned_jobs))
                            if not stopped_turn:
                                raise HarnessError('DSH 取消后的会话空闲状态尚未确认')
                    cancel_task = asyncio.create_task(cancel())
                    try:
                        await asyncio.wait_for(asyncio.shield(cancel_task), 10)
                    except (Exception, asyncio.CancelledError) as cleanup_error:
                        emit('activity', '未确认 DSH 取消终态，请检查会话状态后继续')
                        if explicit_cancel:
                            raise HarnessError('DSH 停止尚未确认；请检查任务状态后继续') from cleanup_error
                    finally:
                        if not cancel_task.done():
                            cancel_task.cancel()
                        await asyncio.gather(cancel_task, return_exceptions=True)
                projection.close_unconfirmed_tools()
                raise error
            finally:
                consumer.cancel()
                listener.cancel()
                await interactions.close()
                await asyncio.gather(consumer, listener, return_exceptions=True)
