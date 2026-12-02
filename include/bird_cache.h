#pragma once

#include <stddef.h>
#include <stdint.h>

constexpr size_t CACHE_STICKER_BYTES = 224 * 224 * 2;
static_assert(CACHE_STICKER_BYTES == 100352, "RGB565 sticker size mismatch");
constexpr size_t CACHE_META_MAX = 2048;
constexpr uint8_t CACHE_FILE_STICKER = 1;
constexpr uint8_t CACHE_FILE_META = 2;

enum CacheStatus : uint8_t {
    CACHE_HIT = 0,
    CACHE_MISS = 1,
    CACHE_STALE = 2,
    CACHE_CORRUPT = 3,
    CACHE_SD_ERROR = 4,
};

struct CacheEntry {
    char zh[64];
    char en[64];
    char scientific[48];
    char matchScientific[48];
    char authority[64];
    char length[24];
    char mass[24];
    char months[96];
    char places[96];
    char recordCutoff[16];
    char recordBasis[96];
    char stickerCredit[128];
    char dataCredit[128];
    char sourceCredit[128];
    char mapVersion[65];
    char stickerCrc[9];
    int32_t speciesIndex = -1;
    bool hasSticker = false;
};

void cacheInit();
CacheStatus cacheLookup(const char* scientificName, const char* mapVersion, CacheEntry& entry);
bool cacheReadSticker(const char* scientificName, uint16_t* output, size_t pixels);
bool cacheWriterBegin(uint8_t kind, const char* scientificName, uint32_t size, uint32_t crc);
bool cacheWriterWrite(const uint8_t* data, size_t length);
bool cacheWriterFinish();
void cacheWriterAbort();

void sdLock();
void sdUnlock();
