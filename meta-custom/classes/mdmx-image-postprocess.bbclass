# Image rootfs post-processing for MissionDMX. Applied via
# `IMAGE_CLASSES += "mdmx-image-postprocess"` in local.conf so only image
# recipes inherit it (INHERIT globally would try to add DEPENDS to every
# recipe, including natives, which is wrong).
#
# Runs at rootfs assembly time (after all packages are installed) and:
#   1. Copies the deployed initramfs cpio.gz into /boot/initrd inside the
#      rootfs so GRUB can load it via `initrd /boot/initrd` from the
#      selected slot's rootfs. Skipped for the initramfs image itself
#      (PN == INITRAMFS_IMAGE) — the cpio.gz doesn't exist yet during
#      its own do_rootfs, and shipping an initrd inside an initrd would
#      be circular anyway.
#   2. Replaces the plain /etc/motd shipped by base-files with a symlink
#      to /var/motd. /var is bind-mounted from the userdata partition
#      by the initramfs firstboot module, so the MOTD survives firmware
#      updates and stays writable even if the root filesystem is later
#      remounted read-only. Skipped when the image has no /etc/motd
#      (i.e. no base-files, e.g. initramfs).

# The main image's do_image_wic references ${DEPLOY_DIR_IMAGE}/grubenv
# via IMAGE_EFI_BOOT_FILES; declare an explicit build-time dep so the
# grubenv is present before wic runs. Setting WKS_FILE_DEPENDS_BOOTLOADERS
# in local.conf doesn't work because image_types_wic.bbclass overrides it
# per-arch during class inheritance.
DEPENDS:append = " mdmx-grubenv"
do_image_wic[depends] += "mdmx-grubenv:do_deploy"

# image_types_wic.bbclass only hashes the WKS file itself into
# do_image_wic's signature. The grub.cfg that `bootloader --configfile=`
# pulls in (via bootimg-efi) is NOT tracked, so editing mdmx-grub.cfg
# leaves do_image_wic's sstate hash unchanged and bitbake reuses an old
# wic with the stale config — producing "I rebuilt but it still has the
# bug" surprises. bb.utils.which searches BBPATH (which includes this
# layer) for the file and returns the absolute path.
do_image_wic[file-checksums] += "${@bb.utils.which(d.getVar('BBPATH'), 'wic/mdmx-grub.cfg')}:True"
do_image_wic[file-checksums] += "${@bb.utils.which(d.getVar('BBPATH'), 'wic/mdmx-grub-debug.cfg')}:True"

# mdmx-ab.wks.in rawcopies ${IMAGE_LINK_NAME}.ext4 into the rootfsB
# partition. do_image_ext4 and do_image_wic are peers under the image
# recipe and bitbake runs them in parallel by default, so without this
# explicit ordering wic can open() the deploy-dir ext4 before it has
# been written. IMAGE_TYPEDEP only adds compile-time DEPENDS, not task
# ordering, so a task-level [depends] is required.
do_image_wic[depends] += "${PN}:do_image_ext4"

mdmx_install_initrd () {
    # Never install the initrd into the initramfs image itself — the
    # cpio.gz being packaged doesn't exist yet during our own do_rootfs
    # (we're the recipe that produces it), and shipping an initrd inside
    # an initrd is nonsensical anyway. Earlier this was gated on
    # "no /boot dir", but something in the initramfs's package set now
    # creates an empty /boot which trips that heuristic and produces a
    # spurious warning. Keying off PN is exact.
    if [ "${PN}" = "${INITRAMFS_IMAGE}" ]; then
        return
    fi
    # Some minimal container images also lack /boot; keep the fallback
    # check so we don't try to install into a nonexistent directory.
    if [ ! -d ${IMAGE_ROOTFS}/boot ]; then
        return
    fi
    if [ ! -e ${DEPLOY_DIR_IMAGE}/${INITRAMFS_IMAGE}-${MACHINE}.cpio.gz ]; then
        # Historical behaviour was bbwarn — but a missing initrd silently
        # ships a rootfs that boots to a read-only /home (no firstboot
        # module runs → no userdata bind), and the mode is only noticed
        # at runtime after a RAUC install lands on slot B. Fail the build
        # loudly instead. The do_rootfs[depends] below guarantees the
        # cpio.gz IS deployed in time, so hitting this branch means the
        # initramfs image recipe itself failed or was stripped.
        bbfatal "mdmx_install_initrd: ${INITRAMFS_IMAGE}-${MACHINE}.cpio.gz missing under ${DEPLOY_DIR_IMAGE} — the initramfs image did not deploy"
    fi
    install -m 0644 ${DEPLOY_DIR_IMAGE}/${INITRAMFS_IMAGE}-${MACHINE}.cpio.gz ${IMAGE_ROOTFS}/boot/initrd
}

