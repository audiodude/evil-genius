"""Authenticated local IPC; all waits and JSON work stay off Live's thread."""

import argparse
import hmac
import json
import logging
import os
import queue
import secrets
import socket
import stat
import struct
import threading
import time
import uuid
import zlib
from pathlib import Path

from .contracts import (
    PROTOCOL_VERSION,
    SUPPORTED_LIVE,
    Command,
    ExecutionResult,
    LiveSnapshot,
    from_wire,
    supported_live,
    to_wire,
)

MAX_FRAME = 1024 * 1024
REQUEST_TIMEOUT = 3.0
CONFIRMATION = "I saved my work and this is a disposable Live set"
_logger = logging.getLogger(__name__)


class BridgeError(RuntimeError):
    pass


def runtime_directory():
    return Path.home() / "Library" / "Caches" / "evil-genius"


def _private(path, directory=False):
    info = path.lstat()
    if info.st_uid != os.getuid() or stat.S_ISLNK(info.st_mode) or info.st_mode & 0o077:
        raise BridgeError("Bridge discovery path must be owned by this user and private")
    if directory and not stat.S_ISDIR(info.st_mode):
        raise BridgeError("Bridge runtime path is not a directory")


def _recv_exact(connection, count):
    chunks = bytearray()
    while len(chunks) < count:
        part = connection.recv(count - len(chunks))
        if not part:
            raise BridgeError("Bridge connection closed before acknowledgement")
        chunks.extend(part)
    return bytes(chunks)


def _receive(connection):
    size = struct.unpack("!I", _recv_exact(connection, 4))[0]
    if not 0 < size <= MAX_FRAME:
        raise BridgeError("Bridge frame exceeds bounded protocol")
    try:
        decoder = zlib.decompressobj()
        payload = decoder.decompress(_recv_exact(connection, size), MAX_FRAME + 1)
        if len(payload) > MAX_FRAME or decoder.unconsumed_tail:
            raise BridgeError("Decompressed bridge frame exceeds bounded protocol")
        if not decoder.eof or decoder.unused_data:
            raise BridgeError("Malformed bridge compression stream")
        return json.loads(
            payload,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Nonfinite JSON")),
        )
    except (zlib.error, ValueError, RecursionError) as error:
        raise BridgeError("Malformed compressed bridge JSON") from error


