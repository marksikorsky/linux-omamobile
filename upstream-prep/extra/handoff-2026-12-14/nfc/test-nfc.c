// SPDX-License-Identifier: GPL-2.0-only
/* Mock clock, GPIO, IRQ and NCI core. No file descriptors or physical bus. */
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <stdio.h>
#include <errno.h>

typedef uint8_t u8;
typedef uint32_t u32;
#define BIT(b) (1U << (b))
#define container_of(p,t,m) ((t *)((char *)(p) - offsetof(t, m)))
#define exynos_clkout_pad_trace(pad, name) ((void)0)
struct regmap { unsigned int value; bool fail; };
struct clk_hw { int unused; };
static int regmap_read(struct regmap *r, unsigned int reg, unsigned int *value)
{
	assert(reg == 0x3e84);
	if (r->fail) return -EIO;
	*value = r->value;
	return 0;
}
static int regmap_update_bits(struct regmap *r, unsigned int reg, u32 mask, u32 val)
{
	assert(reg == 0x3e84 && mask == BIT(16) && !(val & ~mask));
	if (r->fail) return -EIO;
	r->value = (r->value & ~mask) | val;
	return 0;
}
#include "pad.inc"
static struct regmap regs;
static struct exynos_clkout_pad pad = { .regmap=&regs, .desc=exynos_clkout_zumapro_pads };

static void test_clock(void)
{
	u32 seed = 47;
	for (int i=0; i<1024; i++) {
		seed = seed*1664525u + 1013904223u;
		gs101_pad_en_active_low = i & 1;
		regs = (struct regmap){.value=seed};
		assert(!exynos_clkout_pad_enable(&pad.hw));
		assert(exynos_clkout_pad_is_enabled(&pad.hw));
		assert(regs.value == (seed | BIT(16)));
		exynos_clkout_pad_disable(&pad.hw);
		assert(!exynos_clkout_pad_is_enabled(&pad.hw));
		assert(regs.value == (seed & ~BIT(16)));
		regs.fail = true;
		assert(exynos_clkout_pad_enable(&pad.hw) == -EIO);
		assert(regs.value == (seed & ~BIT(16)));
	}
}

enum nxp_nci_mode { NXP_NCI_MODE_COLD, NXP_NCI_MODE_NCI, NXP_NCI_MODE_FW };
struct device { bool st54l; };
struct gpio_desc { int level; };
struct clk { bool on; };
struct i2c_client { struct device dev; void *data; int irq; bool adapter; };
struct nci_dev { struct nxp_nci_info *info; };
struct nxp_nci_phy_ops { int (*set_mode)(void *, enum nxp_nci_mode); };
struct nxp_nci_info {
	void *phy_id;
	struct device *pdev;
	const struct nxp_nci_phy_ops *phy_ops;
	unsigned int max_payload;
	bool st54l;
	enum nxp_nci_mode mode;
	struct nci_dev *ndev;
};
struct sk_buff { unsigned len; u8 *data; };
static struct gpio_desc reset;
static void gpiod_set_value_cansleep(struct gpio_desc *gpio, int val)
{
	if (!gpio) return;
	assert(gpio == &reset);
	gpio->level = val;
}
#define usleep_range(lo,hi) assert((lo) <= (hi))
#include "phy.inc"

static struct nxp_nci_info info;
static struct nci_dev ndev;
static struct nxp_nci_i2c_phy phy;
static struct clk clock_pad;
static const struct nxp_nci_phy_ops i2c_phy_ops = { .set_mode=nxp_nci_i2c_set_mode };
enum failure { OK, NO_BUS, PHY_ALLOC, RESET_PIN, FW_PIN, CLOCK, INFO_ALLOC, NCI_ALLOC,
	       NCI_REGISTER, IRQ };
