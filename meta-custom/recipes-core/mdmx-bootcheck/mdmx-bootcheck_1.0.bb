SUMMARY = "Reset A/B boot try counter after a healthy boot"
DESCRIPTION = "Redundant companion to meta-rauc's rauc-mark-good.service. \
A systemd oneshot wired into multi-user.target invokes 'rauc status \
mark-good booted' (keeping both /var/lib/rauc state and grubenv TRY \
counters in sync), and falls back to direct grub-editenv manipulation \
if the rauc call fails — useful if the rauc D-Bus service isn't \
reachable on a given boot. graphical.target is NOT used; this image \
has no display manager, so that target is never activated and any \
unit wired into it silently never runs."

LICENSE = "BSD-3-Clause"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/BSD-3-Clause;md5=550794465ba0ec5312d6919e203a55f9"

S = "${UNPACKDIR}"

SRC_URI = " \
    file://mdmx-bootcheck.sh \
    file://mdmx-bootcheck.service \
"

inherit allarch systemd

# rauc provides the preferred `rauc status mark-good booted` path that
# keeps /var/lib/rauc/* and grubenv in sync. grub-editenv is still a
# dep for the legacy fallback branch (and for the unrelated factory
# grubenv tooling).
RDEPENDS:${PN} = "grub-editenv rauc"

do_install() {
    install -d ${D}${sbindir}
    install -m 0755 ${S}/mdmx-bootcheck.sh ${D}${sbindir}/mdmx-bootcheck.sh

    install -d ${D}${systemd_system_unitdir}
    install -m 0644 ${S}/mdmx-bootcheck.service ${D}${systemd_system_unitdir}/mdmx-bootcheck.service
}

SYSTEMD_PACKAGES = "${PN}"
SYSTEMD_SERVICE:${PN} = "mdmx-bootcheck.service"
SYSTEMD_AUTO_ENABLE = "enable"

FILES:${PN} = " \
    ${sbindir}/mdmx-bootcheck.sh \
    ${systemd_system_unitdir}/mdmx-bootcheck.service \
"
