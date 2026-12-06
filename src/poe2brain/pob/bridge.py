# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import atexit
import json
import os
import queue
import selectors
import signal
import socket
import subprocess
import sys
import threading
import time
import weakref
import zlib
from collections import OrderedDict, deque
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO

from poe2brain.config import (
    REPO_ROOT,
    Pob2RuntimePaths,
    get_cache_dir,
    get_pob2_dir,
    get_pob2_paths,
)

BRIDGE_LUA_PATH: Path = Path(__file__).resolve().parent / "lua" / "pob2_bridge.lua"
BOOTSTRAP_SCRIPT_PATH: Path = REPO_ROOT / "scripts" / "bootstrap_pob2.sh"
POB_SOCKET_ENV_VAR: str = "POE2BRAIN_POB_SOCKET"
POB_IDLE_TIMEOUT_ENV_VAR: str = "POE2BRAIN_POB_IDLE_TIMEOUT"
DEFAULT_IDLE_TIMEOUT_SECONDS: float = 60.0
DEFAULT_REQUEST_TIMEOUT_SECONDS: float = 300.0 if os.name == "nt" else 120.0
MAX_UNDO_HISTORY: int = 30
MAX_SUMMARY_CACHE_ENTRIES: int = 8


class SlotSummaryCache:
    """Thread-safe LRU cache for read-only `get_build_summary` keyed by `(slot, xml_sha256)`.

    Strictly invalidated whenever any mutating RPC touches a slot (or the bridge restarts).
    Scratch slots (`__*`) are never cached so temporary sandboxes cannot evict user slots.
    """

    def __init__(self, maxsize: int = MAX_SUMMARY_CACHE_ENTRIES) -> None:
        self.maxsize = max(1, int(maxsize))
        self._lock = threading.RLock()
        self._entries: OrderedDict[
            tuple[str, str, bool, bool, tuple[str, ...] | None], dict[str, Any]
        ] = OrderedDict()
        self._slot_tags: dict[str, str] = {}
        self._slot_gen: dict[str, int] = {}
        self._clear_seq: int = 0
        self._epoch: int = 0
        self.hits: int = 0
        self.misses: int = 0

    def _sync_epoch_locked(self, epoch: int) -> None:
        if epoch != self._epoch:
            self._entries.clear()
            self._slot_tags.clear()
            self._slot_gen.clear()
            self._clear_seq += 1
            self._epoch = epoch

    @staticmethod
    def _variant_key(params: Mapping[str, Any]) -> tuple[bool, bool, tuple[str, ...] | None]:
        include_raw = params.get("includeItemRaw") is True
        include_swap = params.get("includeWeaponSwap") is True
        raw_fields = params.get("fields")
        fields_key = tuple(str(f) for f in raw_fields) if isinstance(raw_fields, list) else None
        return include_raw, include_swap, fields_key

    def _xml_key_locked(self, slot: str) -> str:
        tag = self._slot_tags.get(slot)
        if tag:
            return tag
        return f"gen:{self._clear_seq}:{self._slot_gen.get(slot, 0)}"

    def slot_generation(self, slot: str, *, epoch: int = 0) -> tuple[int, int]:
        with self._lock:
            self._sync_epoch_locked(epoch)
            return self._clear_seq, self._slot_gen.get(slot, 0)

    def get(
        self,
        slot: str,
        params: Mapping[str, Any],
        *,
        epoch: int = 0,
    ) -> dict[str, Any] | None:
        if slot.startswith("__"):
            return None
        with self._lock:
            self._sync_epoch_locked(epoch)
            key = (slot, self._xml_key_locked(slot), *self._variant_key(params))
            cached = self._entries.get(key)
            if cached is not None:
                self._entries.move_to_end(key)
                self.hits += 1
                return cached
            self.misses += 1
            return None

    def put(
        self,
        slot: str,
        params: Mapping[str, Any],
        summary: dict[str, Any],
        *,
        epoch: int = 0,
        expected_gen: tuple[int, int] | None = None,
    ) -> None:
        if slot.startswith("__"):
            return
        with self._lock:
            self._sync_epoch_locked(epoch)
            if expected_gen is not None and (
                self._clear_seq,
                self._slot_gen.get(slot, 0),
            ) != expected_gen:
                return
            key = (slot, self._xml_key_locked(slot), *self._variant_key(params))
            self._entries[key] = summary
            self._entries.move_to_end(key)
            while len(self._entries) > self.maxsize:
                self._entries.popitem(last=False)

    def invalidate_slot(
        self,
        slot: str,
        *,
        new_tag: str | None = None,
        clear_tag: bool = True,
    ) -> None:
        with self._lock:
            self._slot_gen[slot] = self._slot_gen.get(slot, 0) + 1
            stale_keys = [k for k in self._entries if k[0] == slot]
            for k in stale_keys:
                del self._entries[k]
            if new_tag is not None:
                self._slot_tags[slot] = new_tag
            elif clear_tag:
                self._slot_tags.pop(slot, None)

    def bind_slot_tag(
        self,
        slot: str,
        tag: str,
        *,
        rekey_existing: bool = False,
    ) -> None:
        if slot.startswith("__") or not tag:
            return
        with self._lock:
            old_tag = self._slot_tags.get(slot)
            if old_tag == tag:
                return
            if rekey_existing:
                rebuilt: OrderedDict[
                    tuple[str, str, bool, bool, tuple[str, ...] | None], dict[str, Any]
                ] = OrderedDict()
                for k, v in self._entries.items():
                    if k[0] == slot:
                        rebuilt[(slot, tag, k[2], k[3], k[4])] = v
                    else:
                        rebuilt[k] = v
                self._entries = rebuilt
            else:
                stale_keys = [k for k in self._entries if k[0] == slot]
                for k in stale_keys:
                    del self._entries[k]
            self._slot_tags[slot] = tag

    def clear_all(self) -> None:
        with self._lock:
            self._entries.clear()
            self._slot_tags.clear()
            self._slot_gen.clear()
            self._clear_seq += 1

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "entries": len(self._entries),
                "maxsize": self.maxsize,
                "hits": self.hits,
                "misses": self.misses,
                "slots": list(dict.fromkeys(k[0] for k in self._entries)),
            }


