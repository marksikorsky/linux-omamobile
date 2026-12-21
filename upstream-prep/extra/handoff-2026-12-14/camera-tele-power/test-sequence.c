// SPDX-License-Identifier: GPL-2.0-only
/* Compile the driver functions, substituting host mocks for the device APIs. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <stdarg.h>

#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define EPROBE_DEFER 517
#define ERR_PTR(n) ((void *)(intptr_t)(n))
#define IS_ERR(p) ((uintptr_t)(p) >= (uintptr_t)-4095)
#define IS_ERR_OR_NULL(p) (!(p) || IS_ERR(p))
#define PTR_ERR(p) ((int)(intptr_t)(p))
#define GPIOD_OUT_HIGH 1
#define PINCTRL_STATE_DEFAULT "default"
typedef uint32_t u32;
typedef uint16_t u16;

struct regulator { const char *name; int others, refs; };
struct gpio_desc { const char *name; bool asserted; };
struct clk { bool on; };
struct pinctrl { bool active; };
struct pinctrl_state { bool active; };
struct imx386;
struct v4l2_subdev {
	struct imx386 *sensor;
	unsigned int flags;
	struct { int function; } entity;
	void *state_lock, *internal_ops;
};
struct device { struct v4l2_subdev *sd; const char *of_node; };
#define dev_get_drvdata(d) ((d)->sd)
#define to_imx386(s) ((s)->sensor)
#define dev_err(d, ...) do { errors++; } while (0)
#define dev_err_probe(d, rc, ...) (rc)

#include "types.h"
struct imx386 {
	struct device *dev;
	struct v4l2_subdev sd;
	struct { unsigned int flags; } pad;
	struct { void *lock; } ctrls;
	void *mode, *regmap;
#include "fields.h"
};

static int errors, claims;
static bool after_drop, hit, hit_off;
static const char *fail_on, *fail_off;
static char trace[1024];

static bool event(const char *format, ...)
{
	char name[48];
	va_list args;
	size_t n = strlen(trace);

	va_start(args, format);
	int len = vsnprintf(name, sizeof(name), format, args);
	va_end(args);
	assert(len > 0 && (size_t)len < sizeof(name));
	assert(n + len + 2 <= sizeof(trace));
	if (n)
		trace[n++] = ' ';
	strcpy(&trace[n], name);
	if (!hit && !strcmp(name, fail_on)) {
		hit = true;
		return true;
	}
	if (hit && !hit_off && !strcmp(name, fail_off)) {
		hit_off = true;
		return true;
	}
	return false;
}

static int regulator_enable(struct regulator *r)
{
	assert(r && r->refs == r->others);
	if (event("+%s", r->name))
		return -EREMOTEIO;
	r->refs++;
	return 0;
}

static int regulator_disable(struct regulator *r)
{
	assert(r && r->refs == r->others + 1);
	bool error = event("-%s", r->name);
	if (!error || after_drop)
		r->refs--;
	return error ? -EBUSY : 0;
}

static int gpiod_set_value_cansleep(struct gpio_desc *g, int val)
{
	/* A failed release may have reached the pad. Test both possible outcomes
	 * for shutdown errors, including a line left in the running state.
	 */
	bool error = event("%s%d", g->name, val);
	if (!error || !hit_off || after_drop)
		g->asserted = val;
	if (error)
		return hit_off ? -EAGAIN : -EREMOTEIO;
	return 0;
}

static int clk_prepare_enable(struct clk *c)
{
	assert(!c->on);
	if (event("clock1"))
		return -EREMOTEIO;
	c->on = true;
	return 0;
}

static void clk_disable_unprepare(struct clk *c)
{
	assert(c->on);
	assert(!event("clock0"));
	c->on = false;
}

static void fsleep(unsigned int us)
{
	assert(!event("us%u", us));
}

#ifndef ORIGINAL
static int missing_rc;
static const char *missing;
static struct regulator rails[7];
static struct gpio_desc af, xclr;
static struct pinctrl pins;
static struct pinctrl_state states[2] = { { false }, { true } };

