#include <stdint.h>
#include "tx_contract.h"

static int g_audit_called;
static uint32_t g_audited_val;

void tx_audit_commit(uint32_t new_total) {
    g_audit_called += 1;
    g_audited_val = new_total;
}

void verify_tx_mgr(void) {
    struct tx_context ctx;
    lock_spec_state_t pre_lk = {nondet_faf_u32(), nondet_faf_u32()};
    FAF_ASSUME(lock_spec_inv(pre_lk));
    lock_spec_write(&ctx.lock, pre_lk);
    ctx.committed_ops = nondet_faf_u32();

    uint32_t pre_ops = ctx.committed_ops;
    g_audit_called = 0;
    g_audited_val = 0U;

    int rc = tx_execute_atomic(&ctx);
    lock_spec_state_t post_lk = lock_spec_read(&ctx.lock);
    tx_contract_check_execute(
        pre_lk, pre_ops, post_lk, ctx.committed_ops, g_audit_called, g_audited_val, rc
    );
}
