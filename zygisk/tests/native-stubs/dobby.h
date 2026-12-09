#pragma once

#include <cstddef>
#include <cstdint>

#define DEJAVU_DOBBY_ARM64_CTX 1
#define ARM64_TMP_REG_NDX_0 17

typedef union _FPReg {
    unsigned char bytes[16];
    uint64_t u64[2];
    double d[2];
    float f[4];
} FPReg;

typedef struct {
    uint64_t dmmpy_0;
    uint64_t sp;
    uint64_t dmmpy_1;
    union {
        uint64_t x[29];
    } general;
    uint64_t fp;
    uint64_t lr;
    union {
        FPReg q[32];
    } floating;
} DobbyRegisterContext;

using dobby_hook_prepare_t = void (*)(void *, size_t, void *);
using dobby_instrument_callback_t = void (*)(void *, DobbyRegisterContext *);
extern "C" int DobbyHook(void *, void *, void **);
extern "C" int DobbyHookWithPrepare(void *, void *, dobby_hook_prepare_t, void *);
extern "C" int DobbyInstrumentWithPrepare(void *, dobby_instrument_callback_t, dobby_hook_prepare_t,
                                          void *);
extern "C" int DobbyDestroy(void *);
extern "C" int DobbyIsHooked(void *);
