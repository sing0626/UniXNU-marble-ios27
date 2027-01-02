// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <IOKit/IOService.h>
#include <IOKit/IODeviceTreeSupport.h>
#include <IOKit/IOLocks.h>
#include <libkern/c++/OSData.h>
#include <libkern/c++/OSSymbol.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>
#include <string.h>
#include <sys/types.h>
#include <sys/kernel.h>
#include <sys/time.h>

extern "C" {
struct proc *current_proc(void);
int proc_pid(struct proc *);
void proc_name(int pid, char *buf, int size);
}

extern kmod_info_t g_kernel_kmod_info;
extern "C" void native_keyevents_static_init(void) __asm__("__GLOBAL__sub_I_NativeKeyStoreEvents.cpp");
extern "C" IOService *native_keyevents_allocate(void);
extern "C" bool native_root_block_has_data(void);
extern "C" int native_marble_data_volume(dev_t *device, char *path, size_t size);
extern "C" int32_t native_aks_keybag_load_slots(const uint8_t *slot0, const uint8_t *slot1) __attribute__((weak_import));
static uint32_t refusedOpens, openedClients, clientCalls;

#if defined(KERNEL) && !defined(NATIVE_AKS_HOST_TEST)
#include "NativeKeyStoreKeybagFile.h"
#define MARBLE_AKS_KEYBAG 1
#endif

static dev_t keybagDataDevice(void) {
#ifdef MARBLE_AKS_KEYBAG
    dev_t device = 0;
    char path[64];
    if (native_root_block_has_data() &&
        native_marble_data_volume(&device, path, sizeof(path)) && device != 0) {
        return device;
    }
#endif
    return 0;
}

