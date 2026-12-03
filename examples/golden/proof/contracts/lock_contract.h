#ifndef LOCK_CONTRACT_H
#define LOCK_CONTRACT_H

#include <stddef.h>
#include <stdint.h>
#include "faf_contract.h"
#include "counter_lock.h"

typedef struct {
    uint32_t owner;
    uint32_t depth;
} lock_spec_state_t;

static inline lock_spec_state_t lock_spec_read(const struct counter_lock *lk) {
    lock_spec_state_t s = {
        lk->FAF_PRIV(FAF_PRIV_COUNTER_LOCK, owner),
        lk->FAF_PRIV(FAF_PRIV_COUNTER_LOCK, depth),
    };
    return s;
}

static inline void lock_spec_write(struct counter_lock *lk, lock_spec_state_t s) {
    lk->FAF_PRIV(FAF_PRIV_COUNTER_LOCK, owner) = s.owner;
    lk->FAF_PRIV(FAF_PRIV_COUNTER_LOCK, depth) = s.depth;
}

static inline _Bool lock_spec_inv(lock_spec_state_t s) {
    return (s.depth == 0U) == (s.owner == 0U);
}

static inline lock_spec_state_t lock_spec_step_acquire(lock_spec_state_t pre, uint32_t self, int *rc_out) {
    if (self == 0U) {
        *rc_out = -1;
        return pre;
    }
    if (pre.depth == 0U) {
        lock_spec_state_t post = {self, 1U};
        *rc_out = 0;
        return post;
    }
    if (pre.owner != self) {
        *rc_out = -1;
        return pre;
    }
    if (pre.depth == UINT32_MAX) {
        *rc_out = -2;
        return pre;
    }
    lock_spec_state_t post = {self, pre.depth + 1U};
    *rc_out = 0;
    return post;
}

static inline lock_spec_state_t lock_spec_step_release(lock_spec_state_t pre, uint32_t self, int *rc_out) {
    if (self == 0U || pre.depth == 0U || pre.owner != self) {
        *rc_out = -1;
        return pre;
    }
    if (pre.depth == 1U) {
        lock_spec_state_t post = {0U, 0U};
        *rc_out = 0;
        return post;
    }
    lock_spec_state_t post = {self, pre.depth - 1U};
    *rc_out = 0;
    return post;
}

static inline _Bool lock_spec_try_acquire_post(
    lock_spec_state_t pre, uint32_t self, lock_spec_state_t post, int rc
) {
    int exp_rc = 0;
    lock_spec_state_t exp = lock_spec_step_acquire(pre, self, &exp_rc);
    return lock_spec_inv(post) && rc == exp_rc && post.owner == exp.owner && post.depth == exp.depth;
}

static inline _Bool lock_spec_release_post(
    lock_spec_state_t pre, uint32_t self, lock_spec_state_t post, int rc
) {
    int exp_rc = 0;
    lock_spec_state_t exp = lock_spec_step_release(pre, self, &exp_rc);
    return lock_spec_inv(post) && rc == exp_rc && post.owner == exp.owner && post.depth == exp.depth;
}

static inline void lock_contract_check_try_acquire(
    lock_spec_state_t pre, uint32_t self, lock_spec_state_t post, int rc
) {
    FAF_CHECK("try_acquire_post", lock_spec_try_acquire_post(pre, self, post, rc));
    FAF_WITNESS("first_acquire", self >= 1U && pre.depth == 0U && rc == 0);
    FAF_WITNESS(
        "reentrant_acquire",
        self >= 1U && pre.owner == self && pre.depth > 0U && pre.depth < UINT32_MAX && rc == 0
    );
    FAF_WITNESS(
        "saturated",
        self >= 1U && pre.owner == self && pre.depth == UINT32_MAX && rc == -2
    );
    FAF_WITNESS("contended", self >= 1U && pre.depth > 0U && pre.owner != self && rc == -1);
}

static inline void lock_contract_check_release(
    lock_spec_state_t pre, uint32_t self, lock_spec_state_t post, int rc
) {
    FAF_CHECK("release_post", lock_spec_release_post(pre, self, post, rc));
    FAF_WITNESS("release_final", self >= 1U && pre.owner == self && pre.depth == 1U && rc == 0);
    FAF_WITNESS(
        "release_keep_held",
        self >= 1U && pre.owner == self && pre.depth > 1U && rc == 0
    );
    FAF_WITNESS(
        "release_nonowner",
        self >= 1U && (pre.depth == 0U || pre.owner != self) && rc == -1
    );
}

static inline void lock_contract_check_inductive_step(
    lock_spec_state_t s, uint32_t actor, _Bool is_acquire
) {
    lock_spec_state_t init = {0U, 0U};
    FAF_CHECK("init_satisfies_inv", lock_spec_inv(init));
    int rc = 0;
    lock_spec_state_t next = is_acquire
        ? lock_spec_step_acquire(s, actor, &rc)
        : lock_spec_step_release(s, actor, &rc);
    FAF_CHECK("step_preserves_inv", lock_spec_inv(next));
    FAF_WITNESS("inductive_acquire_step", is_acquire && rc == 0);
    FAF_WITNESS("inductive_release_step", !is_acquire && rc == 0);
}

#ifdef FAF_STUB_LOCK
int counter_lock_try_acquire(struct counter_lock *lk) {
    if (!lk) {
        return -1;
    }
    lock_spec_state_t pre = lock_spec_read(lk);
    FAF_CHECK("caller_lock_inv_on_acquire", lock_spec_inv(pre));
    uint32_t self = nondet_faf_u32();
    FAF_ASSUME(self >= 1U);
    lock_spec_state_t post = {nondet_faf_u32(), nondet_faf_u32()};
    int rc = nondet_faf_int();
    FAF_ASSUME(lock_spec_try_acquire_post(pre, self, post, rc));
    lock_spec_write(lk, post);
    return rc;
}

int counter_lock_release(struct counter_lock *lk) {
    if (!lk) {
        return -1;
    }
    lock_spec_state_t pre = lock_spec_read(lk);
    FAF_CHECK("caller_lock_inv_on_release", lock_spec_inv(pre));
    /* Paired release on the same thread that acquired in the current critical section */
    uint32_t self = pre.owner;
    FAF_CHECK("caller_holds_lock_on_release", pre.depth > 0U && self >= 1U);
    lock_spec_state_t post = {nondet_faf_u32(), nondet_faf_u32()};
    int rc = nondet_faf_int();
    FAF_ASSUME(lock_spec_release_post(pre, self, post, rc));
    lock_spec_write(lk, post);
    return rc;
}
#endif

#endif /* LOCK_CONTRACT_H */
