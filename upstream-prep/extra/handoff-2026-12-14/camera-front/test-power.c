// SPDX-License-Identifier: GPL-2.0-only
/* Compile the driver's actual power functions with host mocks. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define IMX386_NUM_SUPPLIES 5

struct regulator { int id; };
struct gpio_desc { bool asserted; };
struct clk { bool running; };
struct imx386;
struct v4l2_subdev { struct imx386 *sensor; };
struct device { struct v4l2_subdev *sd; };
struct imx386 {
	struct device *dev;
	struct regulator *supplies[IMX386_NUM_SUPPLIES];
	struct clk *mclk;
	struct gpio_desc *reset;
	bool komodo_front;
	unsigned int delays_us[3];
};
#define dev_get_drvdata(dev) ((dev)->sd)
#define to_imx386(sd) ((sd)->sensor)
#define dev_err(dev, ...) do { errors++; } while (0)

static int errors, attempts, fail_on, fail_off, active;
static char trace[512];

static void record(const char *name, int delay)
{
	size_t n = strlen(trace);
	int len = snprintf(trace + n, sizeof(trace) - n, "%s%d ", name, delay);

	assert(len > 0 && (size_t)len < sizeof(trace) - n);
}

static int gpiod_set_value_cansleep(struct gpio_desc *g, int value)
{
	record("reset", value);
	if (++attempts == fail_on)
		return -EIO;
	g->asserted = value;
	return 0;
}

static int regulator_enable(struct regulator *r)
{
	assert(r && !(active & (1 << r->id)));
	record("+", r->id);
	if (++attempts == fail_on)
		return -EIO;
	active |= 1 << r->id;
	return 0;
}

static int regulator_disable(struct regulator *r)
{
	assert(r && (active & (1 << r->id)));
	assert((active & ~((1 << (r->id + 1)) - 1) & ~(1 << fail_off)) == 0);
	record("-", r->id);
	if (fail_off == r->id)
		return -EBUSY;
	active &= ~(1 << r->id);
	return 0;
}

static int clk_prepare_enable(struct clk *c)
{
	assert(!c->running);
	record("clk", 1);
	if (++attempts == fail_on)
		return -EIO;
	c->running = true;
	return 0;
}

static void clk_disable_unprepare(struct clk *c)
{
	assert(c->running);
	record("clk", 0);
	c->running = false;
}

static void fsleep(unsigned int us)
{
	record("us", us);
}

#include "power.h"

static void cycle(bool front, int skip, int fail, int off)
{
	struct regulator rails[IMX386_NUM_SUPPLIES];
	struct gpio_desc reset = { true };
	struct clk clock = { false };
	struct device dev;
	struct imx386 s = {
		.dev = &dev, .mclk = &clock, .reset = &reset,
		.komodo_front = front, .delays_us = {1000, 1000, 10000},
	};
	struct v4l2_subdev sd = { &s };
	int i, rc;

	dev.sd = &sd;
	errors = attempts = active = 0;
	trace[0] = 0;
	fail_on = fail;
	fail_off = off;
	for (i = 0; i < IMX386_NUM_SUPPLIES; i++) {
		rails[i].id = i;
		if (!(skip & (1 << i)))
			s.supplies[i] = &rails[i];
	}
	rc = imx386_power_on(&dev);
	if (fail) {
		assert(rc == -EIO && !clock.running && reset.asserted);
		assert(errors == (off < IMX386_NUM_SUPPLIES));
	} else {
		assert(!rc && clock.running && !reset.asserted && active == (31 ^ skip));
		if (front)
			assert(!strcmp(trace, "reset1 +0 +1 +2 +3 us1000 +4 us3000 reset0 clk1 us6000 "));
		rc = imx386_power_off(&dev);
		assert(rc == (off < IMX386_NUM_SUPPLIES ? -EBUSY : 0));
		assert(!clock.running && reset.asserted);
	}
	assert(active == (off < IMX386_NUM_SUPPLIES ? 1 << off : 0));
	if (!front)
		printf("legacy %d %d %s\n", skip, fail, trace);
	else if (!fail && off == IMX386_NUM_SUPPLIES)
		printf("front %s\n", trace);
	if (front && (fail == 7 || fail == 8))
		assert(strstr(trace, "reset1 us1000 -4 -3 -2 -1 us7000 -0 us2000 "));
}

int main(void)
{
	int skip, i;

	/* Keep the original IMX386/712/858 behaviour with either optional rail absent. */
	for (skip = 0; skip < 4; skip++) {
		int last = 7 - __builtin_popcount(skip);

		cycle(false, skip, 0, 5);
		for (i = 2; i <= last; i++)
			cycle(false, skip, i, 5);
	}
#ifdef FRONT
	for (i = 0; i < 5; i++)
		printf("supply %d %s\n", i, imx858_front_supplies[i].name);
	for (i = 0; i <= 8; i++)
		cycle(true, 0, i, 5);
	for (i = 0; i < 5; i++) {
		cycle(true, 0, 0, i);
		cycle(true, 0, 8, i);
	}
#endif
	return 0;
}
