"""Exercise real local IPC framing/authentication, not a mocked transport."""

import json
import socket
import struct
import tempfile
import threading
import time
import zlib

import pytest

from evil_genius.bridge import MAX_FRAME, BridgeClient, BridgeError, BridgeServer, _receive, _send
from evil_genius.contracts import PROTOCOL_VERSION, LiveSnapshot


class InspectionAdapter:
    """Scheduling boundary fixture; no native-Live correctness claim."""

    def __init__(self, instance_id="test-instance"):
        self.calls = []
        self.instance_id = instance_id

    def snapshot(self):
        self.calls.append(threading.get_ident())
        return LiveSnapshot(
            self.instance_id, "test-session", "12.4.17", capabilities={"variant": "Suite"}
        )

    def probe(self):
        raise AssertionError("No probe requested")

    def execute(self, command, client_id):
        raise AssertionError("No mutation requested")

    def reconcile(self, request_id, *, resolve_partial=True):
        raise AssertionError("No reconciliation requested")

    def confirm_disposable(self, session_id, confirmation, client_id):
        raise AssertionError("No mutation gate requested")

    def declare_sync(self, session_id, declaration, client_id):
        raise AssertionError("No sync declaration requested")


@pytest.fixture
def server():
    # macOS sockaddr_un is short; pytest's full temporary test paths exceed it.
    with tempfile.TemporaryDirectory(prefix="eg-", dir="/tmp") as runtime:
        adapter = InspectionAdapter()
        server = BridgeServer(adapter, runtime)
        try:
            yield server, adapter, runtime
        finally:
            server.close()
            server.thread.join(timeout=1)


def test_oversized_frame_is_rejected_without_payload_allocation():
    left, right = socket.socketpair()
    try:
        left.sendall(struct.pack("!I", MAX_FRAME + 1))
        with pytest.raises(BridgeError, match="bounded"):
            _receive(right)
    finally:
        left.close()
        right.close()


def test_authentication_failure_never_enters_live_queue(server):
    server, adapter, _ = server
    calls = list(adapter.calls)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(1)
        connection.connect(str(server.socket_path))
        _send(
            connection,
            {
                "protocol": PROTOCOL_VERSION,
                "token": "wrong-token",
                "client_id": "intruder",
                "operation": "snapshot",
                "arguments": {},
            },
        )
        response = _receive(connection)
    assert "error" in response
    assert server.jobs.empty()
    assert adapter.calls == calls


def test_arbitrary_operation_is_rejected_before_scheduling(server):
    server, adapter, _ = server
    calls = list(adapter.calls)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(1)
        connection.connect(str(server.socket_path))
        _send(
            connection,
            {
                "protocol": PROTOCOL_VERSION,
                "token": server.token,
                "client_id": "client",
                "operation": "eval",
                "arguments": {"code": "anything"},
            },
        )
        response = _receive(connection)
    assert "error" in response
    assert server.jobs.empty()
    assert adapter.calls == calls


def test_native_access_occurs_on_pump_thread_not_network_worker(server):
    server, adapter, runtime = server
    client = BridgeClient(directory=runtime)
    results = []
    errors = []

    def request():
        try:
            results.append(client.snapshot())
        except (RuntimeError, OSError, ValueError, TypeError) as error:
            errors.append(error)

    worker = threading.Thread(target=request)
    worker.start()
    deadline = time.monotonic() + 2
    while worker.is_alive() and time.monotonic() < deadline:
        server.pump()
        time.sleep(0.001)
    worker.join(timeout=1)
    client.close()
    assert errors == []
    assert isinstance(results[0], LiveSnapshot)
    assert set(adapter.calls) == {threading.get_ident()}


def test_discovery_rejects_world_readable_authentication_file(server):
    server, _, runtime = server
    server.discovery_path.chmod(0o644)
    client = BridgeClient(directory=runtime)
    with pytest.raises(BridgeError, match="private"):
        client.snapshot()
    client.close()