# Order mdmx-initramfs:do_image_complete BEFORE our do_rootfs so the
# cpio.gz is guaranteed deployed by the time mdmx_install_initrd runs.
# Without this, bitbake happily parallelises the two image builds and
# whether /boot/initrd ends up installed is a coin flip (observed:
# factory ext4 picks it up on one build, the next rebuild drops it; the
# RAUC bundle install then puts a no-initrd rootfs on slot B and the
# kernel boots there with no initramfs at all). Skip the dep on the
# initramfs image itself to avoid a self-referential depends.
python () {
    initramfs = d.getVar('INITRAMFS_IMAGE')
    if initramfs and d.getVar('PN') != initramfs:
        d.appendVarFlag('do_rootfs', 'depends', ' %s:do_image_complete' % initramfs)
    # Same ordering problem as the initramfs: mdmx_install_microcode
    # pulls microcode.cpio out of DEPLOY_DIR_IMAGE and would race
    # intel-microcode's do_deploy without an explicit task dep. Only
    # add the dep when the MACHINE actually enables intel-ucode — on
    # qemux86-64 intel-microcode isn't even in the build graph.
    if bb.utils.contains('MACHINE_FEATURES', 'intel-ucode', True, False, d):
        d.appendVarFlag('do_rootfs', 'depends', ' intel-microcode:do_deploy')
}

mdmx_install_microcode () {
    # Intel-only: copy the microcode CPIO deployed by the intel-microcode
    # recipe into /boot so GRUB can load it as a pre-initrd. The
    # linux-intel kernel on 12th/13th-gen (Alder/Raptor Lake) can trip
    # silent CPU hangs ("blinking underscore at 0,0 right after GRUB")
    # when it runs on factory microcode; the kernel's early-init CPIO
    # scanner picks up kernel/x86/microcode/GenuineIntel.bin from the
    # first initrd and applies updates before anything else runs.
    #
    # Skipped when MACHINE_FEATURES doesn't carry `intel-ucode`
    # (qemux86-64 and non-Intel targets), when we're building the
    # initramfs image itself, and when the rootfs has no /boot (some
    # minimal/container images). The do_rootfs[depends] below guarantees
    # the CPIO is deployed before we try to copy it.
    if [ "${PN}" = "${INITRAMFS_IMAGE}" ]; then
        return
    fi
    if [ ! -d ${IMAGE_ROOTFS}/boot ]; then
        return
    fi
    if ! ${@bb.utils.contains('MACHINE_FEATURES', 'intel-ucode', 'true', 'false', d)}; then
        return
    fi
    if [ ! -e ${DEPLOY_DIR_IMAGE}/microcode.cpio ]; then
        bbfatal "mdmx_install_microcode: MACHINE_FEATURES has intel-ucode but ${DEPLOY_DIR_IMAGE}/microcode.cpio is missing — intel-microcode:do_deploy didn't run?"
    fi
    install -m 0644 ${DEPLOY_DIR_IMAGE}/microcode.cpio ${IMAGE_ROOTFS}/boot/intel-ucode.img
}

mdmx_motd_symlink () {
    # Skip when /etc doesn't exist (initramfs images without base-files).
    if [ ! -d ${IMAGE_ROOTFS}${sysconfdir} ]; then
        return
    fi
    rm -f ${IMAGE_ROOTFS}${sysconfdir}/motd
    ln -sf /var/motd ${IMAGE_ROOTFS}${sysconfdir}/motd
}

