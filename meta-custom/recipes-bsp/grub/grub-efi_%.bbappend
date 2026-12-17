# Fix "cannot link at address 0x2000" during do_configure on
# Yocto Walnascar.
#
# Walnascar pins poky to binutils 2.44 (poky/meta/recipes-devtools/
# binutils/binutils_2.44.bb), whose linker defaults to producing PIE
# output. grub-efi 2.12's configure test "whether x86_64-poky-linux-
# objcopy works for absolute addresses" issues:
#
#   gcc -nostdlib -Wl,-N -Wl,-Ttext,0x2000 conftest.o -o conftest.exec
#
# Without -no-pie in the link flags, binutils 2.44 rejects the result
# with "PHDR segment not covered by LOAD segment" and configure
# fails with "cannot link at address 0x2000; ERROR: configure failed",
# taking the whole image build down. We only noticed on a full
# `make clean` rebuild because every successful build had the pre-2.44
# sstate for grub-efi cached, which masked the regression — CI would
# hit this the first time its sstate-cache rotated.
#
# TARGET_LDFLAGS ends up exported as LDFLAGS to the configure script
# (base.bbclass handles it), so appending -no-pie here reaches both
# the configure-time link probes and the eventual module/image link
# commands. GRUB needs non-PIE output anyway (it's a bootloader, it
# cares about fixed load addresses), so this is strictly a correction.
#
# Scoped to grub-efi via this bbappend — no other recipe sees the
# flag change.
TARGET_LDFLAGS:append = " -no-pie"
