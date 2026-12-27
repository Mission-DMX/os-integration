#!/usr/bin/env python3
"""Touch-friendly PIN screen locker using ext-session-lock-v1.

Uses gtk-session-lock, which wraps the Wayland ``ext-session-lock-v1``
protocol. The compositor takes over the display: normal clients are
hidden, every output gets a lock surface owned by this process, and the
session stays locked even if this process crashes — only an
``ext_session_lock_v1.unlock_and_destroy`` request (or a new lock
client) can dismiss it. That closes the "kill the client / switch app"
bypass that gtk4-layer-shell allowed.

Expected PIN lives in ``~/.config/console-settings.ini`` under
``[lock] pin = ...``; a missing file falls back to ``0000`` so a freshly
provisioned unit can always be unlocked. ``--change-pin`` walks the
operator through current → new → confirm and rewrites the config
atomically (0600).

Display power while locked
--------------------------
A locked console has nothing to show, so the locker also drives the
outputs' power state (``swaymsg output * power off|on``, i.e. DPMS):

* as soon as the compositor confirms the lock, all outputs are switched
  off (``--change-pin`` keeps them on, the operator is about to type);
* any user input (pointer motion, button, touch, key, scroll) switches
  them back on. Input made while the screens are dark (and for
  ``WAKE_GRACE_SECONDS`` after) only wakes them: it was made blind and
  must not press a PIN-pad key;
* if the session is still locked ``BLANK_IDLE_SECONDS`` after the last
  input, the outputs are switched off again;
* unlocking (or the locker exiting for any other reason) always
  switches the outputs back on and cancels the timer, so an unlocked
  session is never blanked by this script.

This lives in the locker rather than in a session-wide swayidle because
"locked" is only known here (sway.service has no logind session, so
there is no lock/unlock signal to hook), and because other session-lock
clients — mdmx-update-installer — must keep their screens lit.
"""

import argparse
import configparser
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkSessionLock", "0.1")

from gi.repository import Gdk, GLib, Gtk, GtkSessionLock  # noqa: E402

CONFIG_PATH = Path.home() / ".config" / "console-settings.ini"
DEFAULT_PIN = "0000"
MIN_PIN_LENGTH = 4
MAX_PIN_LENGTH = 32

# Seconds without any user input after which a still-locked session has
# its outputs switched off again.
BLANK_IDLE_SECONDS = 60
# Input arriving this soon after the lock engaged is ignored instead of
# waking the screens: it is the tail of the click/tap that picked "Lock
# Screen" (the hand leaving the mouse, the pointer re-entering the new
# lock surface), not somebody coming back to the console.
LOCK_SETTLE_SECONDS = 1.0
# The same after every later switch-off, but short: it only has to
# outlast pointer events the compositor may synthesize while it
# reconfigures the outputs, which would otherwise wake them right away.
BLANK_SETTLE_SECONDS = 0.3
# After waking the screens, input keeps being swallowed for this long:
# it covers the release of the tap/click/key that did the waking and an
# impatient second tap on a panel that has not lit up yet.
WAKE_GRACE_SECONDS = 0.5
# While the outputs are off, the pointer position is compared this often
# as a second way of noticing mouse movement (see Locker._poll_pointer).
POINTER_POLL_MS = 250

# GDK event types that count as "the user did something". Deliberately
# excludes ENTER/LEAVE/FOCUS: the compositor synthesizes those when the
# lock surfaces are mapped, without anybody touching the console.
_INPUT_EVENTS = frozenset({
    Gdk.EventType.MOTION_NOTIFY,
    Gdk.EventType.BUTTON_PRESS,
    Gdk.EventType.DOUBLE_BUTTON_PRESS,
    Gdk.EventType.TRIPLE_BUTTON_PRESS,
    Gdk.EventType.BUTTON_RELEASE,
    Gdk.EventType.KEY_PRESS,
    Gdk.EventType.KEY_RELEASE,
    Gdk.EventType.SCROLL,
    Gdk.EventType.TOUCH_BEGIN,
    Gdk.EventType.TOUCH_UPDATE,
    Gdk.EventType.TOUCH_END,
    Gdk.EventType.TOUCH_CANCEL,
    Gdk.EventType.TOUCHPAD_SWIPE,
    Gdk.EventType.TOUCHPAD_PINCH,
})


