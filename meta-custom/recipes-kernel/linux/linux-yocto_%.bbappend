# linux-yocto is the kernel provider for qemux86-64 (local Makefile-
# driven QEMU testing). Our custom defconfig was captured against this
# exact kernel + MACHINE combination via `make savedefconfig`, so it's
# the right base here and we keep it as KERNEL_DEFCONFIG. The .cfg
# fragments in mdmx-kernel.inc layer project-specific tweaks on top.
#
# linux-intel (used on intel-skylake-64 for deploy) deliberately does
# NOT pick this defconfig up — see mdmx-kernel.inc for the long form of
# that rationale.
require mdmx-kernel.inc

SRC_URI += "file://defconfig"
KERNEL_DEFCONFIG = "${WORKDIR}/defconfig"