def _send(connection, value):
    payload = json.dumps(to_wire(value), allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(payload) > MAX_FRAME:
        raise BridgeError("Bridge response exceeds bounded protocol")
    # Live's embedded socket sends 8 KiB about every 200 ms. Compress repeated
    # inventory fields off the Live thread, without relaxing either size bound.
    packed = zlib.compress(payload, level=1)
    if len(packed) > MAX_FRAME:
        raise BridgeError("Compressed bridge frame exceeds bounded protocol")
    connection.sendall(struct.pack("!I", len(packed)) + packed)


def discover(directory=None):
    directory = Path(directory) if directory else runtime_directory()
    if not directory.exists():
        return []
    _private(directory, directory=True)
    endpoints = []
    for path in sorted(directory.glob("*.json")):
        _private(path)
        try:
            value = json.loads(path.read_text())
            if value.get("protocol") != PROTOCOL_VERSION:
                continue
            if not isinstance(value.get("pid"), int):
                continue
            try:
                os.kill(value["pid"], 0)
            except ProcessLookupError:
                continue
            if not isinstance(value.get("token"), str) or len(value["token"]) != 64:
                continue
            endpoint = directory / value["socket"]
            if endpoint.parent != directory or not endpoint.exists():
                continue
            _private(endpoint)
            value["endpoint"] = str(endpoint)
            endpoints.append(value)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return endpoints


class BridgeClient:
    def __init__(self, endpoint=None, instance_id=None, timeout=REQUEST_TIMEOUT, directory=None):
        self.client_id = str(uuid.uuid4())
        self.timeout = timeout
        self._endpoint = endpoint
        self._instance_id = instance_id
        self._directory = directory
        self._connection = None
        self._lock = threading.RLock()
        self._unknown = None
        self._closed = False

    def _select(self):
        choices = discover(self._directory)
        if self._endpoint is not None:
            choices = [item for item in choices if item["endpoint"] == str(self._endpoint)]
        if self._instance_id is not None:
            choices = [item for item in choices if item["instance_id"] == self._instance_id]
        choices = [
            item
            for item in choices
            if supported_live(item.get("live_version")) and item.get("variant") == "Suite"
        ]
        if len(choices) != 1:
            raise BridgeError(
                "No unique Suite "
                + SUPPORTED_LIVE
                + " bridge; launch the chosen instance, enable EvilGenius in an unused Control Surface slot, or select an instance explicitly"
            )
        self._connection = choices[0]

    def _rpc(self, operation, **arguments):
        if self._closed:
            raise BridgeError("Bridge client is closed")
        if self._connection is None:
            self._select()
        request = {
            "protocol": PROTOCOL_VERSION,
            "token": self._connection["token"],
            "client_id": self.client_id,
            "operation": operation,
            "arguments": to_wire(arguments),
        }
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(self.timeout)
                connection.connect(self._connection["endpoint"])
                _send(connection, request)
                response = _receive(connection)
            if not isinstance(response, dict) or response.get("protocol") != PROTOCOL_VERSION:
                raise BridgeError("Bridge protocol mismatch")
            if "error" in response:
                raise BridgeError(str(response["error"]))
            return from_wire(response["result"])
        except BridgeError:
            raise
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
            raise BridgeError(
                "Bridge communication failed; a sent mutation must be reconciled, never replayed"
            ) from error

    def _read_rpc(self, operation):
        try:
            return self._rpc(operation)
        except BridgeError:
            if self._unknown is not None or self._closed or self._connection is None:
                raise
            # Only read-only discovery may recover a dead endpoint. A possible
            # mutation always stays pinned to its original instance/journal.
            self._connection = None
            self.client_id = str(uuid.uuid4())
            return self._rpc(operation)

    def reconnect(self):
        with self._lock:
            if self._unknown is not None:
                raise BridgeError(
                    "Cannot reconnect while request " + self._unknown + " is unresolved"
                )
            if self._closed:
                raise BridgeError("Bridge client is closed")
            self._connection = None
            self.client_id = str(uuid.uuid4())
            return self.snapshot()

    def snapshot(self):
        with self._lock:
            result = self._read_rpc("snapshot")
            if not isinstance(result, LiveSnapshot):
                raise BridgeError("Bridge returned an invalid snapshot")
            return result

    def execute(self, command):
        if not isinstance(command, Command):
            raise BridgeError("execute requires a typed Command")
        with self._lock:
            if self._unknown is not None:
                raise BridgeError("Reconcile request " + self._unknown + " before another mutation")
            self._unknown = command.request_id
            try:
                result = self._rpc("execute", command=command)
                if (
                    not isinstance(result, ExecutionResult)
                    or result.request_id != command.request_id
                ):
                    raise BridgeError("Bridge returned an invalid execution result")
            except BridgeError:
                # Reconcile once by request ID. This is a read-only journal
                # operation, not a retry of the mutation, even if send failed.
                try:
                    return self.reconcile(command.request_id)
                except BridgeError:
                    raise BridgeError(
                        "Execution acknowledgement lost; unresolved request "
                        + command.request_id
                        + "; use reconcile, never resubmit"
                    ) from None
            if result.outcome != "unverified" or result.reconciled:
                self._unknown = None
            return result

    def reconcile(self, request_id):
        with self._lock:
            result = self._rpc("reconcile", request_id=request_id)
            if not isinstance(result, ExecutionResult) or result.request_id != request_id:
                raise BridgeError("Invalid reconciliation result")
            resolved = result.outcome != "unverified" or result.reconciled
            if resolved and self._unknown == request_id:
                self._unknown = None
            return result

    def probe(self):
        with self._lock:
            return self._read_rpc("probe")

    def confirm_disposable(self, session_id, confirmation):
        with self._lock:
            result = self._rpc(
                "confirm_disposable", session_id=session_id, confirmation=confirmation
            )
            if not isinstance(result, LiveSnapshot):
                raise BridgeError("Invalid disposable-set confirmation result")
            return result

    def declare_sync(self, session_id, declaration):
        with self._lock:
            if self._unknown is not None:
                raise BridgeError(
                    "Reconcile the outstanding request before changing sync declaration"
                )
            result = self._rpc("declare_sync", session_id=session_id, declaration=declaration)
            if not isinstance(result, LiveSnapshot) or result.session_id != session_id:
                raise BridgeError("Invalid synchronization declaration acknowledgement")
            return result

    def close(self):
        self._closed = True


class _Job:
    def __init__(self, request):
        self.request = request
        self.done = threading.Event()
        self.response = None
        self.received = time.monotonic()
        self.deadline = self.received + REQUEST_TIMEOUT


class BridgeServer:
    """Socket worker queues jobs; pump() alone touches the Live adapter."""

    def __init__(self, adapter, directory=None):
        self.adapter = adapter
        self.directory = Path(directory) if directory else runtime_directory()
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        _private(self.directory, directory=True)
        snapshot = adapter.snapshot()
        self.token = secrets.token_hex(32)
        self.socket_path = self.directory / (snapshot.instance_id[:16] + ".sock")
        self.discovery_path = self.directory / (snapshot.instance_id + ".json")
        self.jobs = queue.Queue(maxsize=8)
        self._settling_job = None
        self.stopped = threading.Event()
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.bind(str(self.socket_path))
        os.chmod(self.socket_path, 0o600)
        self.socket.listen(4)
        self.socket.settimeout(0.25)
        metadata = {
            "protocol": PROTOCOL_VERSION,
            "instance_id": snapshot.instance_id,
            "live_version": snapshot.live_version,
            "variant": snapshot.capabilities.get("variant"),
            "pid": os.getpid(),
            "socket": self.socket_path.name,
            "token": self.token,
        }
        descriptor = os.open(self.discovery_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            json.dump(metadata, stream)
        self.thread = threading.Thread(target=self._serve, name="EvilGeniusIPC", daemon=True)
        self.thread.start()

    def _serve(self):
        while not self.stopped.is_set():
            try:
                connection, _ = self.socket.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with connection:
                connection.settimeout(REQUEST_TIMEOUT)
                try:
                    request = _receive(connection)
                    if not isinstance(request, dict) or set(request) != {
                        "protocol",
                        "token",
                        "client_id",
                        "operation",
                        "arguments",
                    }:
                        raise BridgeError("Invalid request envelope")
                    token = request.get("token")
                    if not isinstance(token, str) or not hmac.compare_digest(token, self.token):
                        raise BridgeError("Authentication failed")
                    if request.get("protocol") != PROTOCOL_VERSION:
                        raise BridgeError("Protocol mismatch")
                    client_id = request.get("client_id")
                    if not isinstance(client_id, str) or not client_id or len(client_id) > 128:
                        raise BridgeError("Invalid client identity")
                    operation = request.get("operation")
                    allowed = {
                        "snapshot",
                        "execute",
                        "reconcile",
                        "probe",
                        "confirm_disposable",
                        "declare_sync",
                    }
                    if operation not in allowed:
                        raise BridgeError("Operation is outside the allowed bridge surface")
                    request["arguments"] = from_wire(request["arguments"])
                    job = _Job(request)
                    self.jobs.put_nowait(job)
                    if not job.done.wait(REQUEST_TIMEOUT):
                        raise BridgeError(
                            "Live scheduling deadline elapsed; reconcile any submitted request"
                        )
                    _send(connection, job.response)
                except (
                    BridgeError,
                    ValueError,
                    TypeError,
                    KeyError,
                    queue.Full,
                    OSError,
                    RecursionError,
                ) as error:
                    try:
                        _send(
                            connection,
                            {
                                "protocol": PROTOCOL_VERSION,
                                "error": "Bridge request rejected (" + type(error).__name__ + ")",
                            },
                        )
                    except (OSError, BridgeError):
                        pass

    def pump(self):
        """At most one bounded command per supported update_display callback."""
        settling = self._settling_job is not None
        if settling:
            job, self._settling_job = self._settling_job, None
        else:
            try:
                job = self.jobs.get_nowait()
            except queue.Empty:
                return
        try:
            request = job.request
            operation, arguments = request["operation"], request["arguments"]
            schemas = {
                "snapshot": set(),
                "probe": set(),
                "execute": {"command"},
                "reconcile": {"request_id"},
                "confirm_disposable": {"session_id", "confirmation"},
                "declare_sync": {"session_id", "declaration"},
            }
            if not isinstance(arguments, dict) or set(arguments) != schemas[operation]:
                raise BridgeError("Invalid operation arguments")
            # Dispatch names are a closed enum, never a caller-supplied path.
            methods = {
                "snapshot": self.adapter.snapshot,
                "probe": self.adapter.probe,
                "execute": self.adapter.execute,
                "reconcile": self.adapter.reconcile,
                "confirm_disposable": self.adapter.confirm_disposable,
                "declare_sync": self.adapter.declare_sync,
            }
            if settling:
                # Transport setters return before Live publishes is_playing.
                # Observe on the next callback; never replay or claim a partial
                # outcome settled merely because it is still pending.
                result = self.adapter.reconcile(
                    arguments["command"].request_id, resolve_partial=False
                )
            elif time.monotonic() > job.deadline:
                if operation == "execute":
                    result = self.adapter.cancel_unstarted(arguments["command"])
                else:
                    raise BridgeError("Request expired before Live execution")
            elif operation == "execute":
                result = methods[operation](
                    client_id=request["client_id"], observed_since=job.received, **arguments
                )
            elif operation in ("confirm_disposable", "declare_sync"):
                result = methods[operation](client_id=request["client_id"], **arguments)
            else:
                result = methods[operation](**arguments)
            if (
                not settling
                and operation == "execute"
                and result.operation in ("play", "stop", "restart")
                and result.outcome == "unverified"
                and not result.reconciled
            ):
                self._settling_job = job
                return
            job.response = {"protocol": PROTOCOL_VERSION, "result": result}
        except Exception as error:
            _logger.exception(
                "Live bridge dispatch failed; mutation outcomes require reconciliation"
            )
            job.response = {
                "protocol": PROTOCOL_VERSION,
                "error": "Live request failed (" + type(error).__name__ + ")",
            }
        finally:
            if self._settling_job is not job:
                job.done.set()

    def close(self):
        self.stopped.set()
        self.socket.close()
        # Do not wait on the networking thread inside Live's disconnect hook.
        self.discovery_path.unlink(missing_ok=True)
        self.socket_path.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read-only production Live adapter probe")
    parser.add_argument("--instance")
    args = parser.parse_args(argv)
    client = BridgeClient(instance_id=args.instance)
    try:
        print(json.dumps(to_wire(client.probe()), indent=2, allow_nan=False))
        return 0
    except BridgeError as error:
        print(str(error))
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