def test_nonfinite_json_is_rejected():
    left, right = socket.socketpair()
    try:
        payload = zlib.compress(json.dumps({"number": float("nan")}).encode())
        left.sendall(struct.pack("!I", len(payload)) + payload)
        with pytest.raises(BridgeError, match="Malformed"):
            _receive(right)
    finally:
        left.close()
        right.close()


def _scheduled_request(server, method):
    results, failures = [], []

    def invoke():
        try:
            results.append(method())
        except (RuntimeError, OSError, ValueError, TypeError) as error:
            failures.append(error)

    worker = threading.Thread(target=invoke)
    worker.start()
    deadline = time.monotonic() + 4
    while worker.is_alive() and time.monotonic() < deadline:
        server.pump()
        time.sleep(0.001)
    worker.join(timeout=1)
    if worker.is_alive():
        raise AssertionError("IPC request did not complete")
    if failures:
        raise failures[0]
    return results[0]


def test_read_only_dead_endpoint_rediscovers_replacement_without_ownership(server):
    original, _, runtime = server
    client = BridgeClient(directory=runtime, timeout=1)
    first = _scheduled_request(original, client.snapshot)
    original.close()
    original.thread.join(timeout=1)
    replacement = BridgeServer(InspectionAdapter("replacement"), runtime)
    try:
        second = _scheduled_request(replacement, client.snapshot)
        assert first.instance_id == "test-instance"
        assert second.instance_id == "replacement"
    finally:
        client.close()
        replacement.close()
        replacement.thread.join(timeout=1)


def test_uncertain_execute_never_rediscovers_a_new_instance(server):
    import uuid

    from evil_genius.contracts import Command

    original, _, runtime = server
    client = BridgeClient(directory=runtime, timeout=1)
    _scheduled_request(original, client.snapshot)
    request = Command(str(uuid.uuid4()), "test-session", "stop")
    with pytest.raises(BridgeError, match="unresolved"):
        _scheduled_request(original, lambda: client.execute(request))
    original.close()
    original.thread.join(timeout=1)
    replacement_adapter = InspectionAdapter("replacement")
    replacement = BridgeServer(replacement_adapter, runtime)
    try:
        calls = list(replacement_adapter.calls)
        with pytest.raises(BridgeError, match="unresolved"):
            client.reconnect()
        with pytest.raises(BridgeError):
            client.snapshot()
        assert replacement.jobs.empty()
        assert replacement_adapter.calls == calls
    finally:
        client.close()
        replacement.close()
        replacement.thread.join(timeout=1)


def test_compressed_input_cannot_exceed_decoded_size_limit():
    payload = zlib.compress(b'{"value":"' + b"x" * MAX_FRAME + b'"}')
    left, right = socket.socketpair()
    try:
        left.sendall(struct.pack("!I", len(payload)) + payload)
        with pytest.raises(BridgeError, match="bounded"):
            _receive(right)
    finally:
        left.close()
        right.close()


@pytest.mark.parametrize(
    "payload",
    [
        b'{"legacy":"uncompressed"}',
        zlib.compress(b'{"valid":true}')[:-1],
        zlib.compress(b'{"valid":true}') + b"trailing bytes",
        zlib.compress(b'{"valid":true}') + zlib.compress(b'{"second":true}'),
    ],
)
def test_invalid_or_multiple_compression_streams_are_not_accepted(payload):
    left, right = socket.socketpair()
    try:
        left.sendall(struct.pack("!I", len(payload)) + payload)
        with pytest.raises(BridgeError, match="Malformed"):
            _receive(right)
    finally:
        left.close()
        right.close()


def test_outbound_decoded_size_limit_applies_before_any_bytes_are_sent():
    left, right = socket.socketpair()
    try:
        with pytest.raises(BridgeError, match="bounded"):
            _send(left, {"compressible": "x" * MAX_FRAME})
        right.setblocking(False)
        with pytest.raises(BlockingIOError):
            right.recv(1)
    finally:
        left.close()
        right.close()