static enum failure fail;
static bool allocated, registered, irq_held;
static int completed, step, timeout;
#define ERR(n) ((void *)(intptr_t)(n))
#define IS_ERR(p) ((intptr_t)(p) < 0)
#define PTR_ERR(p) ((int)(intptr_t)(p))
#define INIT_WORK(...) ((void)0)
#define init_completion(...) ((void)0)
#define mutex_init(...) ((void)0)
#define mutex_lock(...) ((void)0)
#define mutex_unlock(...) ((void)0)
#define cancel_work_sync(...) ((void)0)
#define nxp_nci_fw_work_complete(...) assert(false)
#define nci_get_drvdata(d) ((d)->info)
#define nci_set_drvdata(d,v) ((d)->info = (v))
#define nci_set_parent_dev(...) ((void)0)
static void nci_req_complete(struct nci_dev *d, int value)
{
	assert(d == &ndev);
	completed = value;
}
#define nci_allocate_device(...) allocate()
#define devm_kzalloc(d,n,f) allocate_state(n)
#define device_is_compatible(d,id) ((d)->st54l && !strcmp(id,"st,st54l"))
#ifndef ENOTSUPP
#define ENOTSUPP 524
#endif
enum { NCI_STATUS_OK=0, NCI_STATUS_SYNTAX_ERROR=5, NCI_OP_CORE_INIT_CMD=1,
       NCI_OP_CORE_SET_CONFIG_CMD=2 };
static void *allocate_state(size_t n)
{
	if (n == sizeof(info)) return fail == INFO_ALLOC ? NULL : &info;
	assert(n == sizeof(phy));
	return fail == PHY_ALLOC ? NULL : &phy;
}
static struct nci_dev *allocate(void)
{
	if (fail == NCI_ALLOC) return NULL;
	allocated=true;
	return &ndev;
}
static int nci_register_device(struct nci_dev *n)
{
	assert(n == &ndev && allocated && !registered && !reset.level);
	if (fail == NCI_REGISTER) return -EIO;
	registered=true;
	return 0;
}
static void nci_unregister_device(struct nci_dev *n)
{
	assert(n == &ndev && registered);
	registered=false;
}
static void nci_free_device(struct nci_dev *n)
{
	assert(n == &ndev && !registered && allocated);
	allocated=false;
}
static int nci_prop_cmd(struct nci_dev *n, int op, unsigned size, const u8 *bytes)
{
	assert(n == &ndev && reset.level && op == 2 && size == 2);
	assert(bytes[0] == 2 && bytes[1] == 1 && step == 0);
	return ++step == timeout ? -ETIMEDOUT : 0;
}
static int nci_core_cmd(struct nci_dev *n, int op, unsigned size, const u8 *bytes)
{
	assert(n == &ndev && reset.level);
	if (step == 1) {
		assert(op == NCI_OP_CORE_INIT_CMD && size == 2 && bytes[0] == 0 && bytes[1] == 0);
	} else {
		assert(step == 2 && op == NCI_OP_CORE_SET_CONFIG_CMD);
		assert(size == 14 && bytes[0] == 4 && bytes[12] + 256 * bytes[13] == 500);
	}
	return ++step == timeout ? -ETIMEDOUT : 0;
}
#include "nci.inc"