static struct regulator *lookup(const char *name, bool optional)
{
	if (!strcmp(name, missing))
		return optional ? ERR_PTR(missing_rc) : NULL;
	assert(claims < 7);
	rails[claims].name = name;
	return &rails[claims++];
}

#define devm_regulator_get_optional(d, n) ((void)(d), lookup(n, true))
#define devm_regulator_get(d, n) ((void)(d), lookup(n, false))

static struct gpio_desc *devm_gpiod_get(struct device *dev, const char *name, int val)
{
	assert(dev && val == GPIOD_OUT_HIGH);
	if (!strcmp(name, "reset"))
		return !strcmp(name, missing) ? ERR_PTR(missing_rc) : &xclr;
	assert(!strcmp(name, "afois-reset"));
	return !strcmp(name, missing) ? ERR_PTR(missing_rc) : &af;
}

static struct pinctrl *devm_pinctrl_get(struct device *dev)
{
	assert(dev);
	if (!strcmp(missing, "null"))
		return NULL;
	return !strcmp(missing, "pins") ? ERR_PTR(missing_rc) : &pins;
}

static struct pinctrl_state *pinctrl_lookup_state(struct pinctrl *p, const char *name)
{
	assert(p == &pins);
	assert(!strcmp(name, "default") || !strcmp(name, "stream"));
	return !strcmp(missing, name) ? ERR_PTR(missing_rc) : &states[!strcmp(name, "stream")];
}

static int pinctrl_select_state(struct pinctrl *p, struct pinctrl_state *state)
{
	bool error = event("pins%d", state->active);
	if (!error || !hit_off || after_drop)
		p->active = state->active;
	if (error)
		return hit_off ? -EAGAIN : -EREMOTEIO;
	return 0;
}
#endif

/* The unchanged legacy driver uses a signed reverse loop against ARRAY_SIZE. */
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wsign-compare"
#include "power.h"
#pragma GCC diagnostic pop

static void start(const char *fail, const char *shutdown)
{
	claims = errors = 0;
	fail_on = fail;
	fail_off = shutdown;
	hit = false;
	hit_off = false;
	trace[0] = 0;
}

static void baseline(bool front, int skip, const char *failure)
{
	struct gpio_desc rst = { "reset", true };
	struct clk clk = { false };
	struct device dev;
	struct imx386 s = {
		.dev = &dev, .mclk = &clk, .reset = &rst, .delays_us = { 1000, 1000, 10000 },
#ifdef ORIGINAL
		.komodo_front = front,
#else
		.module = front ? &imx858_front : NULL,
#endif
	};
	struct v4l2_subdev sd = { .sensor = &s };
	struct regulator supplies[5] = { 0 };
	dev.sd = &sd;
	start(failure, "none");
	for (int i = 0; i < 5; i++) {
		supplies[i].name = front ? imx858_front_supplies[i].name : imx386_supply_names[i];
		if (skip & (1 << i)) {
			if (failure[0] == '+' && !strcmp(failure+1, supplies[i].name))
				return;
		} else {
			s.supplies[i] = &supplies[i];
		}
	}
	int rc = imx386_power_on(&dev);
	assert(hit == !!strcmp(fail_on, "none"));
	if (rc == 0) {
		assert(!strcmp(failure, "none"));
		assert(clk.on && !rst.asserted && !imx386_power_off(&dev));
	} else {
		assert(rc == -EREMOTEIO && strcmp(failure, "none"));
	}
	assert(!clk.on && rst.asserted && !errors);
	for (int i = 0; i < 5; i++)
		assert(!supplies[i].refs);
	printf("base %d %d %s %s\n", front, skip, failure, trace);
}

#ifndef ORIGINAL
#include "test-probe.h"

static const char *const expected[] = {
	"vbb", "vbuck", "vdig", "vana", "vif", "vaux", "sw3"
};

