# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from poe2brain.config import get_cache_dir
from poe2brain.pob.bridge import (
    DEFAULT_REQUEST_TIMEOUT_SECONDS,
    MAX_SUMMARY_CACHE_ENTRIES,
    MAX_UNDO_HISTORY,
    Pob2Bridge,
    Pob2BridgeError,
    SlotHistoryStore,
    SlotSummaryCache,
)

POB_AUTO_DAEMON_ENV_VAR: str = "POE2BRAIN_POB_AUTO_DAEMON"
DEFAULT_DAEMON_IDLE_SHUTDOWN_SECONDS: float = 300.0

_READ_ONLY_RPC_METHODS: frozenset[str] = frozenset(
    {
        "ping",
        "list_slots",
        "get_build_summary",
        "export_build_xml",
        "export_build_code",
        "export_ggg_build",
        "list_classes",
        "search_nodes",
        "list_valid_supports",
        "calc_breakdown",
        "diff_item",
        "diff_items_batch",
        "diff_passive_nodes",
        "rank_passive_notables",
        "slot_resistance_floors",
        "slot_stat_weights",
        "rank_radius_jewel_sockets",
        "search_passive_tree",
        "measure_budget_combination",
        "validate_config_keys",
        "get_weapon_set_cap",
        "snapshot_all_slots",
        "switch_slot",
        "simulate_what_if_fast",
        "ablate_slots_batch",
        "dewater_export_snapshot",
        "dewater_export_pair",
        "eval_xml_snapshots_batch",
    }
)


def default_daemon_socket_path() -> Path:
    cache_dir = get_cache_dir()
    if os.name == "nt" or not hasattr(socket, "AF_UNIX"):
        return cache_dir / "pob2_daemon.tcp.json"
    cand = cache_dir / "pob2_daemon.sock"
    # macOS caps AF_UNIX paths at 104 bytes; fall back to a deterministic /tmp path when long.
    if len(str(cand).encode("utf-8")) > 96 and Path("/tmp").is_dir():
        tag = hashlib.sha256(str(cache_dir).encode("utf-8")).hexdigest()[:12]
        return Path("/tmp") / f"p2b-{tag}.sock"
    return cand


def default_daemon_pid_path(socket_path: Path | None = None) -> Path:
    sock = socket_path or default_daemon_socket_path()
    return sock.with_suffix(".pid")


