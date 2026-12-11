"""Inspect Chrome frames and run JavaScript in an explicitly named frame."""

from contextlib import contextmanager
import json
import time

from .browser_cdp import _CDP_ERRORS, _duration, _page_socket, _port_number, _remaining, _runtime_value, _tab_id
from .browser_page import _snapshot_expression


class _FrameConnection:
    def __init__(self, socket, deadline):
        self.socket = socket
        self.deadline = deadline
        self.sequence = 0
        self.sessions = {None: None}
        self.contexts = {}

    def _event(self, message):
        name = message.get('method')
        session = message.get('sessionId')
        parameters = message.get('params', {})
        if name == 'Target.attachedToTarget':
            self.sessions[parameters['sessionId']] = None
        elif name == 'Target.detachedFromTarget':
            self.sessions.pop(parameters['sessionId'], None)
        elif name == 'Runtime.executionContextCreated':
            context = parameters['context']
            data = context.get('auxData', {})
            if data.get('isDefault') and data.get('frameId') and context.get('uniqueId'):
                self.contexts[(session, data['frameId'])] = context['uniqueId']
        elif name == 'Runtime.executionContextsCleared':
            self.contexts = {key: value for key, value in self.contexts.items() if key[0] != session}
        elif name == 'Runtime.executionContextDestroyed':
            unique = parameters.get('executionContextUniqueId')
            self.contexts = {key: value for key, value in self.contexts.items() if value != unique}

    def send(self, method, params=None, session=None):
        self.sequence += 1
        command = {'id': self.sequence, 'method': method, 'params': params or {}}
        if session is not None:
            command['sessionId'] = session
        _remaining(self.deadline)
        self.socket.send(json.dumps(command))
        while True:
            message = json.loads(self.socket.recv(timeout=_remaining(self.deadline)))
            if message.get('id') == self.sequence:
                break
            self._event(message)
        if 'error' in message:
            raise RuntimeError(f"{method}: {message['error'].get('message', message['error'])}")
        return message['result']

    def tree(self):
        opened = set()
        trees = []
        # Out-of-process iframes expose a distinct CDP session. Attach on each
        # parent session so nested cross-site frames are discovered as well.
        while len(opened) < 64:
            pending = [session for session in self.sessions if session not in opened]
            if not pending:
                break
            session = pending[0]
            opened.add(session)
            try:
                self.send('Target.setAutoAttach', {
                    'autoAttach': True, 'waitForDebuggerOnStart': False, 'flatten': True,
                    'filter': [{'type': 'iframe'}],
                }, session)
                tree = self.send('Page.getFrameTree', session=session)['frameTree']
            except RuntimeError:
                if session in self.sessions:
                    raise
                continue
            trees.append((tree, session))
        frames = {}
        for tree, session in trees:
            pending = [tree]
            while pending:
                node = pending.pop()
                frame = node['frame']
                frames[frame['id']] = (frame, session)
                pending.extend(reversed(node.get('childFrames', [])))
        return frames, any(session not in opened for session in self.sessions)

    def evaluate(self, session, frame_id, expression):
        context = self.contexts.get((session, frame_id))
        if not context:
            raise RuntimeError('The frame has no current JavaScript context. Inspect frames again after it loads.')
        result = self.send('Runtime.evaluate', {
            'expression': expression, 'uniqueContextId': context, 'awaitPromise': True, 'returnByValue': True,
        }, session)
        return _runtime_value(result)


@contextmanager
def _connection(port, tab, timeout):
    port = _port_number(port)
    deadline = time.monotonic() + _duration(timeout, 'timeout')
    target = _tab_id(port, tab, deadline)
    with _page_socket(port, target, deadline) as socket:
        yield _FrameConnection(socket, deadline)


def inspect_frames(max_per_frame=30, port=9222, tab=None, timeout=10, max_frames=24):
    """List Chrome frames and their visible controls, including cross-site iframes.

    Returns {value: [{id, parent_id, url, name, elements, truncated}], truncated}.
    Control selectors and rectangles are relative to the frame. Pass the frame's
    exact id to frame_eval. A frame may report an error if it navigates or closes.
    Use max_per_frame=0 to list frame identities without inspecting controls.
    """
    try:
        limit = int(max_per_frame)
        frame_limit = int(max_frames)
        if not 0 <= limit <= 100 or not 1 <= frame_limit <= 64:
            raise ValueError('max_per_frame must be 0-100 and max_frames must be 1-64')
        # Adapted from Hybrid_Agent browser@e8c4063, BrowserSession.inspect_frames.
        expression = _snapshot_expression(None, limit) if limit else None
        with _connection(port, tab, timeout) as connection:
            frames, truncated = connection.tree()
            records = []
            enabled = set()
            for frame, session in list(frames.values())[:frame_limit]:
                record = {'id': frame['id'], 'parent_id': frame.get('parentId'), 'url': frame.get('url', ''),
                          'name': frame.get('name', ''), 'elements': [], 'truncated': False}
                records.append(record)
                if expression is None:
                    continue
                try:
                    if session not in enabled:
                        connection.send('Runtime.enable', session=session)
                        enabled.add(session)
                    snapshot = connection.evaluate(session, frame['id'], expression)['value']
                    record.update(elements=snapshot['elements'], truncated=snapshot['truncated'])
                except RuntimeError as exc:
                    record['error'] = str(exc)
            return {'value': records, 'truncated': truncated or len(frames) > frame_limit
                    or any(record['truncated'] for record in records)}
    except (*_CDP_ERRORS, OverflowError) as exc:
        return {'error': str(exc)}


def frame_eval(frame_id, expression, port=9222, tab=None, timeout=30):
    """Evaluate a JS expression in the exact Chrome frame ID from inspect_frames.

    Accepts the same JavaScript expression form as browser_cdp.cdp_eval and waits for
    a returned Promise. Handles same-origin and cross-site iframes on the chosen
    tab. Returns {value, type} or {error}; a missing frame never falls back.
    """
    try:
        if not isinstance(frame_id, str) or not frame_id.strip():
            raise ValueError('Pass an exact frame ID from inspect_frames')
        if not isinstance(expression, str) or not expression.strip():
            raise ValueError('expression must be a nonempty JavaScript expression')
        with _connection(port, tab, timeout) as connection:
            frames, _ = connection.tree()
            if frame_id not in frames:
                raise ValueError('Frame ID is not present on this tab. Inspect frames again.')
            _, session = frames[frame_id]
            connection.send('Runtime.enable', session=session)
            return connection.evaluate(session, frame_id, expression)
    except _CDP_ERRORS as exc:
        return {'error': str(exc)}
