// SPDX-License-Identifier: BSD-2-Clause-Patent
// Root-only sysctl interface for Qualcomm-exact slot switching (b -> a) and cold reset.
// Included at the end of MarbleUfs.cpp after marble_ufs_stats_text.
extern "C" void native_marble_reboot_cold(void);
extern "C" bool marble_ufs_store_sync(void);

static bool slotCallerAllowed(void) {
  if (kauth_cred_issuser(kauth_cred_get())) return true;
  char nm[32] = {};
  proc_selfname(nm, sizeof(nm));
  return strcmp(nm, "SwitchToAndroid") == 0;
}

static IOLock *gSlotCtlLock = nullptr;
static bool gSlotCtlRegistered = false;
static char gSlotLastStatus[256] = "idle";

static constexpr uint32_t kSlotMagicDryRun = 0x44525930u;   // 'DRY0'
static constexpr uint32_t kSlotMagicAndroid = 0x414e4452u;  // 'ANDR'
static constexpr uint32_t kSlotMagicCold = 0x434f4c44u;     // 'COLD'
static constexpr size_t kSlotMaxTblBlocks = 4;              // 16 KiB >= 12 KiB (96*128)
static constexpr size_t kSlotMaxTblBytes = kSlotMaxTblBlocks * 4096u;

struct MarbleSlotBufs {
  uint8_t priHdr[4096];
  uint8_t bakHdr[4096];
  uint8_t priTbl[kSlotMaxTblBytes];
  uint8_t bakTbl[kSlotMaxTblBytes];
  uint8_t rbPriHdr[4096];
  uint8_t rbBakHdr[4096];
  uint8_t rbPriTbl[kSlotMaxTblBytes];
  uint8_t rbBakTbl[kSlotMaxTblBytes];
};

static int slotLoadAndValidateLun(uint8_t lun, uint64_t *outTotalBlocks, MarbleGptMeta *outMeta,
                                  uint8_t *priHdr, uint8_t *bakHdr, uint8_t *priTbl, uint8_t *bakTbl) {
  uint64_t cap = 0;
  if (slotReadCapacity4k(lun, &cap) != kIOReturnSuccess || cap < 64) return -101;
  if (outTotalBlocks) *outTotalBlocks = cap;
  if (slotRead4k(lun, 1, 1, priHdr) != kIOReturnSuccess) return -102;
  if (slotRead4k(lun, cap - 1, 1, bakHdr) != kIOReturnSuccess) return -103;
  const uint32_t pcnt = marbleSlotLe32(priHdr + 80);
  const uint64_t bakElba = marbleSlotLe64(bakHdr + 72);
  if (pcnt == 0 || pcnt > 128u) return kMarbleSlotBadGeometry;
  const uint32_t tblBlocks = (pcnt * 128u + 4095u) / 4096u;
  if (tblBlocks == 0 || tblBlocks > kSlotMaxTblBlocks) return kMarbleSlotBadGeometry;
  if (bakElba < cap - 32 || bakElba + tblBlocks > cap - 1) return kMarbleSlotBadGeometry;
  if (slotRead4k(lun, 2, tblBlocks, priTbl) != kIOReturnSuccess) return -104;
  if (slotRead4k(lun, bakElba, tblBlocks, bakTbl) != kIOReturnSuccess) return -105;
  return marbleSlotValidateGpt(priHdr, bakHdr, priTbl, bakTbl, tblBlocks * 4096u, outMeta);
}