class SlotHistoryStore:
    """Thread-safe per-slot zlib-compressed XML undo/redo stack (up to `max_depth` steps)."""

    def __init__(self, max_depth: int = MAX_UNDO_HISTORY) -> None:
        self.max_depth = max(1, int(max_depth))
        self._lock = threading.RLock()
        self._undo: dict[str, list[bytes]] = {}
        self._redo: dict[str, list[bytes]] = {}

    def push(self, slot: str, xml_text: str) -> tuple[int, int]:
        compressed = zlib.compress(xml_text.encode("utf-8"), level=6)
        with self._lock:
            u_stack = self._undo.setdefault(slot, [])
            u_stack.append(compressed)
            if len(u_stack) > self.max_depth:
                del u_stack[: len(u_stack) - self.max_depth]
            self._redo[slot] = []
            return len(u_stack), 0

    def peek_undo(self, slot: str) -> str | None:
        with self._lock:
            u_stack = self._undo.get(slot)
            if not u_stack:
                return None
            return zlib.decompress(u_stack[-1]).decode("utf-8")

    def pop_undo(self, slot: str, current_xml: str) -> tuple[str, int, int] | None:
        cur_z = zlib.compress(current_xml.encode("utf-8"), level=6)
        with self._lock:
            u_stack = self._undo.get(slot)
            if not u_stack:
                return None
            prev_z = u_stack.pop()
            r_stack = self._redo.setdefault(slot, [])
            r_stack.append(cur_z)
            if len(r_stack) > self.max_depth:
                del r_stack[: len(r_stack) - self.max_depth]
            return zlib.decompress(prev_z).decode("utf-8"), len(u_stack), len(r_stack)

    def pop_redo(self, slot: str, current_xml: str) -> tuple[str, int, int] | None:
        cur_z = zlib.compress(current_xml.encode("utf-8"), level=6)
        with self._lock:
            r_stack = self._redo.get(slot)
            if not r_stack:
                return None
            next_z = r_stack.pop()
            u_stack = self._undo.setdefault(slot, [])
            u_stack.append(cur_z)
            if len(u_stack) > self.max_depth:
                del u_stack[: len(u_stack) - self.max_depth]
            return zlib.decompress(next_z).decode("utf-8"), len(u_stack), len(r_stack)

    def has_undo(self, slot: str) -> bool:
        with self._lock:
            return bool(self._undo.get(slot))

    def has_redo(self, slot: str) -> bool:
        with self._lock:
            return bool(self._redo.get(slot))

    def status(self, slot: str) -> dict[str, int]:
        with self._lock:
            return {
                "undoDepth": len(self._undo.get(slot, ())),
                "redoDepth": len(self._redo.get(slot, ())),
                "maxDepth": self.max_depth,
            }

    def clear_slot(self, slot: str) -> None:
        with self._lock:
            self._undo.pop(slot, None)
            self._redo.pop(slot, None)

    def clear_all(self) -> None:
        with self._lock:
            self._undo.clear()
            self._redo.clear()