# Pre-create mount points that the running system needs to write mounts onto.
# The rootfs is read-only at runtime (kernel boots with `ro`), so any mkdir
# attempted after switch_root — either by the initramfs firstboot moving
# /mnt/userdata into the rootfs, or by systemd creating /boot/efi from the
# fstab entry — would fail with EROFS. Creating these empty directories at
# rootfs assembly time is a build-time write that persists into the image.
mdmx_create_mountpoints () {
    if [ ! -d ${IMAGE_ROOTFS} ] || [ ! -e ${IMAGE_ROOTFS}/etc/fstab ]; then
        return
    fi
    install -d -m 0755 ${IMAGE_ROOTFS}/mnt/userdata
    install -d -m 0755 ${IMAGE_ROOTFS}/boot/efi
}

# Stamp the rootfs with its build timestamp. mdmx-updater on the target
# reads /etc/mdmx-build-timestamp and compares it against build_timestamp
# entries in the update server's manifest.json — anything strictly newer
# is a candidate for download. The lexical YYYYMMDDhhmmss format (matches
# bitbake's DATETIME) sorts identically to chronological order, so the
# comparison is a plain string test on both sides.
#
# The same value is also emitted as a deploy-dir sidecar so
# `make publish` can pick it up without having to peek inside the ext4;
# without the sidecar the publish flow would need `debugfs` (or worse, a
# root mount) to recover it, which we'd rather not require on the host.
# Skipped for images with no /etc (initramfs, minimal images).
mdmx_write_build_timestamp () {
    if [ ! -d ${IMAGE_ROOTFS}${sysconfdir} ]; then
        return
    fi
    printf '%s\n' "${DATETIME}" > ${IMAGE_ROOTFS}${sysconfdir}/mdmx-build-timestamp
    chmod 0644 ${IMAGE_ROOTFS}${sysconfdir}/mdmx-build-timestamp

    install -d ${DEPLOY_DIR_IMAGE}
    printf '%s\n' "${DATETIME}" > ${DEPLOY_DIR_IMAGE}/mdmx-build-timestamp
}
# DATETIME resolves per-task, so exclude it from vardeps — otherwise
# every wall-clock tick would appear as a signature change and burn the
# rootfs sstate cache without reason.
mdmx_write_build_timestamp[vardepsexclude] = "DATETIME"

# Persistent systemd journal. Default is Storage=auto — journald only
# persists if /var/log/journal exists, and nothing creates it today, so
# every reboot loses the previous session's logs. That's painful for
# post-mortem of background services like mdmx-sync-slot that run
# late in boot and can only be inspected after the fact. Setting
# Storage=persistent asks journald to create the directory itself; /var
# is already on the userdata partition (bind-mounted by the firstboot
# initramfs module), so the logs survive across reboots and across
# RAUC installs that replace the rootfs ext4. Skipped for images with
# no /etc (initramfs).
mdmx_persistent_journal () {
    if [ ! -d ${IMAGE_ROOTFS}${sysconfdir} ]; then
        return
    fi
    install -d -m 0755 ${IMAGE_ROOTFS}${sysconfdir}/systemd/journald.conf.d
    cat > ${IMAGE_ROOTFS}${sysconfdir}/systemd/journald.conf.d/50-mdmx-persistent.conf <<'EOF'
# Set by mdmx-image-postprocess.bbclass. Keep journald persistence on
# so background services (mdmx-sync-slot, the update timer, etc.) can
# be inspected after the fact instead of only via a live terminal.
[Journal]
Storage=persistent
EOF
    chmod 0644 ${IMAGE_ROOTFS}${sysconfdir}/systemd/journald.conf.d/50-mdmx-persistent.conf
}