static int slotWriteLunGpt(uint8_t lun, uint64_t cap, const MarbleGptMeta &meta,
                           const uint8_t *priHdr, const uint8_t *bakHdr, const uint8_t *tbl) {
  const uint64_t priMin = 1, priMax = 2 + meta.tblBlocks4k - 1;
  const uint64_t bakMin = meta.bakEntriesLba, bakMax = cap - 1;
  if (slotWrite4k(lun, 2, meta.tblBlocks4k, tbl, priMin, priMax) != kIOReturnSuccess) return -201;
  if (slotWrite4k(lun, 1, 1, priHdr, priMin, priMax) != kIOReturnSuccess) return -202;
  if (slotWrite4k(lun, meta.bakEntriesLba, meta.tblBlocks4k, tbl, bakMin, bakMax) != kIOReturnSuccess) return -203;
  if (slotWrite4k(lun, cap - 1, 1, bakHdr, bakMin, bakMax) != kIOReturnSuccess) return -204;
  if (slotSyncLun(lun) != kIOReturnSuccess) return -205;
  return 0;
}

static int slotRunOperation(bool commit) {
  MarbleSlotBufs *b = static_cast<MarbleSlotBufs *>(IOMalloc(sizeof(MarbleSlotBufs)));
  if (!b) return -ENOMEM;
  bzero(b, sizeof(*b));

  int rc = 0;
  uint32_t bootLun = 0;
  uint64_t sdaCap = 0, sdeCap = 0;
  MarbleGptMeta sdaMeta = {}, sdeMeta = {};
  MarbleSlotSwitchSummary sdaSum = {}, sdeSum = {};

  if (slotQueryAttr(false, 0x00, &bootLun) != kIOReturnSuccess) {
    snprintf(gSlotLastStatus, sizeof(gSlotLastStatus), "ERR read bBootLunEn");
    rc = EIO;
    goto out;
  }

  {
    int va = slotLoadAndValidateLun(0, &sdaCap, &sdaMeta, b->priHdr, b->bakHdr, b->priTbl, b->bakTbl);
    if (va != kMarbleSlotOk) {
      snprintf(gSlotLastStatus, sizeof(gSlotLastStatus), "ERR sda validate=%d", va);
      rc = EIO;
      goto out;
    }
    int sa = marbleSlotSwitchTableToA(b->priHdr, b->bakHdr, b->priTbl, sdaMeta.tblBlocks4k * 4096u,
                                      1u, "vbmeta_system", &sdaSum);
    if (sa != kMarbleSlotOk && sa != kMarbleSlotAlreadyA) {
      snprintf(gSlotLastStatus, sizeof(gSlotLastStatus), "ERR sda switch=%d", sa);
      rc = EIO;
      goto out;
    }
    if (commit && sa == kMarbleSlotOk) {
      int wa = slotWriteLunGpt(0, sdaCap, sdaMeta, b->priHdr, b->bakHdr, b->priTbl);
      if (wa != 0) {
        snprintf(gSlotLastStatus, sizeof(gSlotLastStatus), "ERR sda write=%d", wa);
        rc = EIO;
        goto out;
      }
      int rva = slotLoadAndValidateLun(0, nullptr, nullptr, b->rbPriHdr, b->rbBakHdr, b->rbPriTbl, b->rbBakTbl);
      if (rva != kMarbleSlotOk ||
          marbleSlotLe32(b->rbPriHdr + 88) != sdaSum.newEntriesCrc ||
          marbleSlotLe32(b->rbBakHdr + 16) != sdaSum.newBakHeaderCrc) {
        snprintf(gSlotLastStatus, sizeof(gSlotLastStatus), "ERR sda readback=%d", rva);
        rc = EIO;
        goto out;
      }
    }

    int ve = slotLoadAndValidateLun(4, &sdeCap, &sdeMeta, b->priHdr, b->bakHdr, b->priTbl, b->bakTbl);
    if (ve != kMarbleSlotOk) {
      snprintf(gSlotLastStatus, sizeof(gSlotLastStatus), "ERR sde validate=%d", ve);
      rc = EIO;
      goto out;
    }
    int se = marbleSlotSwitchTableToA(b->priHdr, b->bakHdr, b->priTbl, sdeMeta.tblBlocks4k * 4096u,
                                      26u, "boot", &sdeSum);
    if (se != kMarbleSlotOk && se != kMarbleSlotAlreadyA) {
      snprintf(gSlotLastStatus, sizeof(gSlotLastStatus), "ERR sde switch=%d", se);
      rc = EIO;
      goto out;
    }
    if (commit && se == kMarbleSlotOk) {
      int we = slotWriteLunGpt(4, sdeCap, sdeMeta, b->priHdr, b->bakHdr, b->priTbl);
      if (we != 0) {
        snprintf(gSlotLastStatus, sizeof(gSlotLastStatus), "ERR sde write=%d", we);
        rc = EIO;
        goto out;
      }
      int rve = slotLoadAndValidateLun(4, nullptr, nullptr, b->rbPriHdr, b->rbBakHdr, b->rbPriTbl, b->rbBakTbl);
      if (rve != kMarbleSlotOk ||
          marbleSlotLe32(b->rbPriHdr + 88) != sdeSum.newEntriesCrc ||
          marbleSlotLe32(b->rbBakHdr + 16) != sdeSum.newBakHeaderCrc) {
        snprintf(gSlotLastStatus, sizeof(gSlotLastStatus), "ERR sde readback=%d", rve);
        rc = EIO;
        goto out;
      }
    }

    uint32_t newBootLun = bootLun;
    if (commit && bootLun != 1u) {
      uint32_t want = 1u;
      if (slotQueryAttr(true, 0x00, &want) != kIOReturnSuccess ||
          slotQueryAttr(false, 0x00, &newBootLun) != kIOReturnSuccess ||
          newBootLun != 1u) {
        snprintf(gSlotLastStatus, sizeof(gSlotLastStatus), "ERR bBootLunEn %u->%u", bootLun, newBootLun);
        rc = EIO;
        goto out;
      }
    }

    snprintf(gSlotLastStatus, sizeof(gSlotLastStatus),
             "%s lun=%u->%u sda=%d/%08x->%08x sde=%d/%08x->%08x b54=%02x->%02x/%02x->%02x",
             commit ? "OK_COMMIT" : "OK_DRYRUN",
             bootLun, commit ? newBootLun : 1u,
             sa, sdaMeta.entriesCrc, (sa == kMarbleSlotOk ? sdaSum.newEntriesCrc : sdaMeta.entriesCrc),
             se, sdeMeta.entriesCrc, (se == kMarbleSlotOk ? sdeSum.newEntriesCrc : sdeMeta.entriesCrc),
             sdeSum.keyByte54ABefore, sdeSum.keyByte54AAfter,
             sdeSum.keyByte54BBefore, sdeSum.keyByte54BAfter);
  }

out:
  IOFree(b, sizeof(*b));
  return rc;
}