def set_outputs_power(on: bool) -> bool:
    """Switch every sway output on or off (DPMS). True on success.

    ``power off`` keeps the outputs in sway's layout, so the lock
    surfaces stay mapped and keep receiving input while dark — which is
    what lets a touch/key/pointer event wake the screens again. swaymsg
    finds the compositor through $SWAYSOCK, inherited from sway via
    waybar → console-menu.
    """
    cmd = ["swaymsg", "-q", "output", "*", "power", "on" if on else "off"]
    try:
        result = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        sys.stderr.write(f"console-lock: {' '.join(cmd)} failed: {exc}\n")
        return False
    if result.returncode != 0:
        sys.stderr.write(
            f"console-lock: {' '.join(cmd)} exited {result.returncode}\n"
        )
        return False
    return True


def load_pin() -> str:
    cfg = configparser.ConfigParser()
    if CONFIG_PATH.exists():
        try:
            cfg.read(CONFIG_PATH)
        except configparser.Error:
            return DEFAULT_PIN
    return cfg.get("lock", "pin", fallback=DEFAULT_PIN)


def save_pin(new_pin: str) -> None:
    cfg = configparser.ConfigParser()
    if CONFIG_PATH.exists():
        try:
            cfg.read(CONFIG_PATH)
        except configparser.Error:
            pass
    if not cfg.has_section("lock"):
        cfg.add_section("lock")
    cfg.set("lock", "pin", new_pin)

    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Atomic replace so a crash mid-write can't leave a truncated file.
    fd, tmp_path = tempfile.mkstemp(
        prefix=".console-settings.", dir=str(CONFIG_PATH.parent)
    )
    try:
        with os.fdopen(fd, "w") as fh:
            cfg.write(fh)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, CONFIG_PATH)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


CSS = b"""
window { background-color: rgba(10, 10, 30, 0.98); }
label { color: #ffffff; }
label.prompt { font-size: 26px; }
label.display {
    font-size: 56px;
    letter-spacing: 14px;
    min-width: 340px;
    min-height: 72px;
}
label.error { color: #ff8080; }
button.padkey {
    font-size: 34px;
    min-width: 110px;
    min-height: 110px;
    background-image: none;
    background-color: #2d2d54;
    color: #ffffff;
    border-radius: 14px;
    border: 1px solid #6b8afd;
}
button.padkey:hover,
button.padkey:active { background-color: #4a63d6; }
button.backspace { background-color: #b34747; border-color: #ff8080; }
button.ok { background-color: #4a8a4a; border-color: #7ed957; }
"""


