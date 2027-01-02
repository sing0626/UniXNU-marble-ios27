// SPDX-License-Identifier: BSD-2-Clause-Patent
// Optional runtime bridge to load ElleKit/PreferenceLoader from the rootless
// bootstrap (/var/jb/usr/lib/TweakLoader.dylib) via dlopen so missing or
// disabled bootstrap files can never abort SpringBoard or Preferences at dyld time.
#include <dlfcn.h>
#include <stdlib.h>
#include <unistd.h>

static int non_empty_env(const char *name)
{
    const char *v = getenv(name);
    return v && v[0] && !(v[0] == '0' && v[1] == '\0');
}

__attribute__((constructor))
static void marble_tweak_bridge_init(void)
{
    if (non_empty_env("DISABLE_TWEAKS") || non_empty_env("_MSSafeMode"))
        return;
    // Emergency kill-switch: create either file via SSH to bypass all tweaks.
    if (access("/private/var/jb/.disable_tweaks", F_OK) == 0 ||
        access("/private/var/jb.app/.disable_tweaks", F_OK) == 0)
        return;
    static const char *const kLoader = "/var/jb/usr/lib/TweakLoader.dylib";
    if (access(kLoader, R_OK) != 0)
        return;
    (void)dlopen(kLoader, RTLD_NOW | RTLD_GLOBAL);
}
