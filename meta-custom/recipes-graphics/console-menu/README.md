# console-menu

Touch-friendly session menu for the kiosk sway session, plus the PIN screen
locker it launches.

## What this recipe ships

| Target path                                          | Source                  | Purpose                                                    |
| ---------------------------------------------------- | ----------------------- | ---------------------------------------------------------- |
| `/usr/bin/console-menu`                              | `console-menu.sh`       | fuzzel menu: lock, change PIN, install update, reboot, shutdown. |
| `/usr/bin/console-lock`                              | `console-lock.py`       | PIN locker (GTK3 + gtk-session-lock, `ext-session-lock-v1`). |
| `/etc/console-menu/fuzzel.ini`                       | `fuzzel.ini`            | Menu styling.                                              |
| `/usr/share/polkit-1/rules.d/50-console-menu.rules`  | `50-console-menu.rules` | Lets `user` reboot / power off without a logind session.   |

The menu is opened from the waybar power button
(`swaymsg exec /usr/bin/console-menu`, see `sway-autostart`).

## Screen lock

`console-lock` takes a real Wayland session lock: sway hides every other
client and puts one lock surface on each output. The first output shows the
PIN pad, the others a "Screen locked" label. The PIN lives in
`~/.config/console-settings.ini` (`[lock] pin = …`, default `0000`);
`console-lock --change-pin` walks through current → new → confirm.

### Display power while locked

| Situation                                              | Outputs                         |
| ------------------------------------------------------ | ------------------------------- |
| Lock engaged ("Lock Screen")                           | switched off immediately        |
| Any input: mouse movement, button, wheel, touch, key   | switched on                     |
| Still locked 60 s after the last input                 | switched off again              |
| Unlocked, or `console-lock` exits for any other reason | switched on, timer cancelled    |
| "Change PIN"                                           | stay on; off after 60 s idle    |

The locker does this itself with `swaymsg output '*' power off|on` (DPMS).
`power off` keeps the outputs in sway's layout, so the lock surfaces stay
mapped and keep receiving input while the panels are dark.

Input made while the outputs are off only wakes them — it is not passed on to
the PIN pad, because a tap on a dark screen would press whichever key happens
to be under the finger. The same holds for 0.5 s after waking. A PIN typed
blind on a hardware keyboard therefore has to be typed again once the screens
are on.

Tunables are constants at the top of `console-lock.py`:

| Constant              | Default | Meaning                                                        |
| --------------------- | ------- | -------------------------------------------------------------- |
| `BLANK_IDLE_SECONDS`  | 60      | Idle time (since the last input) before a locked session goes dark again. |
| `LOCK_SETTLE_SECONDS` | 1.0     | Input this soon after locking is ignored (tail of the tap/click that locked). |
| `BLANK_SETTLE_SECONDS`| 0.3     | Input this soon after a later switch-off is ignored (events sway may synthesize while reconfiguring outputs). |
| `WAKE_GRACE_SECONDS`  | 0.5     | Input this soon after waking is still swallowed.               |
| `POINTER_POLL_MS`     | 250     | Pointer-position check interval while dark (see quirks).       |

### Why this is in the locker and not swayidle

* `sway.service` has no logind session, so there is no lock/unlock signal a
  session-wide idle daemon could hook; only the locker knows "locked".
* Other session-lock clients must stay lit. `mdmx-update-installer` uses the
  same lock protocol to show install progress and is not affected.
* No new package: `swaymsg` comes with sway.

### Quirks

* **Mouse movement is also detected by polling.** GDK delivers pointer-motion
  events only when the window's frame clock ticks, and that clock is frozen
  while a drawn frame waits for a frame callback — which a switched-off output
  never sends. That is always the case right after locking (the first frame
  is drawn with the outputs already off). Keys, touches and buttons are not
  held back. So while dark the locker also compares the pointer position
  every 250 ms.
* **Event masks.** GDK drops events no window selected before the locker's
  event handler sees them; a plain `GtkWindow` selects neither motion nor
  scroll. Every lock window therefore selects motion, button, scroll, touch
  and key events explicitly.
* **SIGTERM/SIGHUP** switch the outputs back on before exiting. By protocol
  the session stays locked when the locker dies; start `console-lock` again to
  get a PIN pad back. The signal sources run at `G_PRIORITY_DEFAULT` on
  purpose: at a higher priority GLib skips GDK's `check()`, and
  `gtk_main()`'s final `gdk_flush()` then blocks forever.
* **SIGKILL / crash while dark** leaves the outputs off. Recover with
  `swaymsg output '*' power on` (from a remote shell as `user`, source
  `/etc/profile.d/sway-env.sh` first).
* **If `swaymsg` fails**, the locker writes a line to stderr (sway's log:
  `/run/sway/launcher.log`, or the journal after a pixman fallback), stays
  lit and passes input through unchanged; it retries after the next idle
  period.
* **Outputs hot-plugged while locked** get no lock surface. That is
  unchanged behaviour, and it means input on such an output does not reach
  the locker.
* **Monitors that drop off the bus in standby.** `power off` is plain DPMS.
  A monitor or adapter that reports "disconnected" while in standby is
  removed by sway and loses its lock surface. Not verified on the console
  hardware.
* `power off` makes sway emit `output` IPC events with `power: false`, but
  the set of outputs does not change. Anything that watches for monitor
  changes should compare output names, not the `power`/`dpms` fields.

### Trying it without rebuilding the image

The locker is a single Python file. Copy `files/console-lock.py` to the
device and start it from a terminal inside the sway session (so `SWAYSOCK`
is set):

```sh
python3 /tmp/console-lock.py
```

For a quicker look at the re-blank, lower `BLANK_IDLE_SECONDS` in that copy.