/* Linux allocates a virtual IRQ, independent of the GIC SPI checked in DT. */
enum { MOCK_VIRQ=501, GPIOD_OUT_LOW=0, IRQF_ONESHOT=8192, IRQF_TRIGGER_RISING=1 };
#define dev_dbg(...) ((void)0)
#define nfc_err(...) ((void)0)
#define dev_err_probe(d,e,...) (e)
#define i2c_check_functionality(a,f) (a)
#define i2c_set_clientdata(c,v) ((c)->data = (v))
#define i2c_get_clientdata(c) ((c)->data)
#define devm_acpi_dev_add_driver_gpios(...) (0)
#define ACPI_COMPANION(dev) (0)
#define irq_get_trigger_type(n) ((n)==MOCK_VIRQ ? 4 : 0)
#define request_threaded_irq(irq,top,thread,flags,name,d) claim_irq(irq,flags,name,d)
static struct gpio_desc *devm_gpiod_get(struct device *d, const char *id, int direction)
{
	assert(d && !strcmp(id,"enable") && direction == GPIOD_OUT_LOW);
	return fail == RESET_PIN ? ERR(-517) : &reset;
}
static struct gpio_desc *devm_gpiod_get_optional(struct device *d, const char *id, int direction)
{
	assert(d && !strcmp(id,"firmware") && direction == GPIOD_OUT_LOW);
	return fail == FW_PIN ? ERR(-517) : NULL;
}
static struct clk *devm_clk_get_optional_enabled(struct device *d, void *id)
{
	assert(d && !id);
	if (fail == CLOCK) return ERR(-517);
	assert(!exynos_clkout_pad_enable(&pad.hw));
	clock_pad.on=true;
	return &clock_pad;
}
static int claim_irq(int irq, int flags, const char *name, void *data)
{
	assert(irq == MOCK_VIRQ && flags == (4|IRQF_ONESHOT) && !strcmp(name,"nxp-nci_i2c"));
	assert(data == &phy && registered && clock_pad.on && !irq_held);
	if (fail == IRQ) return -EBUSY;
	irq_held=true;
	return 0;
}
static void free_irq(int irq, void *data)
{
	assert(irq == MOCK_VIRQ && data == &phy && irq_held);
	irq_held=false;
}
#include "bus.inc"

static void test_setup(bool st54l)
{
	assert(info.st54l == st54l && registered && irq_held && !reset.level);
	assert(!nxp_nci_open(&ndev) && reset.level == 1);
	assert(nxp_nci_open(&ndev) == -EBUSY);
	u8 value = 0;
	struct sk_buff rsp = {.len=1,.data=&value};
	completed = -1;
	if (st54l) {
		assert(!nxp_nci_st54l_mode_rsp(&ndev,&rsp) && completed == -1);
		value = 3;
		assert(!nxp_nci_st54l_mode_rsp(&ndev,&rsp) && completed == 3);
		rsp.len = 0;
		assert(!nxp_nci_st54l_mode_rsp(&ndev,&rsp) && completed == NCI_STATUS_SYNTAX_ERROR);
	} else {
		assert(nxp_nci_st54l_mode_rsp(&ndev,&rsp) == -ENOTSUPP && completed == -1);
	}
	for (timeout=0; timeout<=3; timeout++) {
		step=0;
		int r = nxp_nci_post_setup(&ndev);
		assert(r == ((st54l && timeout) ? -ETIMEDOUT : 0));
		assert(step == (st54l ? (timeout ? timeout : 3) : 0));
	}
	assert(!nxp_nci_close(&ndev) && !reset.level);
}
int main(void)
{
	test_clock();
	const int errors[] = { 0, -ENODEV, -ENOMEM, -517, -517, -517, -ENOMEM, -ENOMEM, -EIO, -EBUSY };
	int cases = 0;
	for (int st=0; st<2; st++) {
		for (fail=OK; fail<=IRQ; fail++) {
			struct i2c_client bus = {.dev.st54l=st,.adapter=fail!=NO_BUS,.irq=MOCK_VIRQ};
			info = (struct nxp_nci_info){0};
			phy = (struct nxp_nci_i2c_phy){0};
			regs = (struct regmap){.value=0x55a80200};
			assert(nxp_nci_i2c_probe(&bus) == errors[fail]);
			if (!fail) {
				test_setup(st);
				nxp_nci_i2c_remove(&bus);
			}
			if (clock_pad.on) {
				exynos_clkout_pad_disable(&pad.hw);
				clock_pad.on=false;
			}
			assert(!allocated && !registered && !irq_held && !reset.level);
			assert(regs.value == 0x55a80200);
			cases++;
		}
	}
	printf("PASS %d probe paths, 1024 clock patterns, setup and response checks\n", cases);
}
