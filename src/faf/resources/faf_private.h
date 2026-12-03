/*
 * faf_private.h - Zero-overhead C struct field encapsulation enforced by the C compiler.
 *
 * Usage in a module's public header (e.g. counter_lock.h):
 *   #include "faf_private.h"
 *   #ifndef FAF_PRIV_COUNTER_LOCK
 *   #define FAF_PRIV_COUNTER_LOCK 0
 *   #endif
 *   struct counter_lock {
 *       uint32_t FAF_PRIV(FAF_PRIV_COUNTER_LOCK, owner);
 *       uint32_t FAF_PRIV(FAF_PRIV_COUNTER_LOCK, depth);
 *   };
 *
 * Define `#define FAF_PRIV_COUNTER_LOCK 1` ONLY in the owning .c file and its CBMC harness.
 * Any invasive direct read/write from external translation units fails compilation.
 */
#ifndef FAF_PRIVATE_H
#define FAF_PRIVATE_H

#define _FAF_PRIV_CAT(a, b) a##b
#define _FAF_PRIV_EXPAND(a, b) _FAF_PRIV_CAT(a, b)
#define _FAF_PRIV_0(field) __faf_priv_##field
#define _FAF_PRIV_1(field) field

#define FAF_PRIV(allow_flag, field) \
    _FAF_PRIV_EXPAND(_FAF_PRIV_, allow_flag)(field)

#endif /* FAF_PRIVATE_H */
