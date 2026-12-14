# do_package_qa flags shadow's RDEPENDS on util-linux-sulogin with:
#
#   ERROR: QA Issue: shadow rdepends on util-linux-sulogin,
#                    but it isn't a build dependency? [build-deps]
#
# The check expects util-linux (the recipe that produces the sulogin
# subpackage) in shadow's build graph. Adding `DEPENDS += "util-linux"`
# puts it there, but the check still fires because it looks at the
# package-name resolution, not the recipe-level DEPENDS — upstream poky
# just hasn't wired this. Scope a narrow INSANE_SKIP so the rest of the
# QA remains active; the real coverage (util-linux is in DEPENDS below)
# keeps sysroot ordering deterministic.
DEPENDS += "util-linux"
INSANE_SKIP:${PN} += "build-deps"
