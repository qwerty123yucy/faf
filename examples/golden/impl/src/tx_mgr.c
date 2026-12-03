#include "tx_mgr.h"

int tx_execute_atomic(struct tx_context *ctx) {
    if (!ctx) {
        return -1;
    }
    int acq_rc = counter_lock_try_acquire(&ctx->lock);
    if (acq_rc != 0) {
        return acq_rc;
    }
    if (ctx->committed_ops < UINT32_MAX) {
        ctx->committed_ops += 1U;
    }
    tx_audit_commit(ctx->committed_ops);
    int rel_rc = counter_lock_release(&ctx->lock);
    if (rel_rc != 0) {
        return -3;
    }
    return 0;
}
