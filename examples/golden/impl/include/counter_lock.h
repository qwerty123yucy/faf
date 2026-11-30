#ifndef COUNTER_LOCK_H
#define COUNTER_LOCK_H

#include <stdint.h>

struct counter_lock {
    uint32_t owner; /* 0 = unlocked, >= 1 = vcpu id */
    uint32_t depth;
};

uint32_t platform_current_vcpu(void);
void platform_spin_acquire(void);
void platform_spin_release(void);

int counter_lock_try_acquire(struct counter_lock *lk);
int counter_lock_release(struct counter_lock *lk);

#endif
