// SPDX-License-Identifier: GPL-2.0-only
/* Model the driver's real probe and remove paths with a synthetic chip ID. */
typedef uint64_t u64;
struct i2c_client { struct device dev; };
struct of_device_id { const char *compatible; void *data; };
#define CCI_REG16(addr) (0x10000 | (addr))
#include "match.h"

static struct imx386 sensor;
static struct clk mclk;
static int reads, firmware, registration, controls, entity, finalized, rpm;
static int imx386_internal_ops;

static const void *match(struct device *dev)
{
	for (unsigned int i = 0; imx386_of_match[i].compatible; i++)
		if (!strcmp(dev->of_node, imx386_of_match[i].compatible))
			return imx386_of_match[i].data;
	return NULL;
}

static int read_id(int reg, u64 *id)
{
	assert(reg == (0x10000 | 0x0016));
	assert(mclk.on && pins.active && !af.asserted && !xclr.asserted);
	assert(firmware && !registration && !reads++ && claims == 7);
	for (int i = 0; i < 7; i++)
		assert(rails[i].refs == 1);
	*id = !strcmp(missing, "mismatch") ? 0x0712 : 0x0858;
	return !strcmp(missing, "nack") ? -EREMOTEIO : 0;
}

static int stage(const char *name, int *resource)
{
	if (!strcmp(missing, name))
		return -EINVAL;
	assert(!*resource);
	*resource = 1;
	return 0;
}

#define devm_kzalloc(d, n, flags) memset(&sensor, 0, (n))
#define device_get_match_data(d) match(d)
#define of_device_is_compatible(np, c) (!strcmp(np, c))
#define v4l2_i2c_subdev_init(sub, client, ops) do { (sub)->sensor = s; dev->sd = sub; } while (0)
#define v4l2_i2c_subdev_set_name(...) ((void)0)
#define devm_cci_regmap_init_i2c(client, bits) ((void *)(client))
#define device_property_read_u32_array(...) ((void)0)
#define device_property_read_u32(...) ((void)0)
#define devm_clk_get(...) (!strcmp(missing, "mclk") ? ERR_PTR(-EPROBE_DEFER) : &mclk)
#define imx386_load_data(s) stage("firmware", &firmware)
#define release_firmware(f) assert(firmware-- == 1)
#define imx386_check_link_freqs(s) (!strcmp(missing, "link") ? -EINVAL : 0)
#define imx386_find_mode(...) NULL
#define cci_read(map, reg, id, err) read_id(reg, id)
#define dev_info(...) ((void)0)
#define imx386_init_controls(s) stage("controls", &controls)
#define V4L2_SUBDEV_FL_HAS_DEVNODE 1
#define MEDIA_ENT_F_CAM_SENSOR 1
#define MEDIA_PAD_FL_SOURCE 1
#define media_entity_pads_init(...) stage("pads", &entity)
#define v4l2_subdev_init_finalize(...) stage("finalize", &finalized)
#define pm_runtime_set_active(...) ((void)0)
#define pm_runtime_enable(...) assert(!rpm++)
#define pm_runtime_disable(...) assert(rpm-- == 1)
#define pm_runtime_idle(...) ((void)0)
#define pm_runtime_set_suspended(...) ((void)0)
#define pm_runtime_status_suspended(...) false
#define v4l2_async_register_subdev_sensor(...) stage("register", &registration)
#define v4l2_async_unregister_subdev(...) assert(registration-- == 1)
#define v4l2_subdev_cleanup(...) assert(finalized-- == 1)
#define media_entity_cleanup(...) assert(entity-- == 1)
#define v4l2_ctrl_handler_free(...) assert(controls-- == 1)
#define i2c_get_clientdata(client) ((client)->dev.sd)
#include "probe.h"

static void probe_cases(void)
{
	static const struct {
		const char *fault;
		int rc;
		int id_reads;
	} tests[] = {
		{ "sw3", -ENODEV, 0 }, { "sw3", -EPROBE_DEFER, 0 },
		{ "mclk", -EPROBE_DEFER, 0 }, { "reset", -ENODEV, 0 },
		{ "afois-reset", -ENODEV, 0 }, { "stream", -ENODEV, 0 },
		{ "firmware", -EINVAL, 0 }, { "link", -EINVAL, 0 },
		{ "+sw3", -EREMOTEIO, 0 }, { "reset0", -EREMOTEIO, 0 },
		{ "mismatch", -ENODEV, 1 }, { "nack", -EREMOTEIO, 1 },
		{ "controls", -EINVAL, 1 }, { "pads", -EINVAL, 1 },
		{ "finalize", -EINVAL, 1 }, { "register", -EINVAL, 1 },
		{ "", 0, 1 }
	};

	for (unsigned int i = 0; i < ARRAY_SIZE(tests); i++) {
		struct i2c_client client = { .dev.of_node = "google,komodo-imx858-tele" };
		missing = tests[i].fault;
		missing_rc = tests[i].rc;
		xclr = (struct gpio_desc){ "reset", true };
		af = (struct gpio_desc){ "af", true };
		reads = 0;
		start(missing, "none");
		int rc = imx386_probe(&client);

		assert(rc == tests[i].rc && reads == tests[i].id_reads);
		assert(sensor.module == &imx858_tele && sensor.chip_id == 0x0858);
		if (i < 8)
			assert(!strchr(trace, '+') && !strstr(trace, "clock1"));
		if (!rc) {
			assert(registration && reads && rpm && mclk.on);
			imx386_remove(&client);
		}
		assert(!firmware && !registration && !controls && !finalized && !entity && !rpm);
		assert(xclr.asserted && af.asserted && !mclk.on && !pins.active);
		for (int j = 0; j < claims; j++)
			assert(rails[j].refs == 0);
	}
	printf("probe %zu\n", ARRAY_SIZE(tests));
}
