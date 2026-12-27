SUMMARY = "First-launch configurator for keyboard layout, timezone, and touchscreen mapping"
DESCRIPTION = "Autostarted by sway via /etc/sway/config.d. Reads \
~/.config/console-settings.ini for the saved xkb layout/variant, system \
timezone, and the touch panel assigned to each monitor; when complete and \
the attached monitors and panels are the calibrated ones it pushes the \
keyboard layout into sway via i3ipc, verifies the touch mapping and exits. \
Otherwise it opens a GTK3 wizard that asks only for what is missing: a \
layout dropdown parsed from xkb's base.lst and a timezone dropdown, and/or \
a per-monitor 'tap-here' calibrator anchored with gtk-layer-shell whose \
device identification is done via evdev. All touch panels are the same USB \
model, so sway's vendor:product:name identifier cannot address one of \
them; each panel (udev ID_PATH) instead gets a libinput calibration matrix \
through a udev rule, written by a pkexec helper, that confines it to its \
monitor's rectangle in the output layout. The rootfs is read-only, so the \
rules are stored under /var/lib/console-settings/ (bind-mounted from \
userdata) and copied to /run/udev/rules.d by console-settings-touch.service \
before sway starts."

LICENSE = "BSD-3-Clause"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/BSD-3-Clause;md5=550794465ba0ec5312d6919e203a55f9"

S = "${UNPACKDIR}"

SRC_URI = " \
    file://console-settings-daemon.py \
    file://install-touch-rules \
    file://console-settings-touch.service \
    file://waybar-ipaddr \
    file://60-console-settings.conf \
    file://50-console-settings.rules \
    file://console-settings-tmpfiles.conf \
"

inherit allarch features_check systemd

# wayland + gobject-introspection[-data] for the GTK3 wizard; polkit for
# the pkexec helper that writes /var/lib/console-settings/ and /run/udev.
REQUIRED_DISTRO_FEATURES = "wayland polkit gobject-introspection gobject-introspection-data"

# Runtime chain:
#   * python3-pygobject + gtk+3 + gtk-layer-shell + gobject-introspection
#                        — GTK3 overlay windows anchored per-output via
#                          zwlr_layer_shell (required because xdg-shell
#                          clients can't bind themselves to a specific
#                          sway output).
#   * python-i3ipc       — talks to sway over $SWAYSOCK for get_outputs
#                          (layout, monitor identity), get_inputs (the
#                          calibration matrices libinput is using) and
#                          the keyboard layout commands.
#   * python3-pyudev + python3-evdev
#                        — identifying touch events by the firing
#                          /dev/input/eventN at wizard time (sway's IPC
#                          identifier collapses on duplicate models).
#                          The `user` is already in the input group via
#                          mdmx-user, so no root/udev-rules handling here.
#   * xkeyboard-config   — ships /usr/share/X11/xkb/rules/base.lst, which
#                          the wizard parses to populate the layout combo.
#   * libinput + sway    — libinput reads the per-panel calibration
#                          matrix from udev when sway opens the device.
#   * udev               — udevadm, used by the helper to reload the
#                          rules and re-evaluate the input devices.
#   * polkit             — enforces the JS rule shipped here.
#   * systemd            — provides timedatectl (used read-only for
#                          list-timezones to populate the wizard dropdown
#                          and show --property=Timezone as a fallback for
#                          the current-zone lookup), systemctl for the
#                          helper's sway.service restart, and the unit
#                          that re-applies the rules at boot. The
#                          set-timezone path is unused on this image —
#                          the rootfs is RO so timedate1 can't rewrite
#                          /etc/localtime; the saved zone travels via
#                          the TZ env var set by sway-autostart's
#                          mdmx-tz.sh instead.
#   * tzdata             — /usr/share/zoneinfo so timedatectl list-timezones
#                          and $TZ lookups resolve zone names (yocto
#                          installs tzdata-core by default on systemd
#                          distros but keep it explicit).
RDEPENDS:${PN} = " \
    python3-core \
    python3-pygobject \
    python3-pyudev \
    python3-evdev \
    python-i3ipc \
    gtk+3 \
    gtk-layer-shell \
    gobject-introspection \
    polkit \
    xkeyboard-config \
    libinput \
    sway \
    systemd \
    udev \
    tzdata \
    ttf-dejavu-sans \
    ttf-hack \
    python3-netclient \
    python3-compression \
    python3-threading \
    fontconfig-utils \
    cabextract \
    iproute2 \
"
# iproute2 powers the waybar-ipaddr helper installed below (needs
# `ip -json addr show`). Belongs here rather than in sway-autostart
# because the script ships with this recipe.
# ttf-hack / python3-netclient+compression+threading / fontconfig-utils /
# cabextract back the optional first-boot font download page. The daemon
# fetches tarballs into ~/.local/share/fonts/<group>/ and runs fc-cache;
# cabextract handles Microsoft's .exe self-extracting cabs for the Core
# Fonts row. ttf-hack is listed here (rather than only via foot's RDEPEND)
# so the wizard's own GTK windows can also render in Hack when the user
# selects a non-latin keyboard layout before the fonts page has run.

