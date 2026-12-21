// SPDX-License-Identifier: GPL-2.0-only
/* Host-side firmware parser and endpoint tests. No I2C access. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16, __le16;
typedef uint32_t u32, __le32;
typedef uint64_t u64;
typedef int64_t s64;
#define __packed __attribute__((packed))
#define U32_MAX UINT32_MAX
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#define le16_to_cpu(x) (x)
#define le32_to_cpu(x) (x)
#define get_unaligned_le16(p) ((p)[0] | (p)[1] << 8)
#define max_t(t, a, b) ((t)(a) > (t)(b) ? (t)(a) : (t)(b))
#define DIV_ROUND_UP(a, b) (((a) + (b) - 1) / (b))
#define DIV64_U64_ROUND_UP DIV_ROUND_UP
#define ALIGN(a, b) (DIV_ROUND_UP(a, b) * (b))
#define dev_warn(...) ((void)0)
#define dev_err(...) ((void)0)
#define dev_err_probe(dev, err, ...) (err)
#define devm_kcalloc(dev, n, size, flags) allocate(n, size)
#define device_property_read_string(dev, key, name) (*(name) = "front.bin", 0)
#define request_firmware(dest, name, dev) ((void)(name), *(dest) = &fw, 0)
#define fwnode_graph_get_next_endpoint(dev, prev) (present ? &ep_mock : NULL)
#define fwnode_handle_put(ep) ((void)0)
#define v4l2_fwnode_endpoint_alloc_parse(ep, bus) (*(bus) = link_mock, 0)
#define v4l2_fwnode_endpoint_free(bus) ((void)0)

enum { V4L2_MBUS_UNKNOWN, V4L2_MBUS_CSI2_DPHY, V4L2_MBUS_CSI2_CPHY };
struct firmware { u8 data[65536]; size_t size; };
struct v4l2_rect { u32 left, top, width, height; };
struct fwnode_handle { int dummy; };
struct v4l2_fwnode_endpoint {
	unsigned int bus_type, nr_of_link_frequencies;
	s64 link_frequencies[1];
	struct { struct { unsigned int num_data_lanes; } mipi_csi2; } bus;
};

#include "mode-types.h"
struct imx386 {
	const struct firmware *fw;
	u32 chip_id, num_modes, num_link_freqs, max_line_mbps;
	u32 code, exposure_margin, num_init_regs;
	const struct imx386_reg *init_regs;
	struct imx386_mode modes[IMX386_MAX_MODES];
	struct v4l2_rect native;
	s64 link_freqs[IMX386_MAX_MODES];
	bool komodo_front;
};

static struct firmware fw;
static struct fwnode_handle ep_mock;
static struct v4l2_fwnode_endpoint link_mock;
static bool present;
static const u32 imx386_mbus_codes[] = { 0, 1, 2, 3 };
static void *buffers[IMX386_MAX_MODES + 1];
static unsigned int used;

static void *allocate(size_t count, size_t size)
{
	assert(used < ARRAY_SIZE(buffers));
	return buffers[used++] = calloc(count, size);
}

#include "modes.h"

static int parse(bool front, bool have_ep, int bus, unsigned int lanes, s64 freq)
{
	struct imx386 sensor = { .chip_id = 0x0858, .komodo_front = front };
	int rc;

	present = have_ep;
	link_mock.bus_type = bus;
	link_mock.bus.mipi_csi2.num_data_lanes = lanes;
	link_mock.nr_of_link_frequencies = 1;
	link_mock.link_frequencies[0] = freq;
	rc = imx386_load_data(&sensor);
	if (!rc)
		rc = imx386_check_link_freqs(&sensor);
	if (!rc) {
		const struct imx386_mode *best = imx386_find_mode(&sensor, UINT16_MAX, UINT16_MAX);

		assert(best && best->width == 3840 && best->height == 2736);
		assert(sensor.code == 0 && sensor.num_modes == 5 && sensor.num_link_freqs == 1);
		for (unsigned int i = 0; i < sensor.num_modes; i++)
			assert(sensor.modes[i].width && sensor.modes[i].link_freq == freq);
	}
	while (used)
		free(buffers[--used]);
	return rc;
}

int main(void)
{
	const int c = V4L2_MBUS_CSI2_CPHY, d = V4L2_MBUS_CSI2_DPHY;
	const s64 rate = 980992000;
	FILE *in = fopen("/front.bin", "rb");

	static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__);
	assert(in);
	fw.size = fread(fw.data, 1, sizeof(fw.data), in);
	assert(!ferror(in) && feof(in) && fw.size > 28);
	fclose(in);
	assert(parse(true, true, c, 3, rate) == 0);
	assert(parse(true, false, c, 3, rate) == -ENXIO);
	assert(parse(true, true, d, 3, rate) == -EINVAL);
	assert(parse(true, true, c, 2, rate) == -EINVAL);
	assert(parse(true, true, c, 3, rate + 1) == -EINVAL);
	assert(parse(false, true, d, 4, rate) == 0);
	fw.size--;
	assert(parse(true, true, c, 3, rate) == -EINVAL);
	fw.size++;
	fw.data[8] ^= 1;
	assert(parse(true, true, c, 3, rate) == -EINVAL);
	puts("Driver firmware parser and link selection: 8 cases passed");
}
