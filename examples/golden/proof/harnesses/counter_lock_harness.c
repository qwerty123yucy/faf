#include <assert.h>
#include <stdint.h>
#include "counter_lock.h"

extern uint32_t nondet_u32(void);
void __CPROVER_assume(_Bool cond);

static uint32_t g_current_vcpu;
static int g_spin_held;

uint32_t platform_current_vcpu(void) {
    return g_current_vcpu;
}

void platform_spin_acquire(void) {
    assert(g_spin_held == 0);
    g_spin_held = 1;
}

void platform_spin_release(void) {
    assert(g_spin_held == 1);
    g_spin_held = 0;
}

void verify_counter_lock(void) {
    struct counter_lock lk;
    lk.owner = nondet_u32();
    lk.depth = nondet_u32();
    g_current_vcpu = nondet_u32();
    g_spin_held = 0;

    __CPROVER_assume((lk.depth == 0) == (lk.owner == 0));
    __CPROVER_assume(g_current_vcpu >= 1);

    uint32_t old_owner = lk.owner;
    uint32_t old_depth = lk.depth;

    int acq_rc = counter_lock_try_acquire(&lk);
    assert(g_spin_held == 0);
    assert((lk.depth == 0) == (lk.owner == 0));

    if (old_depth == 0) {
        assert(acq_rc == 0 && lk.owner == g_current_vcpu && lk.depth == 1);
    } else if (old_owner == g_current_vcpu && old_depth == UINT32_MAX) {
        assert(acq_rc == -2 && lk.owner == old_owner && lk.depth == old_depth);
    } else if (old_owner == g_current_vcpu) {
        assert(acq_rc == 0 && lk.owner == g_current_vcpu && lk.depth == old_depth + 1);
    } else {
        assert(acq_rc == -1 && lk.owner == old_owner && lk.depth == old_depth);
    }

    if (acq_rc == 0 && old_depth == 0) {
        int rel_rc = counter_lock_release(&lk);
        assert(g_spin_held == 0);
        assert(rel_rc == 0 && lk.owner == 0 && lk.depth == 0);
    }
}