# Mount the ESP at /boot/efi at boot. GRUB's grubenv lives there; without
# a real mount, every `rauc status mark-good`, every `grub-editenv set`,
# and the rauc-mark-good.service all fail with
#   grub-editenv: error: cannot open `/boot/efi/EFI/BOOT/grubenv.new':
#     No such file or directory
# because /boot/efi is an empty directory on the read-only rootfs. udev-
# extraconf had been racing to auto-mount it at /run/media/esp-vda1
# instead; adding this fstab entry both mounts it where rauc expects and
# makes mount.sh's "skip partitions already in /etc/fstab" branch fire,
# so the automount under /run/media stops.
mdmx_sanitize_fstab () {
    # systemd-fstab-generator trips over base-files' stock /dev/root
    # line ("/dev/root / auto ro 1 0") on this image — fstype "auto"
    # has no .mount unit it can emit and modern generators fail the
    # whole pass rather than warn, printing
    #   systemd-fstab-generator failed with exit status 1.
    # in the boot log. The kernel already mounts / via
    # root=PARTLABEL=rootfsA on the cmdline, so the fstab entry is pure
    # legacy noise. Drop it entirely; every remaining stock entry
    # (proc, devpts, tmpfs /run, tmpfs /var/volatile) is either already
    # mounted by systemd before fstab runs or still valid.
    if [ ! -e ${IMAGE_ROOTFS}/etc/fstab ]; then
        return
    fi
    sed -i '/^\/dev\/root[[:space:]]/d' ${IMAGE_ROOTFS}/etc/fstab
}

mdmx_fstab_boot_efi () {
    if [ ! -d ${IMAGE_ROOTFS} ] || [ ! -e ${IMAGE_ROOTFS}/etc/fstab ]; then
        return
    fi
    if grep -q '/boot/efi' ${IMAGE_ROOTFS}/etc/fstab; then
        return
    fi
    cat >> ${IMAGE_ROOTFS}/etc/fstab <<'EOF'
# ESP (GRUB config + grubenv). nofail so the box still boots if the
# partition is missing on dev hardware; umask gives the user account
# group access without exposing anything world-readable.
PARTLABEL=esp   /boot/efi   vfat   defaults,nofail,umask=0007,uid=0,gid=0   0   2
EOF
}

# Mask systemd units that the base image enables but that always fail
# (or race) on this console. Both are symlinks to /dev/null, which
# systemd reads as "unit is masked — refuse to start it, even on
# dependency pull-in" — strictly stronger than `systemctl disable` and
# survives any subsequent preset re-enable. Scoped to image postprocess
# so it runs at rootfs assembly (after packages install the units) and
# survives into the shipped image.
mdmx_mask_failing_services () {
    if [ ! -d ${IMAGE_ROOTFS}/etc/systemd/system ]; then
        return
    fi
    # busybox-klogd reads /dev/kmsg to forward kernel messages to a
    # logger — but systemd-journald already claims /dev/kmsg on this
    # image (Storage=persistent, see mdmx_persistent_journal). Only one
    # reader is allowed; the busybox unit therefore starts, hits -EBUSY,
    # and lands in failed state on every boot. journald's log is the
    # authoritative one anyway.
    ln -sf /dev/null ${IMAGE_ROOTFS}/etc/systemd/system/busybox-klogd.service

    # systemd-networkd-wait-online blocks multi-user.target until EVERY
    # configured interface has a routable address, timing out at 2 min
    # when the box boots without a cable plugged in — a routine condition
    # on bench / installer hardware. The MissionDMX console doesn't need
    # the network up before login (DHCP continues in the background and
    # waybar's custom/ipaddr module reflects state once addresses land),
    # so block the unit so it stops failing noisily.
    ln -sf /dev/null ${IMAGE_ROOTFS}/etc/systemd/system/systemd-networkd-wait-online.service
}

ROOTFS_POSTPROCESS_COMMAND:append = " mdmx_install_initrd; mdmx_install_microcode; mdmx_motd_symlink; mdmx_create_mountpoints; mdmx_write_build_timestamp; mdmx_persistent_journal; mdmx_sanitize_fstab; mdmx_fstab_boot_efi; mdmx_mask_failing_services;"
