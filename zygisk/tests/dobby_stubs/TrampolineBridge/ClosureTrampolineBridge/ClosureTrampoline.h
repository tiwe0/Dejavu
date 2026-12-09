#pragma once
#include <Interceptor.h>

extern bool test_closure_trampoline_fails;

struct ClosureTrampoline {
    addr_t address;
    explicit ClosureTrampoline(addr_t address) : address(address) {
    }
    addr_t addr() const {
        return address;
    }
};

inline ClosureTrampoline *GenerateInstrumentClosureTrampoline(Interceptor::Entry *) {
    if (test_closure_trampoline_fails)
        return nullptr;
    return new ClosureTrampoline(0x40000);
}