extern "C" void native_keyevents_open_refused(void) { refusedOpens++; }
extern "C" bool native_aks_state_enabled(void) {
    unsigned enabled = 0;
    return PE_parse_boot_argn("sheng-aks", &enabled, sizeof(enabled)) && enabled == 1;
}
extern "C" uint32_t native_aks_lock_state(void) {
    unsigned state = 0;
    PE_parse_boot_argn("sheng-aks-sls", &state, sizeof(state));
    if (state > 7) state = 0;
    if (state == 0) return 0;
    // lockdownd requires sls=3 to advertise PasswordProtected=false for USB pairing.
    // Media/audio daemons (audiomxd, mediaserverd) query MobileKeyBag on manual lock
    // and permanently latch device_state.locked=1 under sls=3, blocking all audio/video.
    struct proc *process = current_proc();
    char name[32] = {};
    if (process) proc_name(proc_pid(process), name, sizeof(name));
    return strcmp(name, "lockdownd") == 0 ? state : 0;
}
extern "C" size_t native_aks_device_id(uint8_t *out, size_t capacity) {
    IORegistryEntry *chosen = IORegistryEntry::fromPath("/chosen", gIODTPlane);
    OSData *id = chosen ? OSDynamicCast(OSData, chosen->getProperty("unique-chip-id")) : nullptr;
    size_t n = 0;
    if (id && id->getLength() >= 8 && id->getLength() <= capacity) {
        const uint8_t *bytes = static_cast<const uint8_t *>(id->getBytesNoCopy());
        bool nonzero = false;
        for (unsigned i = 0; i < id->getLength(); ++i) { out[i] = bytes[i]; nonzero |= bytes[i] != 0; }
        if (nonzero) n = id->getLength();
    }
    if (chosen) chosen->release();
    return n;
}
// --- Software keybag (UniXNU AppleKeyStoreState keybag engine) ---------------
// The keybag engine needs the board to persist its two 4 KiB slots on the Data
// volume and to supply locking, time, scratch memory and copyin callbacks.
#ifdef MARBLE_AKS_KEYBAG
static IOLock *volatile gKeybagLock = nullptr;
static IOLock *keybagLockGet(void) {
    IOLock *lock = __atomic_load_n(&gKeybagLock, __ATOMIC_ACQUIRE);
    if (!lock) {
        IOLock *created = IOLockAlloc();
        if (!created) return nullptr;
        IOLock *expected = nullptr;
        if (__atomic_compare_exchange_n(&gKeybagLock, &expected, created, false,
                                        __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
            lock = created;
        } else {
            IOLockFree(created);
            lock = expected;
        }
    }
    return lock;
}
static bool keybagDataReady(void) {
    return keybagDataDevice() != 0;
}
extern "C" void native_aks_keybag_lock(void) {
    if (IOLock *lock = keybagLockGet()) IOLockLock(lock);
}
extern "C" void native_aks_keybag_unlock(void) {
    if (IOLock *lock = __atomic_load_n(&gKeybagLock, __ATOMIC_ACQUIRE)) IOLockUnlock(lock);
}
// Bind directly to XNU's _copyin symbol to avoid colliding with the copyin() fortify macro in libkern/copyio.h.
extern "C" int marble_xnu_copyin(uint64_t uaddr, void *kaddr, size_t len) __asm__("_copyin") __attribute__((weak_import));
extern "C" int native_aks_keybag_copyin(uint64_t uaddr, void *dst, size_t len) {
    if (!dst || len == 0) return 0;
    if (!&marble_xnu_copyin) return 14;  // EFAULT
    return marble_xnu_copyin(uaddr, dst, len);
}
extern "C" uint64_t native_aks_keybag_now_seconds(void) {
    clock_sec_t sec = 0;
    clock_nsec_t nsec = 0;
    clock_get_system_nanotime(&sec, &nsec);
    return static_cast<uint64_t>(sec);
}
extern "C" void *native_aks_keybag_alloc_scratch(size_t bytes) {
    if (!bytes || bytes > (32u * 1024u * 1024u)) return nullptr;
    return IOMallocData(bytes);
}
extern "C" void native_aks_keybag_free_scratch(void *ptr, size_t bytes) {
    if (!ptr) return;
    if (bytes) {
        volatile uint8_t *p = static_cast<volatile uint8_t *>(ptr);
        for (size_t i = 0; i < bytes; ++i) p[i] = 0;
    }
    IOFreeData(ptr, bytes);
}
extern "C" bool native_aks_keybag_write_slot(uint32_t slotIndex, const uint8_t slotData[4096]) {
    if (!slotData || slotIndex > 1u) return false;
    const dev_t device = keybagDataDevice();
    if (!device) return false;
    return unixnu::aks_keybag_file::writeSlot(device, slotIndex, slotData) == 0;
}
static void keybagTryLoad(void) {
    static volatile uint32_t loaded = 0;
    if (__atomic_load_n(&loaded, __ATOMIC_ACQUIRE) != 0) return;
    if (!&native_aks_keybag_load_slots || !keybagDataReady()) return;
    uint32_t expected = 0;
    if (!__atomic_compare_exchange_n(&loaded, &expected, 1u, false,
                                     __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return;
    // Allocate the 8 KiB dual-slot buffer off the kernel stack.
    constexpr size_t kDual = unixnu::aks_keybag::kDualSlotBytes;
    uint8_t *buf = static_cast<uint8_t *>(IOMallocData(kDual));
    if (!buf) {
        __atomic_store_n(&loaded, 0u, __ATOMIC_RELEASE);
        return;
    }
    memset(buf, 0, kDual);
    int err = unixnu::aks_keybag_file::loadDualSlots(keybagDataDevice(), buf);
    if (err == 0 || err == ENOENT) {
        (void)native_aks_keybag_load_slots(buf, buf + unixnu::aks_keybag::kSlotSize);
    } else {
        // Any non-ENOENT error (e.g. bad permissions/device/read failure) leaves keybag uninitialized/closed.
        __atomic_store_n(&loaded, 2u, __ATOMIC_RELEASE);
    }
    native_aks_keybag_free_scratch(buf, kDual);
}
#else
extern "C" void native_aks_keybag_lock(void) {}
extern "C" void native_aks_keybag_unlock(void) {}
extern "C" int native_aks_keybag_copyin(uint64_t, void *, size_t) { return 14; }
extern "C" uint64_t native_aks_keybag_now_seconds(void) { return 0; }
extern "C" void *native_aks_keybag_alloc_scratch(size_t) { return nullptr; }
extern "C" void native_aks_keybag_free_scratch(void *, size_t) {}
extern "C" bool native_aks_keybag_write_slot(uint32_t, const uint8_t *) { return false; }
static void keybagTryLoad(void) {}
#endif
// Software keybag mode: enabled by default so the system reports "no passcode"
// (sls=3) until one is set. aks-keybag=0 disables it for diagnosis.
extern "C" int native_aks_keybag_enabled(void) {
    static int cached = -2;
    if (cached == -2) {
        int mode = 1;
        unsigned value = 0;
        if (PE_parse_boot_argn("aks-keybag", &value, sizeof(value)))
            mode = (value != 0) ? 1 : 0;
        cached = mode;
    }
    return cached;
}
extern "C" int native_aks_passcode_reset(void) {
    static int cached = -2;
    if (cached == -2) {
        int mode = 0;
        unsigned value = 0;
        if (PE_parse_boot_argn("passcode-reset", &value, sizeof(value)))
            mode = (value != 0) ? 1 : 0;
        cached = mode;
    }
    return cached;
}
extern "C" void native_aks_opened(void) { openedClients++; keybagTryLoad(); }
extern "C" void native_aks_call(uint32_t, int32_t) { clientCalls++; }
extern "C" void native_keyevents_report(char *out, unsigned size) {
    snprintf(out, size, "KeyStoreEvents refused=%u opened=%u calls=%u", refusedOpens, openedClients, clientCalls);
}

extern "C" void native_keyevents_start(void) {
    unsigned enabled = 0;
    if (!PE_parse_boot_argn("offline-key-events", &enabled, sizeof(enabled)) || enabled != 1) return;
    if (!native_root_block_has_data()) panic("RootStage: KeyStoreEvents Data volume unavailable");
    const OSSymbol *name = OSSymbol::withCString("AppleKeyStore");
    bool present = name && OSMetaClass::getMetaClassWithName(name);
    OSSafeReleaseNULL(name);
    if (present) panic("RootStage: AppleKeyStore class already registered");
    IOService *provider = IOService::getResourceService();
    void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!handle) panic("RootStage: KeyStoreEvents metaclass registration unavailable");
    native_keyevents_static_init();
    kern_return_t status = OSMetaClass::postModLoad(handle);
    if (status) panic("RootStage: KeyStoreEvents metaclass registration failed %x", status);
    IOService *service = native_keyevents_allocate();
    if (!service || !service->init() || !service->attach(provider) || !service->start(provider))
        panic("RootStage: KeyStoreEvents start failed");
    IOLog("RootStage: KeyStoreEvents published, state client=%u\n", native_aks_state_enabled());
}
