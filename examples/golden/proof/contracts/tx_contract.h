#ifndef TX_CONTRACT_H
#define TX_CONTRACT_H

#include <stdint.h>
#include "faf_contract.h"
#include "lock_contract.h"
#include "tx_mgr.h"

static inline uint32_t tx_expected_next_ops(uint32_t pre_ops) {
    return (pre_ops < UINT32_MAX) ? (pre_ops + 1U) : UINT32_MAX;
}

static inline void tx_contract_check_execute(
    lock_spec_state_t pre_lk,
    uint32_t pre_ops,
    lock_spec_state_t post_lk,
    uint32_t post_ops,
    int audit_called,
    uint32_t audited_val,
    int rc
) {
    FAF_CHECK("tx_preserves_lock_inv", lock_spec_inv(post_lk));
    FAF_CHECK(
        "tx_lock_balanced",
        post_lk.owner == pre_lk.owner && post_lk.depth == pre_lk.depth
    );
    if (rc == 0) {
        uint32_t exp_ops = tx_expected_next_ops(pre_ops);
        FAF_CHECK(
            "tx_commit_updates_state_and_audit",
            post_ops == exp_ops && audit_called == 1 && audited_val == exp_ops
        );
    } else {
        FAF_CHECK(
            "tx_rejection_leaves_state_untouched",
            (rc == -1 || rc == -2) && post_ops == pre_ops && audit_called == 0
        );
    }
    FAF_WITNESS("tx_committed", rc == 0 && audit_called == 1);
    FAF_WITNESS("tx_lock_rejected", (rc == -1 || rc == -2) && audit_called == 0);
}

#endif /* TX_CONTRACT_H */