class Locker:
    """PIN pad driven by a real Wayland session lock.

    Stages:
      * ``unlock``  — normal unlock; correct PIN calls unlock_and_destroy.
      * ``current`` — first step of re-key; validates the old PIN.
      * ``new``     — pick the new PIN.
      * ``confirm`` — re-enter the new PIN; on match, write config & unlock.
    """

    def __init__(self, change_pin: bool) -> None:
        # Lock straight into darkness, except when the operator asked
        # to change the PIN and is about to type on the pad.
        self._blank_on_lock = not change_pin
        self._locked = False          # compositor confirmed the lock
        self._blanked = False         # we switched the outputs off
        self._settle_until = 0        # monotonic µs; see *_SETTLE_SECONDS
        self._swallow_until = 0       # monotonic µs; see WAKE_GRACE_SECONDS
        self._last_input = 0          # monotonic µs of the last user input
        self._idle_source: Optional[int] = None
        self._poll_source: Optional[int] = None
        self._pointer_at_blank: Optional[tuple] = None
        self._stage = "current" if change_pin else "unlock"
        self._entered = ""
        self._pending_new_pin: Optional[str] = None
        self._expected = load_pin()
        self._prompt_label: Optional[Gtk.Label] = None
        self._display_label: Optional[Gtk.Label] = None
        # Kept untyped because the introspected class name for
        # GtkSessionLockLock isn't worth pinning down in an annotation
        # that never leaves this file.
        self._lock = None

    def run(self) -> int:
        if not GtkSessionLock.is_supported():
            sys.stderr.write(
                "console-lock: compositor does not support "
                "ext_session_lock_v1\n"
            )
            return 1

        # Install CSS for the default screen before any windows are
        # realized, so the lock surfaces come up already styled.
        style = Gtk.CssProvider()
        style.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(),
            style,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

        # See every input event before GTK routes it to a widget: that
        # is where blanked screens are woken, the waking gesture is
        # swallowed and the idle timer is fed.
        Gdk.Event.handler_set(self._on_gdk_event)
        # A terminated locker leaves the session locked (by protocol),
        # but must not leave it locked *and* dark. PRIORITY_DEFAULT on
        # purpose: at a higher priority than GDK's event source GLib
        # dispatches us without running GDK's check(), leaving its
        # wl_display_prepare_read() unbalanced, and the gdk_flush() in
        # gtk_main()'s exit path then blocks forever.
        for signum in (signal.SIGTERM, signal.SIGHUP):
            GLib.unix_signal_add(
                GLib.PRIORITY_DEFAULT, signum, self._on_terminate
            )

        self._lock = GtkSessionLock.prepare_lock()
        self._lock.connect("locked", self._on_locked)
        self._lock.connect("finished", self._on_finished)
        # Sends the lock request. The compositor either grants it (and
        # emits "locked") or refuses (emits "finished" — e.g. because
        # another lock client is already active).
        self._lock.lock_lock()

        display = Gdk.Display.get_default()
        # ext-session-lock requires one surface per output; without a
        # surface on every output the compositor keeps that output
        # blanked with no way to authenticate on it. Iterating over
        # every monitor also covers the single-touchscreen kiosk case.
        for i in range(display.get_n_monitors()):
            monitor = display.get_monitor(i)
            window = self._build_window(primary=(i == 0))
            self._lock.new_surface(window, monitor)
            window.show_all()

        try:
            Gtk.main()
        finally:
            # Whatever ended the main loop (unlock, refused lock,
            # signal, exception): never exit with the outputs off.
            self._stop_blanking()
        return 0

    # ---------- window construction ----------

    def _build_window(self, *, primary: bool) -> Gtk.Window:
        window = Gtk.Window()
        window.set_app_paintable(True)
        window.set_can_focus(True)
        # GDK drops input events no window selected before they reach
        # _on_gdk_event. A plain GtkWindow selects neither pointer
        # motion nor scroll, so ask for everything that should wake
        # the screens — on every output, not just the one with the pad.
        window.add_events(
            Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.SCROLL_MASK
            | Gdk.EventMask.SMOOTH_SCROLL_MASK
            | Gdk.EventMask.TOUCH_MASK
            | Gdk.EventMask.KEY_PRESS_MASK
            | Gdk.EventMask.KEY_RELEASE_MASK
        )

        outer = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=24,
        )
        outer.set_halign(Gtk.Align.CENTER)
        outer.set_valign(Gtk.Align.CENTER)

        if primary:
            prompt = Gtk.Label()
            prompt.get_style_context().add_class("prompt")
            outer.pack_start(prompt, False, False, 0)

            display_label = Gtk.Label(label="")
            display_label.get_style_context().add_class("display")
            outer.pack_start(display_label, False, False, 0)

            grid = Gtk.Grid()
            grid.set_row_spacing(16)
            grid.set_column_spacing(16)
            grid.set_halign(Gtk.Align.CENTER)
            for i, digit in enumerate("123456789"):
                grid.attach(self._pad_button(digit), i % 3, i // 3, 1, 1)
            grid.attach(self._pad_button("<", extra="backspace"), 0, 3, 1, 1)
            grid.attach(self._pad_button("0"), 1, 3, 1, 1)
            grid.attach(self._pad_button("OK", extra="ok"), 2, 3, 1, 1)
            outer.pack_start(grid, False, False, 0)

            self._prompt_label = prompt
            self._display_label = display_label
            self._update_prompt()
        else:
            # Secondary outputs get a blank "locked" surface so the
            # compositor keeps them blanked but visibly owned.
            info = Gtk.Label(label="Screen locked")
            info.get_style_context().add_class("prompt")
            outer.pack_start(info, False, False, 0)

        window.add(outer)
        window.connect("key-press-event", self._on_key)
        return window

    def _pad_button(
        self, label: str, extra: Optional[str] = None
    ) -> Gtk.Button:
        b = Gtk.Button(label=label)
        b.get_style_context().add_class("padkey")
        if extra:
            b.get_style_context().add_class(extra)
        # Buttons don't steal focus — otherwise Enter after a tap would
        # re-activate the button rather than submitting the PIN.
        b.set_can_focus(False)
        b.connect("clicked", self._on_click, label)
        return b

    # ---------- input handling ----------

    def _on_click(self, _btn: Gtk.Button, label: str) -> None:
        if label == "<":
            self._entered = self._entered[:-1]
        elif label == "OK":
            self._submit()
            return
        else:
            if len(self._entered) < MAX_PIN_LENGTH:
                self._entered += label
        self._refresh_display()

    def _on_key(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        keyval = event.keyval
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._submit()
            return True
        if keyval == Gdk.KEY_BackSpace:
            self._entered = self._entered[:-1]
            self._refresh_display()
            return True
        if keyval == Gdk.KEY_Escape:
            # Esc only clears the buffer — it can never dismiss the lock.
            self._entered = ""
            self._refresh_display()
            return True
        name = Gdk.keyval_name(keyval) or ""
        # Accept keypad and top-row digits alike.
        if name.startswith("KP_") and name[3:].isdigit():
            name = name[3:]
        if name.isdigit() and len(self._entered) < MAX_PIN_LENGTH:
            self._entered += name
            self._refresh_display()
            return True
        return False

    # ---------- display power while locked ----------

    def _on_gdk_event(self, event: Gdk.Event, *_user_data) -> None:
        if event.type in _INPUT_EVENTS and not self._accept_input():
            return
        Gtk.main_do_event(event)

    def _accept_input(self) -> bool:
        """Account for one user-input event; False means swallow it."""
        now = GLib.get_monotonic_time()
        if self._blanked:
            if now >= self._settle_until:
                self._wake()
            return False
        self._last_input = now
        return now >= self._swallow_until

    def _blank(self, settle_seconds: float = BLANK_SETTLE_SECONDS) -> None:
        if self._blanked or not self._locked:
            return
        self._settle_until = GLib.get_monotonic_time() + int(
            settle_seconds * 1e6
        )
        # Only enter the blanked state if sway really took the command;
        # otherwise the first tap on a visibly lit pad would be eaten.
        if not set_outputs_power(False):
            self._arm_idle_timer()  # try again after the next idle period
            return
        self._blanked = True
        self._pointer_at_blank = self._pointer_position()
        if self._poll_source is None:
            self._poll_source = GLib.timeout_add(
                POINTER_POLL_MS, self._poll_pointer
            )

    @staticmethod
    def _pointer_position() -> Optional[tuple]:
        display = Gdk.Display.get_default()
        seat = display.get_default_seat() if display is not None else None
        pointer = seat.get_pointer() if seat is not None else None
        if pointer is None:
            return None
        _screen, x, y = pointer.get_position()
        return (x, y)

    def _poll_pointer(self) -> bool:
        """Wake on mouse movement that GDK is not reporting as events.

        GDK queues pointer-motion events until the window's frame clock
        ticks, and that clock is frozen for as long as a frame GTK drew
        is waiting for its frame callback — which a switched-off output
        never sends. Keys, touches and buttons are delivered regardless,
        but plain mouse movement would then never reach _on_gdk_event.
        The device position is updated straight from the Wayland event,
        so it is compared here instead.
        """
        if self._blanked:
            position = self._pointer_position()
            if GLib.get_monotonic_time() < self._settle_until:
                self._pointer_at_blank = position
            elif position != self._pointer_at_blank:
                self._wake()
        if not self._blanked:
            self._poll_source = None
        return self._blanked

    def _wake(self) -> None:
        self._blanked = False
        self._swallow_until = GLib.get_monotonic_time() + int(
            WAKE_GRACE_SECONDS * 1e6
        )
        set_outputs_power(True)
        self._arm_idle_timer()

    def _arm_idle_timer(self) -> None:
        self._last_input = GLib.get_monotonic_time()
        if self._idle_source is None:
            self._idle_source = GLib.timeout_add_seconds(
                BLANK_IDLE_SECONDS, self._on_idle_timeout
            )

    def _on_idle_timeout(self) -> bool:
        # One-shot source, re-armed for the remainder if there was input
        # in the meantime — cheaper than re-creating a GLib source for
        # every pointer-motion event.
        self._idle_source = None
        idle_us = GLib.get_monotonic_time() - self._last_input
        remaining_ms = BLANK_IDLE_SECONDS * 1000 - idle_us // 1000
        if remaining_ms > 0:
            self._idle_source = GLib.timeout_add(
                remaining_ms, self._on_idle_timeout
            )
        else:
            self._blank()
        return False

    def _stop_blanking(self) -> None:
        """Cancel the idle timer and make sure the outputs are on."""
        self._locked = False
        for attr in ("_idle_source", "_poll_source"):
            source = getattr(self, attr)
            if source is not None:
                GLib.source_remove(source)
                setattr(self, attr, None)
        if self._blanked:
            self._blanked = False
            set_outputs_power(True)

    def _on_terminate(self) -> bool:
        self._stop_blanking()
        Gtk.main_quit()
        return False

    # ---------- stage transitions ----------

    def _submit(self) -> None:
        entered = self._entered
        self._entered = ""
        self._refresh_display()

        if self._stage == "unlock":
            if entered == self._expected:
                self._finish()
            else:
                self._flash("Wrong PIN")
            return

        if self._stage == "current":
            if entered == self._expected:
                self._stage = "new"
                self._update_prompt()
            else:
                self._flash("Wrong PIN")
            return

        if self._stage == "new":
            if len(entered) < MIN_PIN_LENGTH:
                self._flash(f"PIN too short (min {MIN_PIN_LENGTH})")
                return
            self._pending_new_pin = entered
            self._stage = "confirm"
            self._update_prompt()
            return

        if self._stage == "confirm":
            if entered == self._pending_new_pin:
                try:
                    save_pin(entered)
                except OSError as exc:
                    self._flash(f"Save failed: {exc.strerror or 'error'}")
                    self._pending_new_pin = None
                    self._stage = "new"
                    return
                self._finish()
            else:
                self._pending_new_pin = None
                self._stage = "new"
                self._flash("Mismatch — try again")

    # ---------- UI helpers ----------

    def _refresh_display(self) -> None:
        if self._display_label is not None:
            self._display_label.set_label("●" * len(self._entered))

    def _update_prompt(self) -> None:
        prompts = {
            "unlock": "Enter PIN",
            "current": "Enter current PIN",
            "new": "Enter new PIN",
            "confirm": "Confirm new PIN",
        }
        if self._prompt_label is not None:
            self._prompt_label.get_style_context().remove_class("error")
            self._prompt_label.set_label(prompts[self._stage])

    def _flash(self, message: str) -> None:
        if self._prompt_label is None:
            return
        self._prompt_label.get_style_context().add_class("error")
        self._prompt_label.set_label(message)
        GLib.timeout_add(1500, self._restore_prompt)

    def _restore_prompt(self) -> bool:
        self._update_prompt()
        return False

    # ---------- session-lock lifecycle ----------

    def _finish(self) -> None:
        # unlock_and_destroy tells the compositor to release the session
        # lock. Sync the display before quitting so the unlock request
        # is actually flushed — without it GTK can exit while the
        # request is still queued client-side and the session stays
        # locked with no owner.
        #
        # Outputs back on and idle timer cancelled first: once unlocked
        # nothing here may switch the displays off any more.
        self._stop_blanking()
        if self._lock is not None:
            self._lock.unlock_and_destroy()
            display = Gdk.Display.get_default()
            if display is not None:
                display.sync()
        Gtk.main_quit()

    def _on_locked(self, _lock) -> None:
        # The surfaces are already up and the UI is live; from here on
        # the session is locked and the outputs follow user activity.
        self._locked = True
        if self._blank_on_lock:
            self._blank(LOCK_SETTLE_SECONDS)
        else:
            self._arm_idle_timer()

    def _on_finished(self, _lock) -> None:
        # Compositor refused the lock (another lock owner, protocol
        # mismatch, …). No point falling back to a fake overlay: that
        # would just reintroduce the bypass we switched away from.
        sys.stderr.write(
            "console-lock: compositor sent 'finished' — not locking\n"
        )
        self._stop_blanking()
        Gtk.main_quit()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--change-pin",
        action="store_true",
        help="prompt for a new PIN instead of unlocking",
    )
    args = parser.parse_args()
    return Locker(change_pin=args.change_pin).run()


if __name__ == "__main__":
    sys.exit(main())