do_install() {
    install -d ${D}${bindir}
    install -m 0755 ${S}/console-settings-daemon.py ${D}${bindir}/console-settings-daemon

    # libexec: the udev-rules writer is not user-facing — same reasoning
    # as mdmx-updater's install helper. Hiding it under /usr/libexec keeps
    # it off $PATH; the polkit rule only grants pkexec on this exact path.
    install -d ${D}${libexecdir}/console-settings-daemon
    install -m 0755 ${S}/install-touch-rules \
        ${D}${libexecdir}/console-settings-daemon/install-touch-rules

    # Re-applies the persisted rules before sway starts; /run/udev is a
    # tmpfs and /etc/udev is on the read-only rootfs.
    install -d ${D}${systemd_system_unitdir}
    install -m 0644 ${S}/console-settings-touch.service \
        ${D}${systemd_system_unitdir}/console-settings-touch.service

    # waybar's custom/ipaddr module execs this on every poll interval.
    # Same libexec dir as install-touch-rules — the script is not a
    # user-facing command, just a status-bar data source.
    install -m 0755 ${S}/waybar-ipaddr \
        ${D}${libexecdir}/console-settings-daemon/waybar-ipaddr

    install -d ${D}${sysconfdir}/sway/config.d
    install -m 0644 ${S}/60-console-settings.conf \
        ${D}${sysconfdir}/sway/config.d/60-console-settings.conf

    # Vendor polkit location — the rationale under console-menu_1.0.bb:67-78
    # applies verbatim: /etc/polkit-1/rules.d is chmod 0700 polkitd:root
    # and claiming it 0755 root:root would collide at do_rootfs.
    install -d -m 0755 ${D}${datadir}/polkit-1/rules.d
    install -m 0644 ${S}/50-console-settings.rules \
        ${D}${datadir}/polkit-1/rules.d/50-console-settings.rules

    # No /etc/libinput/local-overrides.quirks symlink any more: libinput
    # has no quirk that renames a device, it rejected the generated file
    # and then disabled every quirk it ships. The helper deletes a file
    # left behind in /var/lib/console-settings/ by older images.

    # tmpfiles.d entry lives under /usr/lib/tmpfiles.d (vendor location,
    # read by systemd-tmpfiles alongside /etc/tmpfiles.d) so we don't
    # claim a path under RO /etc.
    install -d ${D}${nonarch_libdir}/tmpfiles.d
    install -m 0644 ${S}/console-settings-tmpfiles.conf \
        ${D}${nonarch_libdir}/tmpfiles.d/console-settings.conf
}

FILES:${PN} = " \
    ${bindir}/console-settings-daemon \
    ${libexecdir}/console-settings-daemon/install-touch-rules \
    ${libexecdir}/console-settings-daemon/waybar-ipaddr \
    ${sysconfdir}/sway/config.d/60-console-settings.conf \
    ${systemd_system_unitdir}/console-settings-touch.service \
    ${datadir}/polkit-1/rules.d/50-console-settings.rules \
    ${nonarch_libdir}/tmpfiles.d/console-settings.conf \
"

SYSTEMD_PACKAGES = "${PN}"
SYSTEMD_SERVICE:${PN} = "console-settings-touch.service"
SYSTEMD_AUTO_ENABLE = "enable"
