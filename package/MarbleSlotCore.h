// SPDX-License-Identifier: BSD-2-Clause-Patent
// Pure header-only GPT validator and Qualcomm-exact A/B slot switcher (b -> a)
// for POCO F5 / Redmi Note 12 Turbo (marble, SM7475).
// Compiled identically by host C++17 unit tests and the arm64e XNU kernel.
#pragma once
#include <stddef.h>
#include <stdint.h>
#include <string.h>

enum MarbleSlotStatus : int {
  kMarbleSlotOk = 0,
  kMarbleSlotAlreadyA = 1,
  kMarbleSlotBadMagic = -1,
  kMarbleSlotBadHeaderSize = -2,
  kMarbleSlotBadEntrySize = -3,
  kMarbleSlotBadGeometry = -4,
  kMarbleSlotBadPriHeaderCrc = -5,
  kMarbleSlotBadBakHeaderCrc = -6,
  kMarbleSlotBadEntriesCrc = -7,
  kMarbleSlotTableMismatch = -8,
  kMarbleSlotBadActiveState = -9,
  kMarbleSlotBadPairCount = -10,
  kMarbleSlotDuplicateName = -11,
  kMarbleSlotNonPairMutated = -12,
};

struct MarbleGptMeta {
  uint32_t headerSize;
  uint32_t priHeaderCrc;
  uint32_t bakHeaderCrc;
  uint32_t entriesCrc;
  uint64_t priMyLba;
  uint64_t priAltLba;
  uint64_t priEntriesLba;
  uint64_t bakMyLba;
  uint64_t bakAltLba;
  uint64_t bakEntriesLba;
  uint32_t entryCount;
  uint32_t entrySize;
  uint32_t tblBytes;
  uint32_t tblBlocks4k;
};

struct MarbleSlotSwitchSummary {
  unsigned pairsChanged;
  uint32_t oldPriHeaderCrc;
  uint32_t oldBakHeaderCrc;
  uint32_t oldEntriesCrc;
  uint32_t newPriHeaderCrc;
  uint32_t newBakHeaderCrc;
  uint32_t newEntriesCrc;
  uint8_t keyByte54ABefore;
  uint8_t keyByte54AAfter;
  uint8_t keyByte54BBefore;
  uint8_t keyByte54BAfter;
};

static inline uint32_t marbleSlotLe32(const uint8_t *p) {
  return uint32_t(p[0]) | (uint32_t(p[1]) << 8) | (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24);
}

static inline uint64_t marbleSlotLe64(const uint8_t *p) {
  return uint64_t(marbleSlotLe32(p)) | (uint64_t(marbleSlotLe32(p + 4)) << 32);
}

static inline void marbleSlotPutLe32(uint8_t *p, uint32_t v) {
  p[0] = uint8_t(v & 0xffu);
  p[1] = uint8_t((v >> 8) & 0xffu);
  p[2] = uint8_t((v >> 16) & 0xffu);
  p[3] = uint8_t((v >> 24) & 0xffu);
}

static inline uint32_t marbleSlotCrc32(const uint8_t *data, size_t len) {
  uint32_t crc = 0xffffffffu;
  for (size_t i = 0; i < len; ++i) {
    crc ^= data[i];
    for (int b = 0; b < 8; ++b) {
      const uint32_t mask = uint32_t(-(int32_t)(crc & 1u));
      crc = (crc >> 1) ^ (0xedb88320u & mask);
    }
  }
  return ~crc;
}

static inline uint32_t marbleSlotHeaderCrc(const uint8_t *hdr, uint32_t hsz) {
  uint8_t tmp[128];
  if (hsz > sizeof(tmp)) return 0;
  memcpy(tmp, hdr, hsz);
  memset(tmp + 16, 0, 4);
  return marbleSlotCrc32(tmp, hsz);
}

static inline bool marbleSlotExtractName(const uint8_t *entry, char out[37], size_t *outLen) {
  size_t n = 0;
  for (size_t i = 0; i < 36; ++i) {
    const uint16_t ch = uint16_t(uint16_t(entry[56 + 2 * i]) | uint16_t(uint16_t(entry[56 + 2 * i + 1]) << 8));
    if (ch == 0) break;
    if (ch > 0x7fu) return false;
    out[n++] = char(ch);
  }
  out[n] = '\0';
  if (outLen) *outLen = n;
  return n > 0;
}

static inline bool marbleSlotIsAllZero(const uint8_t *p, size_t n) {
  for (size_t i = 0; i < n; ++i) {
    if (p[i] != 0) return false;
  }
  return true;
}

