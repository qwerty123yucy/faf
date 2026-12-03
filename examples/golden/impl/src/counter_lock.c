#define FAF_PRIV_COUNTER_LOCK 1
#include "counter_lock.h"

int counter_lock_try_acquire(struct counter_lock *lk) {
    uint32_t self = platform_current_vcpu();
    int rc = -1;
    if (!lk || self == 0U) {
        return -1;
    }
    platform_spin_acquire();
    if (lk->depth == 0U) {
        lk->owner = self;
        lk->depth = 1U;
        rc = 0;
    } else if (lk->owner == self) {
        if (lk->depth == UINT32_MAX) {
            rc = -2;
        } else {
            lk->depth += 1U;
            rc = 0;
        }
    }
    platform_spin_release();
    return rc;
}

int counter_lock_release(struct counter_lock *lk) {
    uint32_t self = platform_current_vcpu();
    int rc = -1;
    if (!lk || self == 0U) {
        return -1;
    }
    platform_spin_acquire();
    if (lk->depth > 0U && lk->owner == self) {
        lk->depth -= 1U;
        if (lk->depth == 0U) {
            lk->owner = 0U;
        }
        rc = 0;
    }
    platform_spin_release();
    return rc;
}
