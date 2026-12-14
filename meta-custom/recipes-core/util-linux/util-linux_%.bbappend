# util-linux 2.40.4's crypt() autoconf probe (configure.ac:969-1000)
# falls over on GCC 14+. The probe does an AC_LINK_IFELSE with a tiny
# `char *c = crypt("abc","pw");` program; HAVE_CRYPT_H gets defined by
# the preceding AC_CHECK_HEADERS([crypt.h]), but on the -lcrypt retry
# autoconf's confdefs replay drops the #define before the compile, so
# `crypt` is seen as implicitly declared. GCC 14 made both
# implicit-function-declaration and int-conversion hard errors by
# default, so the test aborts at compile instead of reaching the linker
# (where libxcrypt would have satisfied the symbol). The visible
# consequence is `configure: WARNING: crypt function not found; not
# building sulogin`, which leaves shadow's RDEPENDS on util-linux-
# sulogin unsatisfied and takes mdmx-initramfs do_rootfs down with it.
#
# Dropping these two checks back to warnings lets the probe link
# cleanly (-lcrypt resolves `crypt`), so the sulogin subpackage builds.
# Scoped to `_%.bbappend` so a future version bump still picks it up;
# scoped to class-target because the native build already works (its
# gcc doesn't surface these as errors).
CFLAGS:append:class-target = " -Wno-error=implicit-function-declaration -Wno-error=int-conversion"