def test_exact_decoded_frame_limit_is_accepted():
    value = "x" * (MAX_FRAME - 2)
    left, right = socket.socketpair()
    try:
        _send(left, value)
        assert _receive(right) == value
    finally:
        left.close()
        right.close()


def test_only_confirmed_ipc_owner_can_supply_sync_declaration():
    from uuid import uuid4

    from test_live_adapter import Application

    from evil_genius.bridge import CONFIRMATION
    from evil_genius.contracts import Command
    from evil_genius.live_adapter import LiveAdapter

    application = Application()
    adapter = LiveAdapter(application)
    with tempfile.TemporaryDirectory(prefix="eg-", dir="/tmp") as runtime:
        server = BridgeServer(adapter, runtime)
        owner, observer = BridgeClient(directory=runtime), BridgeClient(directory=runtime)
        try:
            snapshot = _scheduled_request(
                server, lambda: owner.confirm_disposable(adapter.session_id, CONFIRMATION)
            )
            with pytest.raises(BridgeError):
                _scheduled_request(server, lambda: observer.declare_sync(snapshot.session_id, "no"))
            assert adapter.snapshot().transport_governed is None
            declared = _scheduled_request(
                server, lambda: owner.declare_sync(snapshot.session_id, "no")
            )
            request = Command(str(uuid4()), declared.session_id, "play")
            result = _scheduled_request(server, lambda: owner.execute(request))
            assert result.outcome == "applied"
            assert application.song.is_playing is True
            assert application.song.current_song_time == 24
            with pytest.raises(BridgeError):
                _scheduled_request(server, lambda: owner.declare_sync("stale-session", "yes"))
            assert adapter.snapshot().capabilities["sync_declaration"] == "no"
        finally:
            owner.close()
            observer.close()
            server.close()
            server.thread.join(timeout=1)


@pytest.mark.parametrize("operation", ["play", "stop", "restart"])
@pytest.mark.parametrize("expired_after_dispatch", [False, True])
def test_transport_acknowledgement_observes_next_callback_without_replaying(
    operation, expired_after_dispatch
):
    from uuid import uuid4

    from test_live_adapter import Application

    from evil_genius.bridge import CONFIRMATION
    from evil_genius.contracts import Command
    from evil_genius.live_adapter import LiveAdapter

    application = Application()
    song = application.song
    song.is_playing = operation == "stop"
    pending, writes = [], []

    def start():
        writes.append(True)
        pending.append(True)

    def stop():
        writes.append(False)
        pending.append(False)

    song.continue_playing, song.stop_playing = start, stop
    adapter = LiveAdapter(application)
    with tempfile.TemporaryDirectory(prefix="eg-", dir="/tmp") as runtime:
        server = BridgeServer(adapter, runtime)
        client = BridgeClient(directory=runtime)
        pump = server.pump

        def native_callback():
            # Emulate the observed Live event-loop publication, not a setter
            # that immediately changes the observable playback property.
            if pending:
                song.is_playing = pending.pop()
                if expired_after_dispatch:
                    server._settling_job.deadline = 0
            pump()

        server.pump = native_callback
        try:
            snapshot = _scheduled_request(
                server, lambda: client.confirm_disposable(adapter.session_id, CONFIRMATION)
            )
            _scheduled_request(server, lambda: client.declare_sync(snapshot.session_id, "no"))
            request = Command(str(uuid4()), snapshot.session_id, operation)
            result = _scheduled_request(server, lambda: client.execute(request))
            assert result.outcome == "applied"
            assert song.is_playing is (operation != "stop")
            assert song.current_song_time == (0 if operation == "restart" else 24)
            assert writes == [operation != "stop"]
            assert result.snapshot.capabilities["unresolved_request_id"] is None
        finally:
            client.close()
            server.close()
            server.thread.join(timeout=1)
