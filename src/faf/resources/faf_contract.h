/*
 * faf_contract.h - Single-source C contract checks, partitioned outcome
 * witnesses, and Assume-Guarantee dual caller-stub primitives for FAF.
 *
 * Freestanding-clean: avoids pulling hosted <stdbool.h>, <stdint.h>, or
 * <assert.h> under __CPROVER__ so bare-metal kernel/hypervisor headers
 * (custom bool, u32, SIZE_MAX, __always_inline) never collide with host libc.
 */
#ifndef FAF_CONTRACT_H
#define FAF_CONTRACT_H

#ifdef __CPROVER__
void __CPROVER_assume(_Bool cond);
void __CPROVER_assert(_Bool cond, const char *description);

#define FAF_ASSUME(cond) __CPROVER_assume((_Bool)(cond))
#define FAF_CHECK(id, cond) __CPROVER_assert((_Bool)(cond), "faf_check:" id)
#define FAF_WITNESS(id, cond) \
    ((cond) ? __CPROVER_assert((_Bool)1, "faf_witness:" id) : (void)0)
#elif defined(FAF_FREESTANDING)
#define FAF_ASSUME(cond) ((void)(cond))
#define FAF_CHECK(id, cond) ((void)(cond))
#define FAF_WITNESS(id, cond) ((void)(cond))
#else
#include <assert.h>
#define FAF_ASSUME(cond) assert(cond)
#define FAF_CHECK(id, cond) assert(cond)
#define FAF_WITNESS(id, cond) ((void)(cond))
#endif

#ifdef __UINT8_TYPE__
typedef __UINT8_TYPE__ faf_u8_t;
typedef __UINT16_TYPE__ faf_u16_t;
typedef __UINT32_TYPE__ faf_u32_t;
typedef __UINT64_TYPE__ faf_u64_t;
typedef __INT32_TYPE__ faf_i32_t;
typedef __INT64_TYPE__ faf_i64_t;
#else
#include <stdint.h>
typedef uint8_t faf_u8_t;
typedef uint16_t faf_u16_t;
typedef uint32_t faf_u32_t;
typedef uint64_t faf_u64_t;
typedef int32_t faf_i32_t;
typedef int64_t faf_i64_t;
#endif

extern _Bool nondet_faf_bool(void);
extern int nondet_faf_int(void);
extern faf_u8_t nondet_faf_u8(void);
extern faf_u16_t nondet_faf_u16(void);
extern faf_u32_t nondet_faf_u32(void);
extern faf_u64_t nondet_faf_u64(void);
extern faf_i32_t nondet_faf_i32(void);
extern faf_i64_t nondet_faf_i64(void);

#endif /* FAF_CONTRACT_H */
