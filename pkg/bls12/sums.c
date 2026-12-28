/* blst takes the points and factors of a sum as lists of pointers, where one pointer with a null after it stands for
 * things that lie one after the other. Blood has no safe way to make such a list, so these two functions do.
 *
 * They check nothing. blst.blood, the only caller, says what has to be true. */
#include <stddef.h>
#include <stdint.h>

#ifdef CHECK_AGAINST_HEADER
#include "blst.h"
_Static_assert(sizeof(blst_fp) == 48 && _Alignof(blst_fp) == 8, "blst_fp");
_Static_assert(sizeof(blst_p1_affine) == 96 && offsetof(blst_p1_affine, y) == 48, "blst_p1_affine");
_Static_assert(sizeof(blst_p2_affine) == 192 && offsetof(blst_p2_affine, y) == 96, "blst_p2_affine");
_Static_assert(sizeof(blst_p1) == 144 && sizeof(blst_p2) == 288, "blst_p1, blst_p2");
_Static_assert(sizeof(size_t) == 8 && sizeof(limb_t) == 8, "size_t, limb_t");
#else
typedef uint64_t limb_t;
typedef uint8_t byte;
typedef struct { limb_t words[18]; } blst_p1;
typedef struct { limb_t words[12]; } blst_p1_affine;
typedef struct { limb_t words[36]; } blst_p2;
typedef struct { limb_t words[24]; } blst_p2_affine;
void blst_p1s_mult_pippenger(blst_p1 *ret, const blst_p1_affine *const points[], size_t npoints,
                             const byte *const scalars[], size_t nbits, limb_t *scratch);
void blst_p2s_mult_pippenger(blst_p2 *ret, const blst_p2_affine *const points[], size_t npoints,
                             const byte *const scalars[], size_t nbits, limb_t *scratch);
#endif

void bls12_sum_g1(blst_p1 *out, const blst_p1_affine *points, const byte *factors, size_t count, limb_t *scratch) {
    const blst_p1_affine *const all_points[2] = {points, NULL};
    const byte *const all_factors[2] = {factors, NULL};
    blst_p1s_mult_pippenger(out, all_points, count, all_factors, 255, scratch);
}

void bls12_sum_g2(blst_p2 *out, const blst_p2_affine *points, const byte *factors, size_t count, limb_t *scratch) {
    const blst_p2_affine *const all_points[2] = {points, NULL};
    const byte *const all_factors[2] = {factors, NULL};
    blst_p2s_mult_pippenger(out, all_points, count, all_factors, 255, scratch);
}
