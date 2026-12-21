/* Komodo lab only. Observe values the transfer already read. */
static bool trace_s2idle;
module_param(trace_s2idle, bool, 0400);
MODULE_PARM_DESC(trace_s2idle, "Sample the first ACPM transfers after s2idle");

enum acpm_phase {
	ACPM_OFF, ACPM_WAKE, ACPM_NOIRQ, ACPM_IRQ, ACPM_EARLY, ACPM_RESUME,
};

struct acpm_sample {
	u32 phase, order, pending;
	u32 tx_front, tx_rear, rx_front, first_front, first_rear, last_front, last_rear;
	u64 wake_us, begin;
	const char *kind;
	bool polled;
};

static u32 acpm_phase;
static u64 acpm_wake_ns;
static atomic_t acpm_seen[3];

static void acpm_pm_event(void *unused, const char *action, int val, bool start)
{
	if (!strcmp(action, "machine_suspend") && val == PM_SUSPEND_TO_IDLE) {
		if (start) {
			WRITE_ONCE(acpm_phase, ACPM_OFF);
			return;
		}
		WRITE_ONCE(acpm_wake_ns, ktime_get_mono_fast_ns());
		for (unsigned int i = 0; i < ARRAY_SIZE(acpm_seen); i++)
			atomic_set(&acpm_seen[i], 0);
		smp_store_release(&acpm_phase, ACPM_WAKE);
		return;
	}
	if (!READ_ONCE(acpm_phase))
		return;
	if (!strcmp(action, "dpm_resume_noirq"))
		WRITE_ONCE(acpm_phase, start ? ACPM_NOIRQ : ACPM_IRQ);
	else if (start && !strcmp(action, "dpm_resume_early"))
		WRITE_ONCE(acpm_phase, ACPM_EARLY);
	else if (start && !strcmp(action, "dpm_resume"))
		WRITE_ONCE(acpm_phase, ACPM_RESUME);
	else if ((start && !strcmp(action, "dpm_complete")) ||
		 (!start && !strcmp(action, "suspend_enter")))
		WRITE_ONCE(acpm_phase, ACPM_OFF);
}

static void acpm_stop_trace(void *unused)
{
	unregister_trace_suspend_resume(acpm_pm_event, NULL);
	tracepoint_synchronize_unregister();
	WRITE_ONCE(acpm_phase, ACPM_OFF);
}

static const char *acpm_request_kind(u32 id, const struct acpm_xfer *xfer)
{
	u32 reg, op;

	if (id != 2 || xfer->txcnt < 2)
		return "other";
	/* Main PMIC only. Do not retain any register data. */
	if ((xfer->txd[0] & 0xff00) != 0x0100)
		return "other";
	reg = xfer->txd[0] & 0xff;
	op = xfer->txd[1] & 0xff;
	if (op == 2 && reg >= 5 && reg <= 9)
		return "mask";
	if (op == 3 && reg == 0)
		return "irq";
	return "other";
}

static void acpm_sample_start(struct acpm_sample *s, struct acpm_chan *c,
			      const struct acpm_xfer *xfer)
{
	int i = c->id == 2 ? 0 : c->id == 0 ? 1 : c->id == 9 ? 2 : -1;
	u32 phase = smp_load_acquire(&acpm_phase);

	if (!phase || i < 0)
		return;
	s->order = atomic_inc_return(&acpm_seen[i]);
	if (s->order > (i ? 2 : 8))
		return;
	s->begin = ktime_get_mono_fast_ns();
	s->wake_us = div_u64(s->begin - READ_ONCE(acpm_wake_ns), NSEC_PER_USEC);
	s->kind = acpm_request_kind(c->id, xfer);
	s->phase = phase;
}

static void acpm_sample_rx(struct acpm_sample *s, u32 front, u32 rear)
{
	if (!s->phase)
		return;
	if (!s->polled) {
		s->first_front = front;
		s->first_rear = rear;
		s->polled = true;
	}
	s->last_front = front;
	s->last_rear = rear;
}

static void acpm_sample_end(struct acpm_sample *s, struct acpm_chan *c, int ret)
{
	if (!s->phase)
		return;

	dev_info(c->acpm->dev,
		 "s2idle ch=%u n=%u phase=%u kind=%s wake_us=%llu dur_us=%llu rc=%d qlen=%u busy=%u pre_tx=%u/%u pre_rx_front=%u polled=%u rx_first=%u/%u rx_last=%u/%u\n",
		 c->id, s->order, s->phase, s->kind, s->wake_us,
		 div_u64(ktime_get_mono_fast_ns() - s->begin, NSEC_PER_USEC), ret,
		 c->qlen, s->pending, s->tx_front, s->tx_rear, s->rx_front, s->polled,
		 s->first_front, s->first_rear, s->last_front, s->last_rear);
}

