# Shared config fragments for every kernel provider this image can
# select. Two MACHINEs today:
#   * qemux86-64 for local Makefile-driven QEMU testing — uses the
#                upstream poky `linux-yocto` recipe.
#   * intel-skylake-64 for CI deploy builds to real Intel hardware —
#                      meta-intel sets PREFERRED_PROVIDER_virtual/kernel
#                      to `linux-intel`.
# Historically only linux-yocto's bbappend carried our fragments, so
# switching to intel-skylake-64 silently dropped every fix. Pulling the
# common chunk here keeps the providers in lockstep.
#
# IMPORTANT: this file does NOT set KERNEL_DEFCONFIG or ship our custom
# `defconfig`. That belongs only in linux-yocto_%.bbappend. Our defconfig
# was captured via `make savedefconfig` against linux-yocto on qemux86-64
# — the savedefconfig format omits every symbol that was at its Kconfig
# default. When the same minimal file is handed to linux-intel for a
# real Intel platform, dozens of defaults (VT_CONSOLE, SIGNALFD, TIMERFD,
# PCI_QUIRKS, MULTIUSER, FILE_LOCKING, …) resolve differently and come
# out `# not set`, which among other things crashes systemd-udevd and
# wedges early boot. linux-intel's own vendor defconfig already carries
# the full Intel-hardware baseline, so it stays untouched and the
# .cfg fragments below add ONLY our project-specific deltas on top.
FILESEXTRAPATHS:prepend := "${THISDIR}/files:"

# Per-concern config fragments. linux-yocto's kern-tools pipeline merges
# anything from SRC_URI whose basename ends in .cfg into .config after
# the defconfig load. Keeps additions discoverable (one file per topic)
# instead of hiding them inside the 676-line defconfig.
SRC_URI += "file://rauc-verity.cfg"
SRC_URI += "file://hid-usb.cfg"
SRC_URI += "file://intel-gpu.cfg"
SRC_URI += "file://platform-x86-intel.cfg"
SRC_URI += "file://usb-midi.cfg"

# The Intel Xe GPU driver generates xe_wa_oob.h with a hardcoded build path.
# This is a known upstream issue; skip the buildpaths QA check for the -src package.
INSANE_SKIP:${PN}-src += "buildpaths"