def _pid_is_alive(pid: int | None) -> bool:
    if pid is None or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def is_daemon_alive(socket_path: Path | None = None, *, timeout: float = 0.25) -> bool:
    sock_path = Path(socket_path) if socket_path is not None else default_daemon_socket_path()
    if not sock_path.exists():
        return False
    use_tcp = os.name == "nt" or not hasattr(socket, "AF_UNIX")
    try:
        if use_tcp:
            meta = json.loads(sock_path.read_text(encoding="utf-8"))
            host = str(meta.get("host") or "127.0.0.1")
            port = int(meta["port"])
            with socket.create_connection((host, port), timeout=timeout):
                return True
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(str(sock_path))
            return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def daemon_status(socket_path: Path | None = None) -> dict[str, Any]:
    sock = Path(socket_path) if socket_path is not None else default_daemon_socket_path()
    pid_path = default_daemon_pid_path(sock)
    pid: int | None = None
    if pid_path.is_file():
        try:
            pid = int(pid_path.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            pid = None
    running = is_daemon_alive(sock)
    return {
        "running": running,
        "socket_path": str(sock),
        "pid": pid,
        "pid_alive": _pid_is_alive(pid),
    }


def ensure_background_daemon(
    socket_path: Path | None = None,
    *,
    idle_timeout_seconds: float = DEFAULT_DAEMON_IDLE_SHUTDOWN_SECONDS,
    wait_seconds: float = 5.0,
) -> Path | None:
    sock = Path(socket_path) if socket_path is not None else default_daemon_socket_path()
    if is_daemon_alive(sock):
        return sock
    sock.parent.mkdir(parents=True, exist_ok=True)
    pid_path = default_daemon_pid_path(sock)
    cmd = [
        sys.executable,
        "-m",
        "poe2brain.pob.daemon",
        "--socket",
        str(sock),
        "--pid-file",
        str(pid_path),
        "--idle-timeout",
        str(idle_timeout_seconds),
    ]
    env = os.environ.copy()
    env.pop("POE2BRAIN_POB_SOCKET", None)
    env[POB_AUTO_DAEMON_ENV_VAR] = "0"
    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "env": env,
        "close_fds": True,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
        )
    else:
        popen_kwargs["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **popen_kwargs)
    except OSError:
        return None
    deadline = time.monotonic() + max(0.5, wait_seconds)
    while time.monotonic() < deadline:
        if is_daemon_alive(sock):
            return sock
        time.sleep(0.08)
    return sock if is_daemon_alive(sock) else None


def stop_background_daemon(socket_path: Path | None = None) -> dict[str, Any]:
    sock = Path(socket_path) if socket_path is not None else default_daemon_socket_path()
    pid_path = default_daemon_pid_path(sock)
    st = daemon_status(sock)
    pid = st["pid"]
    stopped = False
    if pid is not None and _pid_is_alive(pid):
        try:
            os.kill(pid, signal.SIGTERM)
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and _pid_is_alive(pid):
                time.sleep(0.05)
            stopped = not _pid_is_alive(pid)
        except OSError:
            stopped = False
    if not is_daemon_alive(sock):
        sock.unlink(missing_ok=True)
        pid_path.unlink(missing_ok=True)
    return {
        "stopped": stopped or (not is_daemon_alive(sock)),
        "was_running": st["running"],
        "pid": pid,
        "socket_path": str(sock),
    }


class Pob2SocketDaemon:
    """Thread-safe local JSON-RPC proxy sharing one warm LuaJIT Pob2Bridge.

    Uses AF_UNIX on POSIX and token-authenticated 127.0.0.1 TCP loopback
    (descriptor written to `socket_path`) on Windows.
    """

    def __init__(
        self,
        *,
        socket_path: Path | str | None = None,
        pob2_dir: Path | None = None,
        auto_bootstrap: bool = True,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
        lazy: bool = True,
        idle_shutdown_seconds: float | None = None,
    ) -> None:
        self._owns_temp_dir = socket_path is None
        if socket_path is None:
            base_tmp = "/tmp" if os.name != "nt" and Path("/tmp").is_dir() else None
            tmp_dir = Path(tempfile.mkdtemp(prefix="p2b_", dir=base_tmp))
            self._temp_dir: Path | None = tmp_dir
            self.socket_path = tmp_dir / ("pob.tcp.json" if os.name == "nt" else "pob.sock")
        else:
            self._temp_dir = None
            self.socket_path = Path(socket_path)

        self._use_tcp = os.name == "nt" or not hasattr(socket, "AF_UNIX")
        self._auth_token: str | None = None
        self._socket_identity: tuple[int, int] | None = None

        self._bridge = Pob2Bridge(
            pob2_dir=pob2_dir,
            auto_bootstrap=auto_bootstrap,
            request_timeout=request_timeout,
            use_daemon=False,
        )
        self._lazy = lazy
        self._idle_shutdown_seconds = idle_shutdown_seconds
        self._last_activity_ts = time.monotonic()
        self._stop_event = threading.Event()
        self._server_sock: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None
        self._client_threads: set[threading.Thread] = set()
        self._clients_lock = threading.Lock()
        self._history = SlotHistoryStore(max_depth=MAX_UNDO_HISTORY)
        self._summary_cache = SlotSummaryCache(maxsize=MAX_SUMMARY_CACHE_ENTRIES)
        _LIVE_DAEMONS.add(self)

    @property
    def bridge(self) -> Pob2Bridge:
        return self._bridge

    @property
    def is_running(self) -> bool:
        return self._server_sock is not None and not self._stop_event.is_set()

    def _publish_tcp_descriptor(self, port: int, token: str) -> None:
        fd, tmp_name = tempfile.mkstemp(dir=self.socket_path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                os.chmod(tmp_name, 0o600)
                json.dump(
                    {"transport": "tcp", "host": "127.0.0.1", "port": port, "token": token},
                    handle,
                )
            os.replace(tmp_name, self.socket_path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise

    def _capture_socket_identity(self) -> tuple[int, int] | None:
        try:
            st = os.lstat(self.socket_path)
        except OSError:
            return None
        return (st.st_dev, st.st_ino)

    def _unlink_owned_socket(self) -> None:
        identity = self._socket_identity
        token = self._auth_token
        self._socket_identity = None
        if identity is None:
            return
        try:
            st = os.lstat(self.socket_path)
        except OSError:
            return
        if (st.st_dev, st.st_ino) != identity:
            return
        if self._use_tcp and token is not None:
            try:
                parsed = json.loads(self.socket_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return
            if not isinstance(parsed, dict) or parsed.get("token") != token:
                return
        try:
            self.socket_path.unlink(missing_ok=True)
        except OSError:
            pass

    def start(self) -> Path:
        if self._server_sock is not None:
            return self.socket_path

        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        family = socket.AF_INET if self._use_tcp else socket.AF_UNIX
        token = None
        with ExitStack() as rollback:
            srv = socket.socket(family, socket.SOCK_STREAM)
            rollback.callback(srv.close)
            if self._use_tcp:
                srv.bind(("127.0.0.1", 0))
            else:
                self.socket_path.unlink(missing_ok=True)
                srv.bind(str(self.socket_path))
                self._socket_identity = self._capture_socket_identity()
                rollback.callback(self._unlink_owned_socket)
                self.socket_path.chmod(0o600)
            srv.listen(32)
            srv.settimeout(0.5)
            if self._use_tcp:
                token = secrets.token_hex(24)
                self._auth_token = token
                rollback.callback(setattr, self, "_auth_token", None)
                self._publish_tcp_descriptor(srv.getsockname()[1], token)
                self._socket_identity = self._capture_socket_identity()
                rollback.callback(self._unlink_owned_socket)
            if not self._lazy:
                self._bridge.ensure_started()
            rollback.pop_all()

        self._auth_token = token
        self._last_activity_ts = time.monotonic()
        self._stop_event.clear()
        self._server_sock = srv
        self._accept_thread = threading.Thread(
            target=self._accept_loop,
            name="poe2brain-pob-daemon",
            daemon=True,
        )
        self._accept_thread.start()
        return self.socket_path

    def _accept_loop(self) -> None:
        assert self._server_sock is not None
        while not self._stop_event.is_set():
            try:
                conn, _ = self._server_sock.accept()
            except TimeoutError:
                if (
                    self._idle_shutdown_seconds is not None
                    and self._idle_shutdown_seconds > 0
                    and (time.monotonic() - self._last_activity_ts) >= self._idle_shutdown_seconds
                ):
                    with self._clients_lock:
                        has_clients = bool(self._client_threads)
                    if not has_clients:
                        self._stop_event.set()
                        break
                continue
            except OSError:
                break
            self._last_activity_ts = time.monotonic()
            t = threading.Thread(
                target=self._handle_client,
                args=(conn,),
                name="poe2brain-pob-client",
                daemon=True,
            )
            with self._clients_lock:
                self._client_threads.add(t)
            t.start()

    def _handle_client(self, conn: socket.socket) -> None:
        try:
            with conn:
                rfile = conn.makefile("r", encoding="utf-8", errors="replace")
                try:
                    if self._auth_token is not None:
                        auth_line = rfile.readline()
                        if not auth_line:
                            return
                        try:
                            auth_obj = json.loads(auth_line)
                        except json.JSONDecodeError:
                            return
                        if (
                            not isinstance(auth_obj, dict)
                            or auth_obj.get("auth") != self._auth_token
                        ):
                            return
                    for raw_line in rfile:
                        if self._stop_event.is_set():
                            break
                        line = raw_line.strip()
                        if not line:
                            continue
                        resp = self._dispatch_line(line)
                        payload = (json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8")
                        conn.sendall(payload)
                finally:
                    try:
                        rfile.close()
                    except OSError:
                        pass
        except OSError:
            pass
        finally:
            cur = threading.current_thread()
            with self._clients_lock:
                self._client_threads.discard(cur)

    def _dispatch_line(self, line: str) -> dict[str, Any]:
        self._last_activity_ts = time.monotonic()
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            return {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }

        if not isinstance(req, dict):
            return {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid Request"},
            }

        req_id = req.get("id")
        method = req.get("method")
        params = req.get("params")

        if not isinstance(method, str) or not method:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method!r}"},
            }

        if method == "shutdown":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {
                    "code": -32601,
                    "message": "Remote shutdown is disabled on shared daemon",
                },
            }

        call_params = params if isinstance(params, dict) else {}

        try:
            if method == "history_push":
                result = self._handle_history_push(call_params)
            elif method == "history_undo":
                result = self._handle_history_undo(call_params)
            elif method == "history_redo":
                result = self._handle_history_redo(call_params)
            elif method == "history_status":
                slot_name = str(call_params.get("slot") or "main")
                result = {"slot": slot_name, **self._history.status(slot_name)}
            elif method == "summary_cache_stats":
                result = self._summary_cache.stats()
            else:
                result = self._call_bridge_with_cache(method, call_params)
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Pob2BridgeError as exc:
            err_obj: dict[str, Any] = {"message": str(exc)}
            if exc.code is not None:
                err_obj["code"] = exc.code
            return {"jsonrpc": "2.0", "id": req_id, "error": err_obj}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            }

    def _call_bridge_with_cache(self, method: str, call_params: dict[str, Any]) -> Any:
        if method == "get_build_summary":
            slot_name = str(call_params.get("slot") or "main")
            epoch = self._bridge.state_epoch
            cached = self._summary_cache.get(slot_name, call_params, epoch=epoch)
            if cached is not None:
                return cached
            gen = self._summary_cache.slot_generation(slot_name, epoch=epoch)
            result = self._bridge.call(method, call_params)
            if isinstance(result, dict):
                self._summary_cache.put(
                    slot_name,
                    call_params,
                    result,
                    epoch=self._bridge.state_epoch,
                    expected_gen=gen,
                )
            return result

        if method == "slot_sync_tag":
            slot_name = str(call_params.get("slot") or "main")
            set_tag = call_params.get("setTag")
            result = self._bridge.call(method, call_params)
            if isinstance(result, dict):
                if not result.get("exists"):
                    self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
                else:
                    raw_tag = result.get("syncTag")
                    if isinstance(raw_tag, str) and raw_tag:
                        self._summary_cache.bind_slot_tag(
                            slot_name,
                            raw_tag,
                            rekey_existing=bool(set_tag),
                        )
            return result

        if method == "load_build_xml":
            slot_name = str(call_params.get("slot") or "main")
            self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            result = self._bridge.call(method, call_params)
            explicit_tag = call_params.get("syncTag")
            if isinstance(explicit_tag, str) and explicit_tag:
                xml_tag = explicit_tag
            else:
                raw_xml = str(call_params.get("xml") or "")
                xml_tag = hashlib.sha256(raw_xml.encode("utf-8")).hexdigest()
            self._summary_cache.invalidate_slot(slot_name, new_tag=xml_tag)
            return result

        if method in ("clone_slot", "copy_main_skill_from_slot"):
            target_slot = str(call_params.get("target") or "main")
            self._summary_cache.invalidate_slot(target_slot, clear_tag=True)
            result = self._bridge.call(method, call_params)
            self._summary_cache.invalidate_slot(target_slot, clear_tag=True)
            return result

        if method == "delete_slot":
            slot_name = str(call_params.get("slot") or "")
            if slot_name:
                self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            result = self._bridge.call(method, call_params)
            if slot_name:
                self._history.clear_slot(slot_name)
                self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            return result

        if method == "audit_build":
            is_mutating = bool(call_params.get("apply"))
            slot_name = str(call_params.get("slot") or "main")
            if is_mutating:
                self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            result = self._bridge.call(method, call_params)
            if is_mutating:
                self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            return result

        if method == "restore_all_slots":
            self._summary_cache.clear_all()
            result = self._bridge.call(method, call_params)
            self._summary_cache.clear_all()
            return result

        if method == "call_batch":
            sub_calls = call_params.get("calls")
            has_mutation = True
            if isinstance(sub_calls, list):
                has_mutation = any(
                    not isinstance(c, dict)
                    or str(c.get("method") or "") not in _READ_ONLY_RPC_METHODS
                    for c in sub_calls
                )
            if has_mutation:
                self._summary_cache.clear_all()
            result = self._bridge.call(method, call_params)
            if has_mutation:
                self._summary_cache.clear_all()
            return result

        if method in _READ_ONLY_RPC_METHODS:
            return self._bridge.call(method, call_params)

        slot_name = str(call_params.get("slot") or "main")
        self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
        result = self._bridge.call(method, call_params)
        self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
        return result

    def _handle_history_push(self, params: dict[str, Any]) -> dict[str, Any]:
        slot_name = str(params.get("slot") or "main")
        xml_text = params.get("xml")
        if not isinstance(xml_text, str) or not xml_text:
            exported = self._bridge.call("export_build_xml", {"slot": slot_name})
            xml_text = str(exported.get("xml") or "")
        u_depth, r_depth = self._history.push(slot_name, xml_text)
        return {
            "ok": True,
            "slot": slot_name,
            "undoDepth": u_depth,
            "redoDepth": r_depth,
            "maxDepth": self._history.max_depth,
        }

    def _handle_history_undo(self, params: dict[str, Any]) -> dict[str, Any]:
        slot_name = str(params.get("slot") or "main")
        if not self._history.has_undo(slot_name):
            self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            res = dict(self._bridge.call("undo", {"slot": slot_name}))
            self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            res.setdefault("ok", True)
            res["action"] = "undo"
            res["maxDepth"] = self._history.max_depth
            return res
        cur_xml = str(self._bridge.call("export_build_xml", {"slot": slot_name}).get("xml") or "")
        popped = self._history.pop_undo(slot_name, cur_xml)
        if popped is None:
            raise Pob2BridgeError(f"Nothing to undo in slot '{slot_name}'")
        prev_xml, u_depth, r_depth = popped
        self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
        try:
            loaded = dict(
                self._bridge.call(
                    "load_build_xml",
                    {"slot": slot_name, "xml": prev_xml, "name": slot_name},
                )
            )
        except Exception:
            self._history.pop_redo(slot_name, prev_xml)
            raise
        self._summary_cache.invalidate_slot(
            slot_name,
            new_tag=hashlib.sha256(prev_xml.encode("utf-8")).hexdigest(),
        )
        loaded.update(
            {
                "ok": True,
                "slot": slot_name,
                "action": "undo",
                "undoDepth": u_depth,
                "redoDepth": r_depth,
                "maxDepth": self._history.max_depth,
            }
        )
        return loaded

    def _handle_history_redo(self, params: dict[str, Any]) -> dict[str, Any]:
        slot_name = str(params.get("slot") or "main")
        if not self._history.has_redo(slot_name):
            self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            res = dict(self._bridge.call("redo", {"slot": slot_name}))
            self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
            res.setdefault("ok", True)
            res["action"] = "redo"
            res["maxDepth"] = self._history.max_depth
            return res
        cur_xml = str(self._bridge.call("export_build_xml", {"slot": slot_name}).get("xml") or "")
        popped = self._history.pop_redo(slot_name, cur_xml)
        if popped is None:
            raise Pob2BridgeError(f"Nothing to redo in slot '{slot_name}'")
        next_xml, u_depth, r_depth = popped
        self._summary_cache.invalidate_slot(slot_name, clear_tag=True)
        try:
            loaded = dict(
                self._bridge.call(
                    "load_build_xml",
                    {"slot": slot_name, "xml": next_xml, "name": slot_name},
                )
            )
        except Exception:
            self._history.pop_undo(slot_name, next_xml)
            raise
        self._summary_cache.invalidate_slot(
            slot_name,
            new_tag=hashlib.sha256(next_xml.encode("utf-8")).hexdigest(),
        )
        loaded.update(
            {
                "ok": True,
                "slot": slot_name,
                "action": "redo",
                "undoDepth": u_depth,
                "redoDepth": r_depth,
                "maxDepth": self._history.max_depth,
            }
        )
        return loaded

    def close(self) -> None:
        self._stop_event.set()
        srv = self._server_sock
        self._server_sock = None
        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass
        if self._accept_thread is not None:
            self._accept_thread.join(timeout=2.0)
            self._accept_thread = None

        self._bridge.close()
        self._summary_cache.clear_all()

        if srv is not None:
            self._unlink_owned_socket()
        self._auth_token = None
        if self._owns_temp_dir and self._temp_dir is not None and self._temp_dir.exists():
            shutil.rmtree(self._temp_dir, ignore_errors=True)
            self._temp_dir = None

    def __enter__(self) -> Pob2SocketDaemon:
        self.start()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass


_LIVE_DAEMONS: weakref.WeakSet[Pob2SocketDaemon] = weakref.WeakSet()


def _close_live_daemons() -> None:
    for daemon in list(_LIVE_DAEMONS):
        try:
            daemon.close()
        except Exception:
            pass


atexit.register(_close_live_daemons)


def main() -> None:
    parser = argparse.ArgumentParser(description="poe2brain headless PoB2 warm socket daemon")
    parser.add_argument("--socket", type=Path, default=default_daemon_socket_path())
    parser.add_argument("--pid-file", type=Path, default=None)
    parser.add_argument(
        "--idle-timeout", type=float, default=DEFAULT_DAEMON_IDLE_SHUTDOWN_SECONDS
    )
    parser.add_argument("--lazy", action="store_true")
    args = parser.parse_args()

    pid_file = args.pid_file or default_daemon_pid_path(args.socket)
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    daemon = Pob2SocketDaemon(
        socket_path=args.socket,
        lazy=args.lazy,
        idle_shutdown_seconds=args.idle_timeout,
    )

    def _handle_signal(signum: int, _frame: Any) -> None:
        daemon._stop_event.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    daemon.start()
    try:
        pid_file.write_text(f"{os.getpid()}\n", encoding="utf-8")
        while not daemon._stop_event.is_set():
            daemon._stop_event.wait(timeout=0.5)
    finally:
        daemon.close()
        pid_file.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
