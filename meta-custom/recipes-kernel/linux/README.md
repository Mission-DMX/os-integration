# Kernel configuration (`linux-yocto` / `linux-intel` bbappends)

Both kernel providers this image can select pull the same config
fragments through `mdmx-kernel.inc`:

| MACHINE            | provider      | base config                                   |
|--------------------|---------------|-----------------------------------------------|
| `qemux86-64`       | `linux-yocto` | `files/defconfig` + yocto-kernel-cache BSP     |
| `intel-skylake-64` | `linux-intel` | yocto-kernel-cache `intel-corei7-64` BSP only  |

The fragments in `files/*.cfg` are merged after the base config, one
file per concern. Each file carries its own rationale in comments.

| fragment                  | concern                                             |
|---------------------------|-----------------------------------------------------|
| `rauc-verity.cfg`         | squashfs + dm-verity for RAUC bundles               |
| `hid-usb.cfg`             | USB HID stack, xHCI PCI glue, CDC-ACM               |
| `intel-gpu.cfg`           | i915 + xe as modules                                |
| `platform-x86-intel.cfg`  | boot-critical x86 / ACPI / systemd symbols          |
| `usb-midi.cfg`            | OSS raw-MIDI nodes for X-Touch control desks        |

## `usb-midi.cfg` — X-Touch control desks

### Intent
Make Behringer X-Touch / X-Touch Extender desks attached over USB
usable by `realtime-fish`.

### Behaviour
fish does not use the ALSA rawmidi or sequencer API. At startup it
opens every `/dev/midi*` node and uses `/proc/asound/cards` to tell an
X-Touch (`XTouch`) from an Extender (`XTouchExt`). `/dev/midi*` are the
OSS-emulation raw-MIDI nodes; `snd-rawmidi` only creates them when the
kernel is built with `CONFIG_SND_OSSEMUL=y`, which the yocto-kernel-cache
sound baseline leaves off. The fragment turns that on (raw MIDI only;
the OSS mixer/PCM/sequencer emulations stay disabled).

The full chain, for debugging on a target:

1. USB host: xHCI (`hid-usb.cfg`) — device visible in `lsusb`.
2. Class driver: `snd-usb-audio` (module, hard-listed in
   `config/local.conf`, autoloaded by udev) — card listed in
   `/proc/asound/cards`, `/dev/snd/midiC<n>D0` present.
3. OSS node: `snd-rawmidi` with `SND_OSSEMUL` — `/dev/midi<n>` present
   (this fragment).
4. Permissions: udev's default rule puts `sound` subsystem nodes in
   group `audio`; `mdmx-user` adds `user` to `audio`.
5. fish opens the node (`O_RDWR | O_NONBLOCK`).

### Quirks
* The OSS node of ALSA card 0 is named `/dev/midi`, not `/dev/midi0`
  (`sound/sound_core.c`); cards 1..n get `/dev/midi<n>`. fish still
  opens `/dev/midi`, but its card-type lookup uses `/dev/midi<n>`, so a
  desk that lands on card 0 is always treated as a plain X-Touch.
* fish enumerates desks once at startup. A desk plugged in later is
  picked up after fish is restarted.
* No new kernel module is produced by this fragment (the code lands in
  `soundcore`, `snd` and `snd-rawmidi`), so `IMAGE_INSTALL` is
  unchanged.
* On `linux-yocto` the config audit may report
  `CONFIG_SOUND_OSS_CORE` as a mismatch, because yocto-kernel-cache
  requests `=n` and `SND_OSSEMUL` selects it. That is expected.