static int handleMarbleSlotInfo SYSCTL_HANDLER_ARGS {
  if (!slotCallerAllowed()) return EPERM;
  if (req->newptr || !gSlotCtlLock) return EINVAL;
  char text[384];
  IOLockLock(gSlotCtlLock);
  uint32_t bootLun = 0;
  uint64_t sdaCap = 0, sdeCap = 0;
  MarbleGptMeta sdaMeta = {}, sdeMeta = {};
  int lunRc = (slotQueryAttr(false, 0x00, &bootLun) == kIOReturnSuccess) ? 0 : -1;
  uint8_t *priHdr = static_cast<uint8_t *>(IOMalloc(4096));
  uint8_t *bakHdr = static_cast<uint8_t *>(IOMalloc(4096));
  uint8_t *priTbl = static_cast<uint8_t *>(IOMalloc(kSlotMaxTblBytes));
  uint8_t *bakTbl = static_cast<uint8_t *>(IOMalloc(kSlotMaxTblBytes));
  int sdaRc = -1, sdeRc = -1;
  if (priHdr && bakHdr && priTbl && bakTbl) {
    sdaRc = slotLoadAndValidateLun(0, &sdaCap, &sdaMeta, priHdr, bakHdr, priTbl, bakTbl);
    sdeRc = slotLoadAndValidateLun(4, &sdeCap, &sdeMeta, priHdr, bakHdr, priTbl, bakTbl);
  }
  if (priHdr) IOFree(priHdr, 4096);
  if (bakHdr) IOFree(bakHdr, 4096);
  if (priTbl) IOFree(priTbl, kSlotMaxTblBytes);
  if (bakTbl) IOFree(bakTbl, kSlotMaxTblBytes);
  snprintf(text, sizeof(text),
           "lun=%u(%d) sda=%d/cap=%llu/ecrc=%08x sde=%d/cap=%llu/ecrc=%08x last=[%s]",
           bootLun, lunRc,
           sdaRc, (unsigned long long)sdaCap, sdaMeta.entriesCrc,
           sdeRc, (unsigned long long)sdeCap, sdeMeta.entriesCrc,
           gSlotLastStatus);
  IOLockUnlock(gSlotCtlLock);
  return SYSCTL_OUT(req, text, strlen(text) + 1);
}

