#define FAF_PRIV_COUNTER_LOCK 1
#include <assert.h>
#include <stdint.h>
#include "lock_contract.h"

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
    struct counter_lock lk = {nondet_faf_u32(), nondet_faf_u32()};
    g_current_vcpu = nondet_faf_u32();
    g_spin_held = 0;

    lock_spec_state_t pre = lock_spec_read(&lk);
    FAF_ASSUME(lock_spec_inv(pre));
    FAF_ASSUME(g_current_vcpu >= 1U);

    int acq_rc = counter_lock_try_acquire(&lk);
    FAF_CHECK("spin_balanced_after_acquire", g_spin_held == 0);
    lock_spec_state_t mid = lock_spec_read(&lk);
    lock_contract_check_try_acquire(pre, g_current_vcpu, mid, acq_rc);

    uint32_t rel_vcpu = nondet_faf_u32();
    FAF_ASSUME(rel_vcpu >= 1U);
    g_current_vcpu = rel_vcpu;
    int rel_rc = counter_lock_release(&lk);
    FAF_CHECK("spin_balanced_after_release", g_spin_held == 0);
    lock_spec_state_t post = lock_spec_read(&lk);
    lock_contract_check_release(mid, rel_vcpu, post, rel_rc);
}
