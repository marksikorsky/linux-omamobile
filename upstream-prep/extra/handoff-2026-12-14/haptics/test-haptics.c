// SPDX-License-Identifier: GPL-2.0-only
// In-memory harness. No real input events, I2C, timers, DSP or GPIO.
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef uint32_t u32;
typedef uint64_t u64;
#define BIT(x) (1U << (x))
#define GENMASK(h,l) ((UINT32_MAX >> (31-(h))) & (UINT32_MAX << (l)))
#define clamp(x,l,h) ((x)<(l)?(l):((x)>(h)?(h):(x)))
#define div_u64(x,y) ((x)/(y))
#define DIV_ROUND_UP(x,y) (((x)+(y)-1)/(y))
#define max(a,b) ((a)>(b)?(a):(b))
#define READ_ONCE(x) (x)
#define mutex_lock(p) do { assert(!*(p)); *(p)=1; } while (0)
#define mutex_unlock(p) do { assert(*(p)); *(p)=0; } while (0)
enum { CS_DSP_WSEQ_L16, CS_DSP_WSEQ_FULL };
#include "haptic-defines.h"

struct regmap { u32 values[0x6500/4]; };
struct cs_dsp { int pwr_lock; };
struct cs40l26 {
    u32 bst_ipk_ua, bst_uv, vpbr_uv, f0_hz, redc_uohm;
    struct regmap *regmap;
    struct cs_dsp dsp;
};
static struct regmap regs;
static struct cs40l26 board = { BOARD_LIMITS, &regs, {0} };
static unsigned step, fail_at, corrupt_reg, playback, level, duration_ms;

static int fault(void)
{
    return ++step == fail_at ? -EAGAIN : 0;
}

static int regmap_read(struct regmap *map, u32 reg, u32 *value)
{
    assert(map == &regs && reg % 4 == 0 && reg < sizeof(regs));
    *value = map->values[reg/4];
    return fault();
}

static int cs40l26_write_and_seq(struct cs40l26 *d, u32 reg, u32 val, int op)
{
    assert(d == &board && reg % 4 == 0 && reg < sizeof(regs));
    if (reg == CS40L26_BST_IPK_CTL || reg == CS40L26_VBST_CTL_1)
        assert(op == CS_DSP_WSEQ_L16);
    else
        assert(op == CS_DSP_WSEQ_FULL);
    if (fault())
        return -EAGAIN;
    regs.values[reg/4] = val ^ (reg == corrupt_reg);
    return 0;
}

static int cs40l26_ctl_write(struct cs40l26 *d, const char *key, u32 algo, u32 val)
{
    assert(d == &board);
    if (algo == CS40L26_VIBEGEN_ALGO) {
        assert(!d->dsp.pwr_lock);
        if (step == 10)
            assert(!strcmp(key, "F0_OTP_STORED") && val == 0x208000);
        else if (step == 11)
            assert(!strcmp(key, "REDC_OTP_STORED") && val == 0x68000);
        else
            assert(step == 12 && !strcmp(key,"TIMEOUT_MS") && val == 0);
    } else {
        assert(algo == CS40L26_BUZZGEN_ALGO && d->dsp.pwr_lock);
        if (step == 0)
            assert(!strcmp(key,"BUZZ_EFFECTS2_BUZZ_FREQ") && val == 130);
        else if (step == 1)
            assert(!strcmp(key,"BUZZ_EFFECTS2_BUZZ_LEVEL") && val == level);
        else
            assert(step == 2 && !strcmp(key,"BUZZ_EFFECTS2_BUZZ_DURATION") &&
                   val == (duration_ms ? (duration_ms + 3)/4 : 1));
    }
    return fault();
}

static int cs40l26_mbox_write(struct cs40l26 *d, u32 cmd)
{
    assert(d == &board && !d->dsp.pwr_lock && step == 3);
    assert(cmd == CS40L26_BUZZGEN_INDEX);
    if (fault())
        return -EAGAIN;
    playback++;
    return 0;
}
#include "haptic-code.h"

static void reset(unsigned error, unsigned corrupt)
{
    step = playback = 0;
    fail_at = error;
    corrupt_reg = corrupt;
    memset(&regs,0,sizeof(regs));
    regs.values[CS40L26_VPBR_CONFIG/4] = 0xa50000ff;
    regs.values[CS40L26_BLOCK_ENABLES2/4] = 3;
    regs.values[CS40L26_VBST_CTL_2/4] = 1;
}

int main(void)
{
    reset(0,0);
    assert(configure(&board) == 0 && step == 13 && !playback);
    assert(regs.values[CS40L26_VPBR_CONFIG/4] == (0xa5000000U | CS40L26_VPBR_POLICY | 13));
    assert(regs.values[CS40L26_BLOCK_ENABLES2/4] == 0x1003);
    assert(regs.values[CS40L26_BST_IPK_CTL/4] == 34);
    assert(regs.values[CS40L26_VBST_CTL_1/4] == 170);
    assert(regs.values[CS40L26_VBST_CTL_2/4] == 5);
    for (unsigned i=1; i<=13; i++) {
        reset(i,0);
        assert(configure(&board) == -EAGAIN && step == i && !playback);
    }
    reset(0,CS40L26_VPBR_CONFIG);
    assert(configure(&board) == -EIO && step == 5);
    reset(0,CS40L26_BLOCK_ENABLES2);
    assert(configure(&board) == -EIO && step == 6);
    duration_ms = max_buzz_ms;
    level = 1;
    for (unsigned i=1; i<=4; i++) {
        reset(i,0);
        assert(cs40l26_buzz(&board,level) == -EAGAIN);
        assert(step == i && playback == 0 && !board.dsp.pwr_lock);
    }
    assert(max_buzz_ms == 10000);
    unsigned cases=0;
    for (level=1; level<=255; level++) {
        unsigned lengths[]={0,1,3,4,5,20,99,100,10000};
        for (unsigned i=0; i<sizeof(lengths)/sizeof(*lengths); i++) {
            reset(0,0);
            max_buzz_ms=duration_ms=lengths[i];
            assert(cs40l26_buzz(&board,level) == 0);
            assert(step == 4 && playback == 1 && !board.dsp.pwr_lock);
            cases++;
        }
    }
    printf("Komodo register values, 19 error paths and %u simulated level/duration pairs OK\n",cases);
}
