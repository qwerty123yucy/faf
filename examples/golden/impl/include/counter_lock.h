#ifndef COUNTER_LOCK_H
#define COUNTER_LOCK_H

#include <stdint.h>
#include "faf_private.h"

#ifndef FAF_PRIV_COUNTER_LOCK
#define FAF_PRIV_COUNTER_LOCK 0
#endif

struct counter_lock {
    uint32_t FAF_PRIV(FAF_PRIV_COUNTER_LOCK, owner); /* 0 = unlocked, >= 1 = vcpu id */
    uint32_t FAF_PRIV(FAF_PRIV_COUNTER_LOCK, depth);
};

uint32_t platform_current_vcpu(void);
void platform_spin_acquire(void);
void platform_spin_release(void);

int counter_lock_try_acquire(struct counter_lock *lk);
int counter_lock_release(struct counter_lock *lk);

#endif
