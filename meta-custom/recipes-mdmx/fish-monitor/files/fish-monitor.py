#!/usr/bin/python3
"""
fish-monitor - supervise the realtime-fish daemon.

Runs inside a foot terminal (app_id=fish-terminal). Spawns fish, forwards
stdout/stderr to the containing terminal, watches for exit, and on crash
cleans up leftover sockets and restarts. A JSON status file at
$XDG_RUNTIME_DIR/fish-monitor/status.json is written for waybar to
consume via its custom module. A libnotify notification is sent whenever
fish crashes.

Fish's stdin is a pipe owned by this supervisor, not an inherited copy
of the foot pty. Two features depend on that invariant:

  * Keystrokes typed in the fish-terminal scratchpad reach fish — a
    background thread (see `_forward_stdin_to_fish`) reads from this
    process's stdin (the slave end of foot's pty) and writes each
    chunk straight through the pipe to fish.

  * `_shutdown` writes a clean `"stop\\n"` command to the same pipe
    before resorting to signals, matching the graceful-exit contract
    the engine expects from its console session.

Both writers lock around `child.stdin` so the shutdown message can't
land halfway through a forwarded keypress.
"""

import glob
import json
import os
import select
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

FISH_BIN = "/usr/bin/fish"
FISH_SOCKET_GLOB = "/tmp/fish.sock*"
# Sway runs as the unprivileged `user`, so /run/fish-monitor isn't
# writable (root-owned tmpfs). $XDG_RUNTIME_DIR is per-user, gets set
# up by the sway service (RuntimeDirectory=sway → /run/sway) and is
# already the mount point waybar's custom/fish exec block reads from.
# Fall back to /tmp only if XDG_RUNTIME_DIR is unset (headless / debug).
_RUNTIME_DIR = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
STATUS_DIR = Path(_RUNTIME_DIR) / "fish-monitor"
STATUS_FILE = STATUS_DIR / "status.json"
RESTART_DELAY_SECONDS = 3
# Short poll so stop_forwarding.set() takes effect quickly without
# wasting wake-ups when the user isn't typing.
_FORWARD_POLL_SECONDS = 0.5


def write_status(state: str, detail: str = "") -> None:
    """Write a waybar-consumable JSON status snapshot."""
    labels = {
        "starting": (" ", "starting", "Fish: starting"),
        "running":  (" ", "running",  "Fish: running"),
        "crashed":  (" ", "crashed",  f"Fish crashed: {detail}"),
        "stopped":  (" ", "stopped",  "Fish: stopped"),
    }
    text, css_class, tooltip = labels.get(state, (" ", "unknown", "Fish: ?"))
    STATUS_DIR.mkdir(parents=True, exist_ok=True)
    STATUS_FILE.write_text(json.dumps({
        "text": text,
        "class": css_class,
        "tooltip": tooltip,
    }))


def cleanup_sockets() -> None:
    for path in glob.glob(FISH_SOCKET_GLOB):
        try:
            os.unlink(path)
            print(f"[fish-monitor] removed stale {path}", flush=True)
        except OSError as exc:
            print(f"[fish-monitor] could not remove {path}: {exc}",
                  file=sys.stderr, flush=True)


