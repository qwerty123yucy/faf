#ifndef TX_MGR_H
#define TX_MGR_H

#include <stdint.h>
#include "counter_lock.h"

struct tx_context {
    struct counter_lock lock;
    uint32_t committed_ops;
};

void tx_audit_commit(uint32_t new_total);
int tx_execute_atomic(struct tx_context *ctx);

#endif