static void acquire(void)
{
	const char *const inputs[] = { "vbb", "vbuck", "vdig", "vana", "vif", "vaux", "sw3",
		"afois-reset", "pins", "default", "stream", "null" };
	struct device dev = { 0 };
	for (unsigned int i = 0; i < ARRAY_SIZE(inputs); i++) {
		for (int n = 0; n < 2; n++) {
			struct imx386 s = { .dev = &dev, .module = &imx858_tele };
			start("none", "none");
			missing = inputs[i];
			missing_rc = n ? -EPROBE_DEFER : -ENODEV;
			int rc = imx386_get_supplies(&s);
			if (!rc)
				rc = imx858_tele_get_pins(&s);
			assert(rc == (!strcmp(missing, "null") ? -ENODEV : missing_rc));
			assert(!trace[0]);
		}
	}
	struct imx386 s = { .dev = &dev, .module = &imx858_tele };
	start("pins0", "none");
	missing = "";
	assert(!imx386_get_supplies(&s));
	assert(imx858_tele_get_pins(&s) == -EREMOTEIO);
	assert(!strcmp(trace, "pins0"));
	puts("resources 25");
}

static void check_other_consumers(void)
{
	const char *const front_rails[] = { "vbb", "vbuck", "sw1", "vif", "sw2" };
	struct device dev = { 0 };
	for (int i = 0; i < 5; i++) {
		struct imx386 s = { .dev = &dev, .module = &imx858_front };
		start("none", "none");
		missing = front_rails[i];
		missing_rc = -ENODEV;
		assert(imx386_get_supplies(&s) == -ENODEV && !trace[0]);
	}
	for (int i = 0; i < 2; i++) {
		for (int defer = 0; defer < 2; defer++) {
			struct imx386 s = { .dev = &dev };
			start("none", "none");
			missing = imx386_supply_names[i];
			missing_rc = defer ? -EPROBE_DEFER : -ENODEV;
			assert(imx386_get_supplies(&s) == (defer ? -EPROBE_DEFER : 0));
			if (!defer)
				assert(!s.supplies[i] && claims == 4);
			assert(!trace[0]);
		}
	}
	missing = "";
	const char *const off[] = { "reset1", "-sw2", "-vif", "-sw1", "-vbuck", "-vbb" };
	for (unsigned int i = 0; i < ARRAY_SIZE(off); i++) {
		for (int rollback = 0; rollback < 2; rollback++) {
			struct gpio_desc rst = { "reset", true };
			struct clk clk = { false };
			struct imx386 s = { .dev = &dev, .module = &imx858_front,
				.mclk = &clk, .reset = &rst };
			struct v4l2_subdev sd = { .sensor = &s };
			dev.sd = &sd;
			after_drop = true;
			start(rollback ? "clock1" : "none", off[i]);
			assert(!imx386_get_supplies(&s) && claims == 5);
			for (int j = 0; j < 5; j++)
				assert(!strcmp(rails[j].name, front_rails[j]));
			if (rollback) {
				assert(imx386_power_on(&dev) == -EREMOTEIO);
			} else {
				assert(!imx386_power_on(&dev));
				hit = true;
				assert(imx386_power_off(&dev) == -EIO);
			}
			assert(hit_off && s.power_fault && !clk.on && rst.asserted && errors == 1);
			assert(imx386_power_on(&dev) == -EIO && imx386_power_off(&dev) == -EIO);
			for (int j = 0; j < 5; j++)
				assert(!rails[j].refs);
		}
	}
	puts("other 21");
}