static inline int marbleSlotValidateGpt(const uint8_t *priHdr,
                                        const uint8_t *bakHdr,
                                        const uint8_t *priTbl,
                                        const uint8_t *bakTbl,
                                        size_t tblBufBytes,
                                        MarbleGptMeta *out) {
  static const uint8_t kEfiMagic[8] = { 'E', 'F', 'I', ' ', 'P', 'A', 'R', 'T' };
  if (!priHdr || !bakHdr || !priTbl || !bakTbl) return kMarbleSlotBadGeometry;
  if (memcmp(priHdr, kEfiMagic, 8) != 0 || memcmp(bakHdr, kEfiMagic, 8) != 0) {
    return kMarbleSlotBadMagic;
  }
  const uint32_t phsz = marbleSlotLe32(priHdr + 12);
  const uint32_t bhsz = marbleSlotLe32(bakHdr + 12);
  if (phsz != 92u || bhsz != 92u) return kMarbleSlotBadHeaderSize;

  const uint32_t phcrc = marbleSlotLe32(priHdr + 16);
  const uint32_t bhcrc = marbleSlotLe32(bakHdr + 16);
  if (marbleSlotHeaderCrc(priHdr, phsz) != phcrc) return kMarbleSlotBadPriHeaderCrc;
  if (marbleSlotHeaderCrc(bakHdr, bhsz) != bhcrc) return kMarbleSlotBadBakHeaderCrc;

  const uint64_t priMy = marbleSlotLe64(priHdr + 24);
  const uint64_t priAlt = marbleSlotLe64(priHdr + 32);
  const uint64_t bakMy = marbleSlotLe64(bakHdr + 24);
  const uint64_t bakAlt = marbleSlotLe64(bakHdr + 32);
  const uint64_t priElba = marbleSlotLe64(priHdr + 72);
  const uint64_t bakElba = marbleSlotLe64(bakHdr + 72);
  const uint32_t pcnt = marbleSlotLe32(priHdr + 80);
  const uint32_t bcnt = marbleSlotLe32(bakHdr + 80);
  const uint32_t pesz = marbleSlotLe32(priHdr + 84);
  const uint32_t besz = marbleSlotLe32(bakHdr + 84);
  const uint32_t pecrc = marbleSlotLe32(priHdr + 88);
  const uint32_t becrc = marbleSlotLe32(bakHdr + 88);

  if (pesz != 128u || besz != 128u) return kMarbleSlotBadEntrySize;
  if (priMy != 1ULL || priAlt != bakMy || bakAlt != 1ULL || priElba != 2ULL) {
    return kMarbleSlotBadGeometry;
  }
  if (pcnt == 0 || pcnt != bcnt || pcnt > 128u) return kMarbleSlotBadGeometry;
  const uint32_t tblBytes = pcnt * 128u;
  if (tblBytes > tblBufBytes) return kMarbleSlotBadGeometry;

  if (memcmp(priTbl, bakTbl, tblBytes) != 0) return kMarbleSlotTableMismatch;
  if (marbleSlotCrc32(priTbl, tblBytes) != pecrc || pecrc != becrc) {
    return kMarbleSlotBadEntriesCrc;
  }

  if (out) {
    out->headerSize = phsz;
    out->priHeaderCrc = phcrc;
    out->bakHeaderCrc = bhcrc;
    out->entriesCrc = pecrc;
    out->priMyLba = priMy;
    out->priAltLba = priAlt;
    out->priEntriesLba = priElba;
    out->bakMyLba = bakMy;
    out->bakAltLba = bakAlt;
    out->bakEntriesLba = bakElba;
    out->entryCount = pcnt;
    out->entrySize = pesz;
    out->tblBytes = tblBytes;
    out->tblBlocks4k = (tblBytes + 4095u) / 4096u;
  }
  return kMarbleSlotOk;
}

