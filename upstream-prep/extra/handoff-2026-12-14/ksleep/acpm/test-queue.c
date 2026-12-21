// SPDX-License-Identifier: GPL-2.0-only
/* Run the patched transfer and queue checks on fake memory and a fake mailbox. */
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>

typedef unsigned int u32;
typedef unsigned long long u64;
typedef int atomic_t;
#define ARRAY_SIZE(x) (sizeof(x) / sizeof((x)[0]))
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, v) ((x) = (v))
#define smp_store_release(p, v) (*(p) = (v))
#define smp_load_acquire(p) (*(p))
#define atomic_set(p, v) (*(p) = (v))
#define atomic_inc_return(p) (++*(p))
#define div_u64(x, y) ((x) / (y))
#define hweight_long(x) __builtin_popcountl(x)
#define NSEC_PER_USEC 1000
#define PM_SUSPEND_TO_IDLE 1
#define unregister_trace_suspend_resume(fn, data) ((void)0)
#define tracepoint_synchronize_unregister() ((void)0)
#define dev_err(...) ((void)0)
#define EXYNOS_MBOX_CHAN_TYPE_DOORBELL 1
static u64 now;
static bool trace_s2idle = true;
static u64 ktime_get_ns(void) { return now += 1000; }
static unsigned int writes, reads, logged, sends, held;
static char line[512];
#define dev_info(dev, ...) do { assert(!held); logged++; snprintf(line, sizeof(line), __VA_ARGS__); } while (0)
static int lock(void) { assert(!held); held++; return 1; }
static void unlock(int *unused) { assert(held); held--; }
#define scoped_guard(type, p) for (int g __attribute__((cleanup(unlock))) = lock(); g; g = 0)
#define readl(p) (reads++, *(p))
#define writel(v, p) do { writes++; *(p) = (v); } while (0)
#define readl_poll_timeout(p, val, cond, a, b) ((val) = readl(p), (cond) ? 0 : -ETIMEDOUT)
#define __iowrite32_copy(p, src, n) do { assert(held); writes++; memcpy(p, src, 4*(n)); } while (0)
#define handle_to_acpm_info(h) ((struct acpm_info *)(h))
#define mbox_client_txdone(...) ((void)0)

struct acpm_handle;
struct exynos_mbox_msg { unsigned int chan_id, chan_type; };
struct queue { u32 *front, *rear; unsigned char *base; };
struct acpm_chan {
	bool usable, poll_completion;
	u32 id, mlen, qlen, seqnum;
	struct queue tx, rx; void *chan;
	unsigned long bitmap_seqnum[1];
};
struct acpm_info { unsigned int num_chans; struct acpm_chan chans[10]; };
struct acpm_xfer { u32 *txd, *rxd; size_t txcnt, rxcnt; unsigned int acpm_chan_id; };

#include "diag.h"

static int prepare_rc, send_rc, poll_rc;
static int acpm_prepare_xfer(struct acpm_chan *c, const struct acpm_xfer *x)
{
	assert(held);
	if (!prepare_rc)
		c->seqnum++;
	return prepare_rc;
}
static int mbox_send_message(void *ch, void *msg)
{
	assert(held);
	sends++;
	return send_rc;
}
static int acpm_wait_for_message_response(struct acpm_chan *c, const struct acpm_xfer *x,
					  struct acpm_sample *s)
{
	assert(!held);
	acpm_sample_rx(s, 1, 1);
	acpm_sample_rx(s, 2, 1);
	return poll_rc;
}

#include "xfer.h"

static struct acpm_info acpm = { .num_chans = 10 };
static u32 head, tail, front, cmd[4], ring[5][4];
static int attempt(u32 id)
{
	struct acpm_xfer x = { cmd, cmd, 4, 4, id };
	struct acpm_chan *c = &acpm.chans[id];

	head = 0;
	*c = (struct acpm_chan) {
		.usable = true, .poll_completion = true, .id = id, .mlen = 16, .qlen = 5,
		.tx = { &head, &tail, (unsigned char *)ring }, .rx = { &front },
		.seqnum = 46, .bitmap_seqnum = { 3 },
	};
	reads = writes = sends = 0;
	line[0] = 0;
	return acpm_do_xfer((struct acpm_handle *)&acpm, &x);
}

int main(void)
{
	int i;

	cmd[0] = 0x105;
	cmd[1] = 0x12345602;
	acpm_pm_event(NULL, "machine_suspend", 3, false);
	assert(!attempt(2) && !logged && writes == 2 && reads == 3);
	acpm_pm_event(NULL, "machine_suspend", 1, true);
	assert(!attempt(2) && !logged);
	acpm_pm_event(NULL, "machine_suspend", 1, false);
	trace_s2idle = false;
	assert(!attempt(2) && !logged && writes == 2 && reads == 3);
	trace_s2idle = true;
	poll_rc = -ETIME;
	assert(attempt(2) == -ETIME && !held && writes == 2 && reads == 3 && sends == 1);
	assert(strstr(line, "ch=2 n=1 phase=1 kind=mask stage=poll seq=47"));
	assert(strstr(line, "busy=2") && strstr(line, "rx_first=1/1 rx_last=2/1"));
	assert(!strstr(line, "123456") && !memcmp(ring[0], cmd, sizeof(cmd)));

	poll_rc = 0;
	cmd[0] = 0x100;
	cmd[1] = 3;
	acpm_pm_event(NULL, "dpm_resume_noirq", 16, true);
	assert(!attempt(2) && strstr(line, "n=2 phase=2 kind=irq"));
	acpm_pm_event(NULL, "dpm_resume_noirq", 16, false);
	front = 1;
	assert(attempt(2) == -ETIMEDOUT && writes == 0 && reads == 2 && !held && !sends);
	assert(strstr(line, "phase=3 kind=irq stage=rx_slot seq=0"));
	front = 0;
	tail = 1;
	acpm_pm_event(NULL, "dpm_resume_early", 16, true);
	assert(attempt(2) == -ETIMEDOUT && !writes && reads == 3 && !sends);
	assert(strstr(line, "phase=4 kind=irq stage=tx_slot"));
	tail = 0;
	acpm_pm_event(NULL, "dpm_resume", 16, true);
	prepare_rc = -EBUSY;
	assert(attempt(2) == -EBUSY && !writes && !sends && !held);
	assert(strstr(line, "phase=5 kind=irq stage=prepare"));
	prepare_rc = 0;
	send_rc = -EIO;
	assert(attempt(2) == -EIO && writes == 2 && sends == 1 && !held);
	assert(strstr(line, "stage=send") && strstr(line, "polled=0"));
	send_rc = 0;
	cmd[0] = 0x1100;
	assert(!attempt(2) && strstr(line, "kind=other"));
	for (i = 0; i < 16; i++) {
		assert(!attempt(2));
		assert(!attempt(9));
		assert(!attempt(0));
		assert(!attempt(3));
	}
	assert(logged == 12 && !held);
	acpm_pm_event(NULL, "machine_suspend", 1, false);
	assert(!attempt(2) && strstr(line, "n=1 phase=1"));
	acpm_pm_event(NULL, "dpm_complete", 16, true);
	assert(!attempt(2) && !*line);
	acpm_stop_trace(NULL);
	puts("ACPM: transfers, phase ordering, timeouts, cleanup and log limits passed");
}
