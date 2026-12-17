SUMMARY = "Autostart sway Wayland compositor on the graphical console at boot"
LICENSE = "BSD-3-Clause"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/BSD-3-Clause;md5=550794465ba0ec5312d6919e203a55f9"

S = "${UNPACKDIR}"

SRC_URI = " \
    file://sway.service \
    file://sway-launcher \
    file://sway-fallback-notify \
    file://pulseaudio.service \
    file://50-system-server.conf \
    file://40-mako.conf \
    file://50-waybar.conf \
    file://55-renderer-fallback.conf \
    file://60-keybindings.conf \
    file://61-windowmanagement.conf \
    file://waybar-config \
    file://waybar-style.css \
    file://sway-env.sh \
    file://mdmx-tz.sh \
"

inherit allarch systemd

# Both services are WantedBy=multi-user.target; pulseaudio.service orders
# itself Before=sway.service so the system-mode socket is up before any
# client sway spawns tries to connect.
SYSTEMD_SERVICE:${PN} = "sway.service pulseaudio.service"
SYSTEMD_AUTO_ENABLE = "enable"

# libnotify ships notify-send, which sway-fallback-notify shells out to
# when the GPU renderer fell back to pixman. mako is the sway-session
# notification daemon and is autostarted by 40-mako.conf.
RDEPENDS:${PN} = "sway xkeyboard-config waybar dbus mako locale-base-en-us pulseaudio-server mdmx-user console-menu console-settings-daemon osk-manager libnotify"

do_install() {
    install -d ${D}${systemd_system_unitdir}
    install -m 0644 ${S}/sway.service ${D}${systemd_system_unitdir}/
    install -m 0644 ${S}/pulseaudio.service ${D}${systemd_system_unitdir}/

    # ExecStart launcher + the user-session helper it hands off to. The
    # launcher is invoked by sway.service; the notify helper is execed
    # from sway's own config by 55-renderer-fallback.conf once the
    # fresh (possibly pixman-fallback) session is up.
    install -d ${D}${libexecdir}
    install -m 0755 ${S}/sway-launcher ${D}${libexecdir}/sway-launcher
    install -m 0755 ${S}/sway-fallback-notify ${D}${libexecdir}/sway-fallback-notify

    install -d ${D}${sysconfdir}/sway/config.d
    install -m 0644 ${S}/40-mako.conf ${D}${sysconfdir}/sway/config.d/
    install -m 0644 ${S}/50-waybar.conf ${D}${sysconfdir}/sway/config.d/
    install -m 0644 ${S}/55-renderer-fallback.conf ${D}${sysconfdir}/sway/config.d/
    install -m 0644 ${S}/60-keybindings.conf ${D}${sysconfdir}/sway/config.d/
    install -m 0644 ${S}/61-windowmanagement.conf ${D}${sysconfdir}/sway/config.d/

    install -d ${D}${sysconfdir}/sway/waybar
    install -m 0644 ${S}/waybar-config ${D}${sysconfdir}/sway/waybar/config
    install -m 0644 ${S}/waybar-style.css ${D}${sysconfdir}/sway/waybar/style.css

    install -d ${D}${sysconfdir}/profile.d
    install -m 0644 ${S}/sway-env.sh ${D}${sysconfdir}/profile.d/sway-env.sh
    install -m 0644 ${S}/mdmx-tz.sh ${D}${sysconfdir}/profile.d/mdmx-tz.sh

    # client.conf.d drop-in — libpulse reads /etc/pulse/client.conf and
    # then every *.conf in /etc/pulse/client.conf.d/ (pa_config_parse's
    # use_dot_d=true in src/pulse/client-conf.c). This points clients at
    # the system-mode socket; without it pactl under sway hits a stale
    # XDG runtime path and errors out with "Connection refused".
    install -d ${D}${sysconfdir}/pulse/client.conf.d
    install -m 0644 ${S}/50-system-server.conf ${D}${sysconfdir}/pulse/client.conf.d/
}

FILES:${PN} = " \
    ${systemd_system_unitdir}/sway.service \
    ${systemd_system_unitdir}/pulseaudio.service \
    ${libexecdir}/sway-launcher \
    ${libexecdir}/sway-fallback-notify \
    ${sysconfdir}/sway/config.d/40-mako.conf \
    ${sysconfdir}/sway/config.d/50-waybar.conf \
    ${sysconfdir}/sway/config.d/55-renderer-fallback.conf \
    ${sysconfdir}/sway/config.d/60-keybindings.conf \
    ${sysconfdir}/sway/config.d/61-windowmanagement.conf \
    ${sysconfdir}/sway/waybar/config \
    ${sysconfdir}/sway/waybar/style.css \
    ${sysconfdir}/profile.d/sway-env.sh \
    ${sysconfdir}/profile.d/mdmx-tz.sh \
    ${sysconfdir}/pulse/client.conf.d/50-system-server.conf \
"