// Switch all matching (<base>_a, <base>_b) pairs in tbl from slot B to slot A,
// matching Qualcomm official IBootControl semantics:
//   - Swap the 16-byte type_guid (entry[0..15]) between _a and _b
//   - Set _a entry[54] = 0x3f (priority=3, active=1, retry=7, successful=0)
//   - Clear active bit on _b entry[54] &= ~0x04u (preserving retry/bootable fallback)
//   - Recompute ecrc and hcrc on BOTH primary and backup headers.
static inline int marbleSlotSwitchTableToA(uint8_t *priHdr,
                                           uint8_t *bakHdr,
                                           uint8_t *tbl,
                                           size_t tblBufBytes,
                                           unsigned expectedPairs,
                                           const char *keyBase,
                                           MarbleSlotSwitchSummary *out) {
  static const uint8_t kSdeInactiveGuid[16] = {
    0xd4,0x6c,0x03,0x77,0xd5,0x03,0xbb,0x42,0x8e,0xd1,0x37,0xe5,0xa8,0x8b,0xaa,0x34
  };
  static const uint8_t kVbmetaSysActiveGuid[16] = {
    0x9d,0x85,0x44,0x13,0x6a,0x3a,0x14,0x4c,0xa3,0x16,0x9e,0x69,0x6b,0x3a,0x54,0x00
  };
  if (!priHdr || !bakHdr || !tbl || !keyBase) return kMarbleSlotBadGeometry;

  const uint32_t cnt = marbleSlotLe32(priHdr + 80);
  const uint32_t esz = marbleSlotLe32(priHdr + 84);
  if (esz != 128u || cnt == 0 || cnt > 128u || size_t(cnt) * 128u > tblBufBytes) {
    return kMarbleSlotBadGeometry;
  }
  const uint32_t tblBytes = cnt * 128u;

  char names[128][37];
  size_t nameLens[128];
  bool used[128];
  for (uint32_t i = 0; i < cnt; ++i) {
    names[i][0] = '\0';
    nameLens[i] = 0;
    used[i] = false;
    const uint8_t *e = tbl + i * 128u;
    if (!marbleSlotIsAllZero(e, 16)) {
      marbleSlotExtractName(e, names[i], &nameLens[i]);
    }
  }

  unsigned pairA[64];
  unsigned pairB[64];
  unsigned pairCount = 0;
  int keyA = -1, keyB = -1;

  for (uint32_t i = 0; i < cnt; ++i) {
    const size_t n = nameLens[i];
    if (n < 3 || names[i][n - 2] != '_' || names[i][n - 1] != 'a') continue;
    char base[37];
    memcpy(base, names[i], n - 2);
    base[n - 2] = '\0';
    int matchB = -1;
    for (uint32_t j = 0; j < cnt; ++j) {
      const size_t m = nameLens[j];
      if (m != n || names[j][m - 2] != '_' || names[j][m - 1] != 'b') continue;
      if (memcmp(names[j], base, n - 2) == 0) {
        if (matchB >= 0) return kMarbleSlotDuplicateName;
        matchB = int(j);
      }
    }
    if (matchB < 0) continue;
    if (strcmp(base, "bk41") == 0) continue;  // untouched by Qualcomm IBootControl
    if (used[i] || used[matchB]) return kMarbleSlotDuplicateName;
    used[i] = true;
    used[matchB] = true;
    if (pairCount >= 64u) return kMarbleSlotBadPairCount;
    pairA[pairCount] = i;
    pairB[pairCount] = unsigned(matchB);
    if (strcmp(base, keyBase) == 0) {
      keyA = int(i);
      keyB = matchB;
    }
    ++pairCount;
  }

  if (pairCount != expectedPairs || keyA < 0 || keyB < 0) {
    return kMarbleSlotBadPairCount;
  }

  uint8_t *ekA = tbl + unsigned(keyA) * 128u;
  uint8_t *ekB = tbl + unsigned(keyB) * 128u;
  const bool aActiveBit = (ekA[54] & 0x04u) != 0;
  const bool bActiveBit = (ekB[54] & 0x04u) != 0;

  if (strcmp(keyBase, "vbmeta_system") == 0) {
    if (aActiveBit && !bActiveBit && memcmp(ekA, kVbmetaSysActiveGuid, 16) == 0) {
      return kMarbleSlotAlreadyA;
    }
    if (!bActiveBit || memcmp(ekB, kVbmetaSysActiveGuid, 16) != 0) {
      return kMarbleSlotBadActiveState;
    }
  } else {
    if (aActiveBit && !bActiveBit && memcmp(ekA, kSdeInactiveGuid, 16) != 0 &&
        memcmp(ekB, kSdeInactiveGuid, 16) == 0) {
      return kMarbleSlotAlreadyA;
    }
    if (!bActiveBit || memcmp(ekA, kSdeInactiveGuid, 16) != 0 ||
        memcmp(ekB, kSdeInactiveGuid, 16) == 0) {
      return kMarbleSlotBadActiveState;
    }
  }

  MarbleSlotSwitchSummary sum = {};
  sum.pairsChanged = pairCount;
  sum.oldPriHeaderCrc = marbleSlotLe32(priHdr + 16);
  sum.oldBakHeaderCrc = marbleSlotLe32(bakHdr + 16);
  sum.oldEntriesCrc = marbleSlotLe32(priHdr + 88);
  sum.keyByte54ABefore = ekA[54];
  sum.keyByte54BBefore = ekB[54];

  for (unsigned k = 0; k < pairCount; ++k) {
    uint8_t *ea = tbl + pairA[k] * 128u;
    uint8_t *eb = tbl + pairB[k] * 128u;
    uint8_t tmp[16];
    memcpy(tmp, ea, 16);
    memcpy(ea, eb, 16);
    memcpy(eb, tmp, 16);
    ea[54] = 0x3fu;
    eb[54] = uint8_t(eb[54] & ~0x04u);
  }

  sum.keyByte54AAfter = ekA[54];
  sum.keyByte54BAfter = ekB[54];

  const uint32_t newEcrc = marbleSlotCrc32(tbl, tblBytes);
  marbleSlotPutLe32(priHdr + 88, newEcrc);
  marbleSlotPutLe32(bakHdr + 88, newEcrc);
  marbleSlotPutLe32(priHdr + 16, 0u);
  marbleSlotPutLe32(bakHdr + 16, 0u);
  const uint32_t newPriHcrc = marbleSlotHeaderCrc(priHdr, 92u);
  const uint32_t newBakHcrc = marbleSlotHeaderCrc(bakHdr, 92u);
  marbleSlotPutLe32(priHdr + 16, newPriHcrc);
  marbleSlotPutLe32(bakHdr + 16, newBakHcrc);

  sum.newEntriesCrc = newEcrc;
  sum.newPriHeaderCrc = newPriHcrc;
  sum.newBakHeaderCrc = newBakHcrc;
  if (out) *out = sum;
  return kMarbleSlotOk;
}