def notify(summary: str, body: str = "") -> None:
    try:
        subprocess.run(
            ["notify-send", "--urgency=critical", "--app-name=fish-monitor",
             summary, body],
            check=False, timeout=5,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        print(f"[fish-monitor] notify-send unavailable: {exc}",
              file=sys.stderr, flush=True)


def _forward_stdin_to_fish(child: subprocess.Popen,
                           stop_event: threading.Event,
                           stdin_lock: threading.Lock) -> None:
    """Read from our stdin (the foot pty) and write to fish's stdin pipe.

    Runs on a dedicated daemon thread for the lifetime of each fish
    child. Polls with a short timeout so the main loop can cooperatively
    stop us via `stop_event` before entering the `input()` restart
    prompt or spawning the next child — otherwise this thread would
    swallow the user's keystrokes meant for input().

    All writes to `child.stdin` are serialised against `_shutdown` via
    `stdin_lock` so a forwarded chunk can't land interleaved with the
    `"stop\\n"` command the shutdown path sends.
    """
    stdin_fd = sys.stdin.fileno()
    while not stop_event.is_set():
        try:
            r, _, _ = select.select([stdin_fd], [], [], _FORWARD_POLL_SECONDS)
        except (OSError, ValueError):
            return
        if not r:
            continue
        try:
            data = os.read(stdin_fd, 4096)
        except OSError:
            return
        if not data:
            # EOF on our stdin — close fish's pipe so it also sees EOF,
            # then stop forwarding. The supervisor itself stays alive
            # because systemd owns its lifecycle via sway.service.
            with stdin_lock:
                if child.stdin and not child.stdin.closed:
                    try:
                        child.stdin.close()
                    except OSError:
                        pass
            return
        with stdin_lock:
            if child.stdin is None or child.stdin.closed:
                return
            try:
                child.stdin.write(data)
                child.stdin.flush()
            except (BrokenPipeError, OSError):
                return


def main() -> int:
    child: subprocess.Popen | None = None
    stdin_lock = threading.Lock()

    def _shutdown(signum, _frame):
        print(f"[fish-monitor] received signal {signum}, shutting down",
              flush=True)
        if child and child.poll() is None:
            # Preferred: write the graceful-exit command on fish's stdin
            # pipe. Held under the same lock as the forwarder thread so a
            # racing user keystroke can't land between "sto" and "p".
            sent_stop = False
            with stdin_lock:
                if child.stdin and not child.stdin.closed:
                    try:
                        child.stdin.write(b"stop\n")
                        child.stdin.flush()
                        sent_stop = True
                    except (BrokenPipeError, OSError) as exc:
                        print(f"[fish-monitor] 'stop' write failed: {exc}",
                              file=sys.stderr, flush=True)
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                if not sent_stop:
                    # Shouldn't happen (we just checked above), but be
                    # safe: if we never got the command through, escalate
                    # immediately rather than spending another 10 s.
                    pass
                print("[fish-monitor] 'stop' unanswered; sending SIGTERM",
                      file=sys.stderr, flush=True)
                child.send_signal(signal.SIGTERM)
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    print("[fish-monitor] SIGTERM unanswered; killing",
                          file=sys.stderr, flush=True)
                    child.kill()
        write_status("stopped")
        sys.exit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGHUP, _shutdown)

    while True:
        cleanup_sockets()
        write_status("starting")
        print(f"[fish-monitor] starting {FISH_BIN}", flush=True)

        try:
            # Pipe fish's stdin so this supervisor keeps a write end for
            # the graceful "stop\n" shutdown command AND for forwarding
            # user keystrokes from the foot terminal. See the module
            # docstring + _forward_stdin_to_fish for the full flow.
            child = subprocess.Popen([FISH_BIN], stdin=subprocess.PIPE)
        except FileNotFoundError:
            write_status("crashed", f"{FISH_BIN} not installed")
            notify("Fish not installed",
                   f"{FISH_BIN} was not found; retrying in "
                   f"{RESTART_DELAY_SECONDS}s")
            time.sleep(RESTART_DELAY_SECONDS)
            continue

        # Start the per-child stdin forwarder. Daemon thread so a stuck
        # forwarder can't block a SIGTERM-triggered sys.exit.
        stop_forwarding = threading.Event()
        forwarder = threading.Thread(
            target=_forward_stdin_to_fish,
            args=(child, stop_forwarding, stdin_lock),
            name="fish-stdin-forwarder",
            daemon=True,
        )
        forwarder.start()

        write_status("running")
        rc = child.wait()

        # Cooperatively stop the forwarder BEFORE we touch stdin
        # ourselves (input() below) or spawn the next child. Without
        # this the still-running thread would swallow the user's Enter
        # press meant for the restart prompt.
        stop_forwarding.set()
        forwarder.join(timeout=_FORWARD_POLL_SECONDS * 3)

        if rc == 0:
            write_status("stopped")
            print("[fish-monitor] fish exited normally", flush=True)
            try:
                input("\nFish exited. Press ENTER to restart, "
                      "or Ctrl+D to quit: ")
            except EOFError:
                print("", flush=True)
                return 0
            continue

        write_status("crashed", f"exit code {rc}")
        print(f"[fish-monitor] fish crashed with exit code {rc}",
              file=sys.stderr, flush=True)
        notify("Fish crashed",
               f"realtime-fish exited with code {rc}. "
               f"Restarting in {RESTART_DELAY_SECONDS}s.")
        time.sleep(RESTART_DELAY_SECONDS)


if __name__ == "__main__":
    sys.exit(main())