class Pob2BridgeError(RuntimeError):
    """Raised when the headless PathOfBuilding-PoE2 LuaJIT bridge fails."""

    def __init__(
        self,
        message: str,
        *,
        code: int | None = None,
        timed_out: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.timed_out = timed_out


def _reap_popen(proc: subprocess.Popen[str]) -> None:
    """Unconditionally close stdio pipes and hard-SIGKILL + reap a LuaJIT subprocess."""
    if proc.stdin is not None:
        try:
            proc.stdin.close()
        except (OSError, ValueError):
            pass
    if proc.poll() is None:
        if os.name != "nt":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait(timeout=2.0)
        except Exception:
            pass
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            try:
                stream.close()
            except (OSError, ValueError):
                pass


def _idle_watchdog_entry(
    bridge_ref: weakref.ReferenceType[Pob2Bridge],
    proc: subprocess.Popen[str],
) -> None:
    while True:
        bridge = bridge_ref()
        if bridge is None or proc.poll() is not None:
            return
        timeout = bridge.idle_timeout_seconds
        if timeout <= 0:
            return
        poll_step = min(0.25, max(0.05, timeout / 4.0))
        bridge._idle_wake_event.wait(timeout=poll_step)

        bridge = bridge_ref()
        if bridge is None or proc.poll() is not None:
            return
        if not bridge._lock.acquire(blocking=False):
            continue
        try:
            if bridge._proc is not proc or proc.poll() is not None:
                return
            eff_timeout = bridge.idle_timeout_seconds
            if eff_timeout <= 0:
                return
            if (
                bridge._active_calls == 0
                and (time.monotonic() - bridge._last_activity_ts) >= eff_timeout
                and bridge._hibernate_locked()
            ):
                return
        finally:
            bridge._lock.release()


class Pob2Bridge:
    """Thread-safe JSON-RPC 2.0 client for PathOfBuilding-PoE2 (stdio or Unix socket)."""

    _default_target: tuple[Path | None, Path, bool, Path] | None = None

    def __init__(
        self,
        *,
        pob2_dir: Path | None = None,
        bridge_lua_path: Path | None = None,
        auto_bootstrap: bool = True,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
        bootstrap_timeout: float = 180.0,
        idle_timeout_seconds: float | None = None,
        socket_path: Path | str | None = None,
        use_daemon: bool = True,
    ) -> None:
        self._explicit_pob2_dir = pob2_dir
        self.bridge_lua_path = bridge_lua_path or BRIDGE_LUA_PATH
        self.auto_bootstrap = auto_bootstrap
        self.request_timeout = request_timeout
        self.bootstrap_timeout = bootstrap_timeout
        self._explicit_idle_timeout = idle_timeout_seconds
        self._explicit_socket_path = Path(socket_path) if socket_path is not None else None
        self._auto_daemon_checked = False
        self._auto_daemon_path: Path | None = None
        self.use_daemon = use_daemon
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[str] | None = None
        self._proc_finalizer: weakref.finalize[Any, subprocess.Popen[str]] | None = None
        self._sock: socket.socket | None = None
        self._sock_rfile: TextIO | None = None
        self._next_id = 0
        self._hibernated_snapshot: dict[str, Any] | None = None
        self._snapshot_response_pending = False
        self._win_read_queue: queue.Queue[tuple[str | None, BaseException | None]] | None = None
        self._stderr_lock = threading.Lock()
        self._stderr_tail: deque[str] = deque(maxlen=64)
        self._last_activity_ts = time.monotonic()
        self._active_calls = 0
        self._state_epoch = 0
        self._idle_wake_event = threading.Event()
        self._idle_thread: threading.Thread | None = None
        self._local_history = SlotHistoryStore(max_depth=MAX_UNDO_HISTORY)
        _LIVE_BRIDGES.add(self)

    @property
    def paths(self) -> Pob2RuntimePaths:
        return get_pob2_paths(self._explicit_pob2_dir)

    @property
    def idle_timeout_seconds(self) -> float:
        if self._explicit_idle_timeout is not None:
            return float(self._explicit_idle_timeout)
        raw = os.environ.get(POB_IDLE_TIMEOUT_ENV_VAR, "").strip()
        if raw:
            try:
                return float(raw)
            except ValueError:
                return DEFAULT_IDLE_TIMEOUT_SECONDS
        return DEFAULT_IDLE_TIMEOUT_SECONDS

    @property
    def socket_path(self) -> Path | None:
        if not self.use_daemon:
            return None
        if self._explicit_socket_path is not None:
            return self._explicit_socket_path
        if self._explicit_pob2_dir is not None:
            if self._explicit_pob2_dir.expanduser().resolve() != get_pob2_dir().resolve():
                return None
        env_sock = os.environ.get(POB_SOCKET_ENV_VAR, "").strip()
        if env_sock:
            return Path(env_sock)
        auto = os.environ.get("POE2BRAIN_POB_AUTO_DAEMON", "").strip().lower()
        if auto in ("1", "true", "yes") and "PYTEST_CURRENT_TEST" not in os.environ:
            if not self._auto_daemon_checked:
                self._auto_daemon_checked = True
                from poe2brain.pob.daemon import ensure_background_daemon

                self._auto_daemon_path = ensure_background_daemon()
            return self._auto_daemon_path
        return None

    @property
    def is_running(self) -> bool:
        with self._lock:
            if self._sock is not None:
                return True
            return self._proc is not None and self._proc.poll() is None

    @property
    def is_hibernated(self) -> bool:
        with self._lock:
            return self._hibernated_snapshot is not None and not self.is_running

    @property
    def state_epoch(self) -> int:
        return self._state_epoch

    def __enter__(self) -> Pob2Bridge:
        self.ensure_started()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self._close_sock_locked()
            self._kill_locked(preserve_snapshot=False)
        except Exception:
            pass

    def ensure_runtime_ready(self) -> Pob2RuntimePaths:
        paths = self.paths
        if paths.is_ready:
            return paths
        if not self.auto_bootstrap:
            raise Pob2BridgeError(
                f"Headless PoB2 runtime is not ready at {paths.root_dir}. "
                "Run 'poe2 bootstrap pob2' first."
            )
        try:
            from poe2brain.pob.bootstrap import bootstrap_pob2_runtime

            return bootstrap_pob2_runtime(
                pob2_dir=self._explicit_pob2_dir,
                timeout=self.bootstrap_timeout,
            )
        except Exception as exc:
            raise Pob2BridgeError(f"Failed to bootstrap headless PoB2 runtime: {exc}") from exc

    def _start_idle_watchdog_locked(self, proc: subprocess.Popen[str]) -> None:
        if self.idle_timeout_seconds <= 0:
            return
        self._idle_wake_event.clear()
        thread = threading.Thread(
            target=_idle_watchdog_entry,
            args=(weakref.ref(self), proc),
            name="poe2brain-pob-idle-watchdog",
            daemon=True,
        )
        self._idle_thread = thread
        thread.start()

    def ensure_started(self) -> None:
        with self._lock:
            if self._sock is not None:
                return
            if self._proc is not None and self._proc.poll() is None:
                return

            sock_path = self.socket_path
            if sock_path is not None:
                tcp_desc: dict[str, Any] | None = None
                if sock_path.is_file():
                    try:
                        raw = sock_path.read_text(encoding="utf-8").strip()
                        if raw.startswith("{"):
                            parsed = json.loads(raw)
                            if isinstance(parsed, dict) and parsed.get("transport") == "tcp":
                                tcp_desc = parsed
                    except (OSError, json.JSONDecodeError):
                        tcp_desc = None

                if tcp_desc is not None:
                    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    try:
                        sock.settimeout(self.request_timeout)
                        sock.connect((str(tcp_desc["host"]), int(tcp_desc["port"])))
                        auth_frame = json.dumps({"auth": str(tcp_desc["token"])}) + "\n"
                        sock.sendall(auth_frame.encode("utf-8"))
                        self._sock = sock
                        self._sock_rfile = sock.makefile("r", encoding="utf-8")
                        self._last_activity_ts = time.monotonic()
                        return
                    except OSError as exc:
                        sock.close()
                        raise Pob2BridgeError(
                            f"Failed to connect to PoB2 TCP daemon {sock_path}: {exc}"
                        ) from exc

                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    sock.settimeout(self.request_timeout)
                    sock.connect(str(sock_path))
                    self._sock = sock
                    self._sock_rfile = sock.makefile("r", encoding="utf-8")
                    self._last_activity_ts = time.monotonic()
                    return
                except OSError as exc:
                    sock.close()
                    raise Pob2BridgeError(
                        f"Failed to connect to PoB2 daemon socket {sock_path}: {exc}"
                    ) from exc

            saved_snap = self._hibernated_snapshot
            self._kill_locked(preserve_snapshot=saved_snap is not None)
            paths = self.ensure_runtime_ready()
            if not self.bridge_lua_path.is_file():
                raise Pob2BridgeError(f"Missing pob2_bridge.lua at {self.bridge_lua_path}")

            env = os.environ.copy()
            existing_cpath = env.get("LUA_CPATH", "")
            if os.name == "nt":
                env["LUA_CPATH"] = (
                    f"{paths.runtime_dir}\\?.dll;{paths.bin_dir}\\?.dll;{existing_cpath};;"
                )
                env["POB2_RUNTIME_DIR"] = str(paths.runtime_dir)
                env["POE2BRAIN_PARENT_PID"] = str(os.getpid())
                env["PYTHONUTF8"] = "1"
            else:
                env["LUA_CPATH"] = f"{paths.bin_dir}/?.so;{existing_cpath};;"
            env["POB2_SRC_DIR"] = str(paths.src_dir)

            cmd = (
                [sys.executable, "-m", "poe2brain.pob.win_luajit", str(self.bridge_lua_path)]
                if paths.uses_windows_dll_host
                else [str(paths.luajit_bin), str(self.bridge_lua_path)]
            )
            popen_kwargs: dict[str, Any] = {
                "cwd": str(paths.src_dir),
                "stdin": subprocess.PIPE,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": True,
                "encoding": "utf-8",
                "bufsize": 1,
                "env": env,
                "start_new_session": (os.name != "nt"),
            }
            if os.name == "nt":
                popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(cmd, **popen_kwargs)
            self._proc = proc
            self._proc_finalizer = weakref.finalize(self, _reap_popen, proc)
            stderr_buf: deque[str] = deque(maxlen=64)
            stderr_lock = self._stderr_lock
            with stderr_lock:
                self._stderr_tail = stderr_buf

            def _drain_stderr() -> None:
                stream = proc.stderr
                if stream is None:
                    return
                try:
                    for err_line in stream:
                        with stderr_lock:
                            stderr_buf.append(err_line)
                except (OSError, ValueError):
                    pass

            threading.Thread(
                target=_drain_stderr, name="poe2brain-stderr-drain", daemon=True
            ).start()
            self._last_activity_ts = time.monotonic()

            if saved_snap is not None:
                self._hibernated_snapshot = None
                try:
                    self._send_and_recv_locked(
                        "restore_all_slots",
                        saved_snap,
                        timeout=self.request_timeout,
                    )
                except Exception:
                    self._hibernated_snapshot = saved_snap
                    self._kill_locked(preserve_snapshot=True)
                    raise

            self._last_activity_ts = time.monotonic()
            self._start_idle_watchdog_locked(proc)

    def hibernate(self) -> bool:
        """Terminate the idle LuaJIT child after saving all build slots in memory."""
        with self._lock:
            return self._hibernate_locked()

    def _hibernate_locked(self) -> bool:
        proc = self._proc
        if self._sock is not None or proc is None:
            return False
        if proc.poll() is None:
            try:
                snap = self._send_and_recv_locked("snapshot_all_slots", {}, timeout=5.0)
            except Exception:
                snap = None
            if (
                isinstance(snap, Mapping)
                and isinstance(slots := snap.get("slots"), Mapping)
                and all(
                    isinstance(entry, Mapping) and isinstance(xml := entry.get("xml"), str) and xml
                    for entry in slots.values()
                )
            ):
                self._hibernated_snapshot = dict(snap)
            elif proc.poll() is None:
                self._last_activity_ts = time.monotonic()
                return False
        self._kill_locked(preserve_snapshot=self._hibernated_snapshot is not None)
        return self._hibernated_snapshot is not None

    def restart(self) -> dict[str, Any]:
        with self._lock:
            self._hibernated_snapshot = None
            if self.socket_path is not None:
                self._close_sock_locked()
                self._state_epoch += 1
                self.ensure_started()
                return self.ping()
            self._kill_locked(preserve_snapshot=False)
            self.ensure_started()
            return self.ping()

    def close(self) -> None:
        with self._lock:
            self._hibernated_snapshot = None
            self._close_sock_locked()
            self._kill_locked(preserve_snapshot=False)

    def _close_sock_locked(self) -> None:
        rfile = self._sock_rfile
        sock = self._sock
        self._sock_rfile = None
        self._sock = None
        if rfile is not None:
            try:
                rfile.close()
            except OSError:
                pass
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def _kill_locked(self, *, preserve_snapshot: bool = False) -> None:
        proc = self._proc
        fin = self._proc_finalizer
        self._proc = None
        self._proc_finalizer = None
        self._snapshot_response_pending = False
        self._win_read_queue = None
        self._idle_wake_event.set()
        if not preserve_snapshot:
            self._hibernated_snapshot = None
            if proc is not None:
                self._state_epoch += 1
        if fin is not None:
            fin.detach()
        if proc is not None:
            _reap_popen(proc)

    def _read_stderr_tail(self, proc: subprocess.Popen[str]) -> str:
        _ = proc
        with self._stderr_lock:
            return "".join(self._stderr_tail).strip()[-1000:]

    def _readline_with_timeout(self, proc: subprocess.Popen[str], timeout: float) -> str:
        assert proc.stdout is not None
        if os.name == "nt":
            if self._win_read_queue is None:
                out_q: queue.Queue[tuple[str | None, BaseException | None]] = queue.Queue(maxsize=1)
                self._win_read_queue = out_q

                def _reader() -> None:
                    try:
                        assert proc.stdout is not None
                        out_q.put((proc.stdout.readline(), None))
                    except BaseException as exc:
                        out_q.put((None, exc))

                t = threading.Thread(target=_reader, name="poe2brain-win-readline", daemon=True)
                t.start()
            try:
                line, err = self._win_read_queue.get(timeout=timeout)
            except queue.Empty as exc:
                raise TimeoutError(f"PoB2 bridge timed out after {timeout:.1f}s") from exc
            self._win_read_queue = None
            if err is not None:
                raise err
            return line or ""

        deadline = time.monotonic() + timeout
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"PoB2 bridge timed out after {timeout:.1f}s")
                events = sel.select(timeout=min(remaining, 0.5))
                if events:
                    return proc.stdout.readline()
                if proc.poll() is not None:
                    return proc.stdout.readline()

    def _parse_response_frame(self, line: str, *, method: str, req_id: int) -> Any:
        try:
            resp = json.loads(line)
        except json.JSONDecodeError as exc:
            raise Pob2BridgeError(
                f"Malformed JSON-RPC frame from PoB2 on '{method}': {line[:200]!r}"
            ) from exc

        if resp.get("id") != req_id:
            raise Pob2BridgeError(
                f"JSON-RPC id mismatch on '{method}': expected {req_id}, got {resp.get('id')!r}"
            )

        err = resp.get("error")
        if err is not None:
            code = err.get("code") if isinstance(err, Mapping) else None
            msg = err.get("message") if isinstance(err, Mapping) else str(err)
            raise Pob2BridgeError(str(msg), code=int(code) if isinstance(code, int) else None)

        return resp.get("result")

    def _send_and_recv_socket_locked(
        self,
        method: str,
        frame: str,
        *,
        req_id: int,
        timeout: float,
    ) -> Any:
        assert self._sock is not None and self._sock_rfile is not None
        sock = self._sock
        rfile = self._sock_rfile
        try:
            sock.settimeout(timeout)
            sock.sendall((frame + "\n").encode("utf-8"))
            line = rfile.readline()
        except TimeoutError as exc:
            self._close_sock_locked()
            self._state_epoch += 1
            raise Pob2BridgeError(
                f"Timeout calling PoB2 daemon method '{method}': {exc}",
                timed_out=True,
            ) from exc
        except OSError as exc:
            self._close_sock_locked()
            self._state_epoch += 1
            raise Pob2BridgeError(
                f"Broken socket calling PoB2 daemon method '{method}': {exc}"
            ) from exc

        if not line:
            self._close_sock_locked()
            self._state_epoch += 1
            raise Pob2BridgeError(f"PoB2 daemon closed connection unexpectedly on '{method}'.")

        return self._parse_response_frame(line, method=method, req_id=req_id)

    def _send_and_recv_locked(
        self,
        method: str,
        params: Mapping[str, Any] | None,
        *,
        timeout: float,
    ) -> Any:
        self._next_id += 1
        req_id = self._next_id
        frame = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": dict(params) if params is not None else {},
            },
            ensure_ascii=False,
        )

        if self._sock is not None:
            return self._send_and_recv_socket_locked(method, frame, req_id=req_id, timeout=timeout)

        assert self._proc is not None
        proc = self._proc
        if proc.stdin is None or proc.stdout is None:
            raise Pob2BridgeError("PoB2 bridge stdio pipes are closed")

        is_snapshot = method == "snapshot_all_slots"
        try:
            if self._snapshot_response_pending:
                # Lua replies in request order. Drain the outstanding reply before sending.
                deadline = time.monotonic() + timeout
                self._readline_with_timeout(proc, timeout)
                self._snapshot_response_pending = False
                timeout = max(0.0, deadline - time.monotonic())
            proc.stdin.write(frame + "\n")
            proc.stdin.flush()
            self._snapshot_response_pending = is_snapshot
            line = self._readline_with_timeout(proc, timeout)
            self._snapshot_response_pending = False
        except TimeoutError as exc:
            if not (is_snapshot or self._snapshot_response_pending):
                self._kill_locked(preserve_snapshot=False)
            raise Pob2BridgeError(
                f"Timeout calling PoB2 method '{method}': {exc}",
                timed_out=True,
            ) from exc
        except OSError as exc:
            stderr_tail = self._read_stderr_tail(proc)
            if not (is_snapshot or self._snapshot_response_pending):
                self._kill_locked(preserve_snapshot=False)
            raise Pob2BridgeError(
                f"Broken pipe calling PoB2 method '{method}': {exc} {stderr_tail}".strip()
            ) from exc

        if not line:
            rc = proc.poll()
            stderr_tail = self._read_stderr_tail(proc)
            if not is_snapshot:
                self._kill_locked(preserve_snapshot=False)
            raise Pob2BridgeError(
                f"PoB2 bridge exited unexpectedly (rc={rc}) on '{method}'. {stderr_tail}".strip()
            )

        return self._parse_response_frame(line, method=method, req_id=req_id)

    def call(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
        retry_on_crash: bool = True,
    ) -> Any:
        eff_timeout = self.request_timeout if timeout is None else timeout
        with self._lock:
            self._active_calls += 1
            self._last_activity_ts = time.monotonic()
            try:
                was_already_running = self._sock is not None or (
                    self._proc is not None and self._proc.poll() is None
                )
                self.ensure_started()
                try:
                    return self._send_and_recv_locked(method, params, timeout=eff_timeout)
                except Pob2BridgeError as exc:
                    # Only auto-retry once if the underlying subprocess/socket died cleanly
                    # (never retry logical RPC errors where the transport is still alive,
                    # and never replay timed-out RPCs where a live daemon may still be
                    # executing a mutating call).
                    if (
                        retry_on_crash
                        and was_already_running
                        and exc.code is None
                        and not exc.timed_out
                        and self._proc is None
                        and self._sock is None
                        and method != "shutdown"
                    ):
                        self.ensure_started()
                        return self._send_and_recv_locked(method, params, timeout=eff_timeout)
                    raise
            finally:
                self._last_activity_ts = time.monotonic()
                self._active_calls = max(0, self._active_calls - 1)

    def ping(self) -> dict[str, Any]:
        res = self.call("ping")
        return dict(res) if isinstance(res, Mapping) else {"ok": False}

    def call_batch(self, calls: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        payload_calls = [
            {"method": str(c["method"]), "params": dict(c.get("params") or {})} for c in calls
        ]
        res = self.call("call_batch", {"calls": payload_calls})
        if isinstance(res, Mapping) and isinstance(res.get("results"), list):
            return list(res["results"])
        return []

    def push_undo_snapshot(self, slot: str = "main", *, xml: str | None = None) -> dict[str, Any]:
        """Push an XML snapshot onto `slot`'s 30-step undo stack (daemon or local bridge)."""
        if self.socket_path is not None:
            params: dict[str, Any] = {"slot": slot}
            if xml is not None:
                params["xml"] = xml
            return dict(self.call("history_push", params))
        if xml is None:
            exported = self.call("export_build_xml", {"slot": slot})
            xml = str(exported.get("xml") or "")
        u_depth, r_depth = self._local_history.push(slot, xml)
        return {
            "ok": True,
            "slot": slot,
            "undoDepth": u_depth,
            "redoDepth": r_depth,
            "maxDepth": self._local_history.max_depth,
        }

    def undo_slot(self, slot: str = "main") -> dict[str, Any]:
        """Pop and restore the most recent snapshot from `slot`'s 30-step undo stack."""
        if self.socket_path is not None:
            return dict(self.call("history_undo", {"slot": slot}))
        if not self._local_history.has_undo(slot):
            res = dict(self.call("undo", {"slot": slot}))
            res.setdefault("ok", True)
            res["action"] = "undo"
            res["maxDepth"] = self._local_history.max_depth
            return res
        cur_xml = str(self.call("export_build_xml", {"slot": slot}).get("xml") or "")
        popped = self._local_history.pop_undo(slot, cur_xml)
        if popped is None:
            raise Pob2BridgeError(f"Nothing to undo in slot '{slot}'")
        prev_xml, u_depth, r_depth = popped
        try:
            loaded = dict(
                self.call("load_build_xml", {"slot": slot, "xml": prev_xml, "name": slot})
            )
        except Exception:
            self._local_history.pop_redo(slot, prev_xml)
            raise
        loaded.update(
            {
                "ok": True,
                "slot": slot,
                "action": "undo",
                "undoDepth": u_depth,
                "redoDepth": r_depth,
                "maxDepth": self._local_history.max_depth,
            }
        )
        return loaded

    def redo_slot(self, slot: str = "main") -> dict[str, Any]:
        """Pop and restore the most recent snapshot from `slot`'s 30-step redo stack."""
        if self.socket_path is not None:
            return dict(self.call("history_redo", {"slot": slot}))
        if not self._local_history.has_redo(slot):
            res = dict(self.call("redo", {"slot": slot}))
            res.setdefault("ok", True)
            res["action"] = "redo"
            res["maxDepth"] = self._local_history.max_depth
            return res
        cur_xml = str(self.call("export_build_xml", {"slot": slot}).get("xml") or "")
        popped = self._local_history.pop_redo(slot, cur_xml)
        if popped is None:
            raise Pob2BridgeError(f"Nothing to redo in slot '{slot}'")
        next_xml, u_depth, r_depth = popped
        try:
            loaded = dict(
                self.call("load_build_xml", {"slot": slot, "xml": next_xml, "name": slot})
            )
        except Exception:
            self._local_history.pop_undo(slot, next_xml)
            raise
        loaded.update(
            {
                "ok": True,
                "slot": slot,
                "action": "redo",
                "undoDepth": u_depth,
                "redoDepth": r_depth,
                "maxDepth": self._local_history.max_depth,
            }
        )
        return loaded

    def history_status(self, slot: str = "main") -> dict[str, Any]:
        if self.socket_path is not None:
            return dict(self.call("history_status", {"slot": slot}))
        return {"slot": slot, **self._local_history.status(slot)}

    def clear_slot_history(self, slot: str) -> None:
        self._local_history.clear_slot(slot)


_LIVE_BRIDGES: weakref.WeakSet[Pob2Bridge] = weakref.WeakSet()
_DEFAULT_BRIDGE_LOCK = threading.Lock()
_DEFAULT_BRIDGE: Pob2Bridge | None = None


def get_default_pob2_bridge() -> Pob2Bridge:
    """Return the process-wide shared Pob2Bridge singleton."""
    global _DEFAULT_BRIDGE
    with _DEFAULT_BRIDGE_LOCK:
        raw_socket = os.environ.get(POB_SOCKET_ENV_VAR, "").strip()
        socket_path = Path(raw_socket).expanduser().resolve() if raw_socket else None
        runtime_root = get_pob2_dir().resolve()
        auto_daemon = (
            os.environ.get("POE2BRAIN_POB_AUTO_DAEMON", "").strip().lower() in ("1", "true", "yes")
            and "PYTEST_CURRENT_TEST" not in os.environ
        )
        cache_root = get_cache_dir().resolve()
        target = (socket_path, runtime_root, auto_daemon, cache_root)
        if _DEFAULT_BRIDGE is not None and target != _DEFAULT_BRIDGE._default_target:
            _DEFAULT_BRIDGE.close()
            _DEFAULT_BRIDGE = None
        if _DEFAULT_BRIDGE is None:
            _DEFAULT_BRIDGE = Pob2Bridge(socket_path=socket_path, pob2_dir=runtime_root)
            _DEFAULT_BRIDGE._default_target = target
        return _DEFAULT_BRIDGE


def close_default_pob2_bridge() -> None:
    """Close and reset the process-wide shared Pob2Bridge singleton."""
    global _DEFAULT_BRIDGE
    with _DEFAULT_BRIDGE_LOCK:
        if _DEFAULT_BRIDGE is not None:
            try:
                _DEFAULT_BRIDGE.close()
            except Exception:
                pass
            _DEFAULT_BRIDGE = None


def _close_live_bridges() -> None:
    close_default_pob2_bridge()
    for bridge in list(_LIVE_BRIDGES):
        try:
            bridge.close()
        except Exception:
            pass


atexit.register(_close_live_bridges)