static void run(int peers, const char *fail, const char *off, bool dropped)
{
	struct gpio_desc rst = { "reset", true };
	struct clk clk = { false };
	struct device dev;
	struct imx386 s = { .dev = &dev, .mclk = &clk, .reset = &rst, .module = &imx858_tele };
	struct v4l2_subdev sd = { .sensor = &s };
	dev.sd = &sd;
	af = (struct gpio_desc){ "af", true };
	pins.active = false;
	after_drop = dropped;
	missing = "";
	start("none", "none");
	assert(!imx386_get_supplies(&s));
	assert(!imx858_tele_get_pins(&s));
	assert(!strcmp(trace, "pins0") && claims == 7);
	for (int i = 0; i < 7; i++) {
		assert(!strcmp(rails[i].name, expected[i]));
		/* All cameras share the first two rails and VIF. Main also uses LDO5. */
		int n = i < 2 || i == 4 ? __builtin_popcount(peers) : (i == 5 && (peers & 1));
		rails[i].others = rails[i].refs = n;
	}
	start(fail, off);
	int rc = imx386_power_on(&dev);
	assert(hit == !!strcmp(fail_on, "none"));
	if (strcmp(fail, "none")) {
		assert(rc == -EREMOTEIO);
	} else {
		assert(!rc && !af.asserted && !rst.asserted && clk.on && pins.active);
		for (int i = 0; i < 7; i++)
			assert(rails[i].refs == rails[i].others + 1);
		hit = true;
		rc = imx386_power_off(&dev);
		assert(rc == (hit_off ? -EIO : 0));
	}
	assert(!clk.on);
	assert(pins.active == (!dropped && !strcmp(off, "pins0")));
	assert(rst.asserted == (dropped || strcmp(off, "reset1") != 0));
	assert(af.asserted == (dropped || strcmp(off, "af1") != 0));
	assert(hit_off == !!strcmp(off, "none"));
	assert(s.power_fault == hit_off && errors == hit_off);
	for (int i = 0; i < 7; i++) {
		int left = off[0] == '-' && !strcmp(off+1, expected[i]) && !dropped;
		assert(rails[i].refs == rails[i].others + left);
	}
	printf("tele %d %s %s %d %s\n", peers, fail, off, dropped, trace);
	if (hit_off) {
		size_t n = strlen(trace);
		assert(imx386_power_on(&dev) == -EIO);
		assert(imx386_power_off(&dev) == -EIO);
		assert(strlen(trace) == n);
	} else {
		/* No shutdown fault: one subsequent clean cycle must work. */
		start("none", "none");
		assert(!imx386_power_on(&dev) && !imx386_power_off(&dev));
		for (int i = 0; i < 7; i++)
			assert(rails[i].refs == rails[i].others);
	}
}
#endif

int main(void)
{
	const char *const legacy[] = { "none", "+vbb", "+vbuck", "+vif", "+vdig", "+vana", "clock1" };
	const char *const front[] = { "none", "reset1", "+vbb", "+vbuck", "+sw1", "+vif", "+sw2",
		"reset0", "clock1" };
	for (int skip = 0; skip < 4; skip++)
		for (unsigned int i = 0; i < ARRAY_SIZE(legacy); i++)
			baseline(false, skip, legacy[i]);
	for (unsigned int i = 0; i < ARRAY_SIZE(front); i++)
		baseline(true, 0, front[i]);
#ifndef ORIGINAL
	const char *const up[] = { "none", "reset1", "af1", "+vbb", "+vbuck", "+vdig", "+vana",
		"+vif", "+vaux", "+sw3", "af0", "clock1", "pins1", "reset0" };
	const char *const down[] = { "reset1", "pins0", "af1", "-sw3", "-vaux", "-vif",
		"-vana", "-vdig", "-vbuck", "-vbb" };
	probe_cases();
	acquire();
	check_other_consumers();
	for (int peers = 0; peers < 8; peers++) {
		for (unsigned int i = 0; i < ARRAY_SIZE(up); i++)
			run(peers, up[i], "none", false);
		for (unsigned int i = 0; i < ARRAY_SIZE(down); i++) {
			for (int d = 0; d <= 1; d++) {
				run(peers, "none", down[i], d);
				run(peers, "reset0", down[i], d);
			}
		}
	}
#endif
	return 0;
}
