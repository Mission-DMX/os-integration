# Shared config fragments + defconfig for every kernel provider this
# image can select. The image targets two MACHINEs today:
#   * qemux86-64 for local Makefile-driven QEMU testing — uses the
#                upstream poky `linux-yocto` recipe.
#   * intel-skylake-64 for CI deploy builds to real Intel hardware —
#                      meta-intel sets PREFERRED_PROVIDER_virtual/kernel
#                      to `linux-intel`.
# Historically only the linux-yocto bbappend carried our defconfig +
# hid-usb.cfg/intel-gpu.cfg/rauc-verity.cfg fragments, so switching to
# intel-skylake-64 silently dropped every fix (notably the HID stack
# and xe driver) from the deploy image. Pulling the common chunk into
# this .inc and `require`-ing it from both bbappends keeps the two
# providers in lockstep.
SRC_URI += "file://defconfig"
KERNEL_DEFCONFIG = "${WORKDIR}/defconfig"
FILESEXTRAPATHS:prepend := "${THISDIR}/files:"

# Per-concern config fragments. linux-yocto's kern-tools pipeline merges
# anything from SRC_URI whose basename ends in .cfg into .config after
# the defconfig load. Keeps additions discoverable (one file per topic)
# instead of hiding them inside the 676-line defconfig.
SRC_URI += "file://rauc-verity.cfg"
SRC_URI += "file://hid-usb.cfg"
SRC_URI += "file://intel-gpu.cfg"

# The Intel Xe GPU driver generates xe_wa_oob.h with a hardcoded build path.
# This is a known upstream issue; skip the buildpaths QA check for the -src package.
INSANE_SKIP:${PN}-src += "buildpaths"