static int handleMarbleSetSlotA SYSCTL_HANDLER_ARGS {
  if (!slotCallerAllowed()) return EPERM;
  if (!req->newptr || req->newlen != sizeof(uint32_t) || req->oldptr || !gSlotCtlLock) return EINVAL;
  uint32_t magic = 0;
  int rc = SYSCTL_IN(req, &magic, sizeof(magic));
  if (rc) return rc;
  if (magic != kSlotMagicDryRun && magic != kSlotMagicAndroid) return EINVAL;
  IOLockLock(gSlotCtlLock);
  rc = slotRunOperation(magic == kSlotMagicAndroid);
  IOLockUnlock(gSlotCtlLock);
  return rc;
}

static int handleMarbleColdReboot SYSCTL_HANDLER_ARGS {
  if (!slotCallerAllowed()) return EPERM;
  if (!req->newptr || req->newlen != sizeof(uint32_t) || req->oldptr || !gSlotCtlLock) return EINVAL;
  uint32_t magic = 0;
  int rc = SYSCTL_IN(req, &magic, sizeof(magic));
  if (rc) return rc;
  if (magic != kSlotMagicCold) return EINVAL;
  (void)marble_ufs_store_sync();
  native_marble_reboot_cold();
  return 0;
}

SYSCTL_OID_MANUAL(_kern, OID_AUTO, marble_slot_info,
    CTLTYPE_STRING | CTLFLAG_RD | CTLFLAG_ANYBODY | CTLFLAG_LOCKED, 0, 0, handleMarbleSlotInfo, "A", "Marble A/B GPT & boot LUN status");
SYSCTL_OID_MANUAL(_kern, OID_AUTO, marble_set_slot_a,
    CTLTYPE_INT | CTLFLAG_WR | CTLFLAG_ANYBODY | CTLFLAG_LOCKED, 0, 0, handleMarbleSetSlotA, "IU", "Switch slot b->a (DRY0/ANDR)");
SYSCTL_OID_MANUAL(_kern, OID_AUTO, marble_cold_reboot,
    CTLTYPE_INT | CTLFLAG_WR | CTLFLAG_ANYBODY | CTLFLAG_LOCKED, 0, 0, handleMarbleColdReboot, "IU", "Clean cold reboot (COLD)");

static void marbleSlotCtlRegister() {
  if (gSlotCtlRegistered) return;
  gSlotCtlLock = IOLockAlloc();
  if (!gSlotCtlLock) return;
  sysctl_register_oid(&sysctl__kern_marble_slot_info);
  sysctl_register_oid(&sysctl__kern_marble_set_slot_a);
  sysctl_register_oid(&sysctl__kern_marble_cold_reboot);
  gSlotCtlRegistered = true;
  (void)slotRunOperation(false);  // read-only dry-run at boot
}
