#include <stdint.h>
#include "lock_contract.h"

void verify_lock_inductive(void) {
    lock_spec_state_t s = {nondet_faf_u32(), nondet_faf_u32()};
    FAF_ASSUME(lock_spec_inv(s));
    uint32_t actor = nondet_faf_u32();
    _Bool is_acquire = nondet_faf_bool();
    lock_contract_check_inductive_step(s, actor, is_acquire);
}
