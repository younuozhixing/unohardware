/* Runs uno_max96724.c's probe against a chip made of memory and checks the registers it leaves
 * behind, in the cards' merged mode and in the four-port mode. It proves the driver does what its
 * header says; it cannot prove the register map itself, which is ADI's and untested on hardware. */
#include "shim.h"

struct shim_prop shim_prop[8];
struct regmap shim_chip;
struct v4l2_subdev *shim_sd;

#include "../../src/gmsl/uno_max96724.c"

static int failed, checks;
#define CHECK(cond, ...) \
	do { checks++; if (!(cond)) { failed++; printf("FAIL: " __VA_ARGS__); printf("\n"); } } while (0)

static unsigned int reg(unsigned int addr)
{
	return shim_chip.reg[addr];
}

static int wrote(unsigned int addr)
{
	unsigned int i;

	for (i = 0; i < shim_chip.writes; i++)
		if (shim_chip.log[i] == addr)
			return 1;
	return 0;
}

static struct i2c_client client;

static int probe(const struct shim_prop *props, unsigned int count)
{
	memset(&shim_chip, 0, sizeof(shim_chip));
	memset(shim_prop, 0, sizeof(shim_prop));
	memcpy(shim_prop, props, count * sizeof(*props));
	shim_chip.reg[REG_DEV_ID] = DEV_ID_MAX96724;
	shim_chip.reg[REG_PHY0] = PHY_2X4;		/* reset values the driver's masks act on */
	shim_chip.reg[REG_BACKTOP12] = CSI_OUT_EN;
	return shim_driver->probe(&client);
}

static void merged(unsigned int links)
{
	const struct shim_prop props[] = { { "uno,links", links } };
	struct v4l2_mbus_frame_desc fd;
	unsigned int n, k, seen = 0;

	CHECK(probe(props, 1) == 0, "merged probe, links %#x", links);
	CHECK((reg(REG_PHY0) & 0x1f) == PHY_2X4, "PHY mode %#x, want 2 x 4", reg(REG_PHY0));
	CHECK(reg(REG_TX10(1)) >> 6 == 1, "controller 1 lane count field %u, want 1 (two lanes)",
	      reg(REG_TX10(1)) >> 6);
	CHECK(!(reg(REG_TX10(1)) & BIT(5)), "controller 1 is in C-PHY mode");
	for (n = 0; n < 2; n++)
		CHECK(reg(REG_DPLL(n)) == (BIT(5) | 15), "PHY%u rate %#x, want 1500 Mbps", n,
		      reg(REG_DPLL(n)));
	CHECK(reg(REG_PHY2) >> 4 == 0x3, "PHYs enabled %#x, want PHY0 and PHY1", reg(REG_PHY2) >> 4);
	CHECK(reg(REG_LINK) == (0xf0 | links), "links %#x", reg(REG_LINK));
	CHECK((reg(REG_PIPE_EN) & 0xf) == links, "pipes enabled %#x", reg(REG_PIPE_EN));
	for (n = 0; n < 4; n++) {
		unsigned int sel = reg(REG_PIPE_SEL(n)) >> (4 * (n & 1)) & 0xf;

		CHECK(sel == (n << 2 | 2), "pipe %u takes link %u pipe %u", n, sel >> 2, sel & 3);
		CHECK(reg(REG_MAP_EN_L(n)) == 0x07, "pipe %u: maps enabled %#x", n, reg(REG_MAP_EN_L(n)));
		CHECK(reg(REG_MAP_DEST(n)) == 0x15, "pipe %u: destination %#x, want controller 1", n,
		      reg(REG_MAP_DEST(n)));
		for (k = 0; k < 3; k++) {
			unsigned int src = reg(REG_MAP_SRC(n, k)), dst = reg(REG_MAP_DST(n, k));

			CHECK(src >> 6 == 0, "pipe %u map %u: source virtual channel %u", n, k, src >> 6);
			CHECK(dst >> 6 == n, "pipe %u map %u: leaves on virtual channel %u", n, k, dst >> 6);
			CHECK((src & 0x3f) == (dst & 0x3f), "pipe %u map %u: data type changed", n, k);
		}
		CHECK((reg(REG_MAP_SRC(n, 0)) & 0x3f) == DT_RAW10, "pipe %u: pixel data type", n);
		seen |= BIT(reg(REG_MAP_DST(n, 0)) >> 6);
	}
	CHECK(seen == 0xf, "virtual channels used %#x: two cameras share one", seen);
	/* nothing outside port A is touched: the other controllers and PHYs stay at reset */
	CHECK(!wrote(REG_TX10(0)) && !wrote(REG_TX10(2)) && !wrote(REG_TX10(3)), "lane count written on an unused controller");
	CHECK(!wrote(REG_DPLL(2)) && !wrote(REG_DPLL(3)), "rate written on an unused PHY");
	CHECK(!(reg(REG_BACKTOP12) & CSI_OUT_EN), "CSI-2 output on before streaming");
	CHECK(shim_chip.log[shim_chip.writes - 1] == REG_ONESHOT && reg(REG_ONESHOT) == links,
	      "setup must end with the link reset");

	CHECK(shim_sd->ops->pad->get_frame_desc(shim_sd, 4, &fd) == 0, "frame descriptor");
	CHECK(fd.num_entries == (unsigned int)__builtin_popcount(links), "%u streams described", fd.num_entries);
	for (n = 0, k = 0; n < 4; n++)
		if (links & BIT(n)) {
			CHECK(fd.entry[k].bus.csi2.vc == n, "stream %u on virtual channel %u", k,
			      fd.entry[k].bus.csi2.vc);
			k++;
		}
	CHECK(shim_sd->ops->pad->get_frame_desc(shim_sd, 5, &fd) == -EINVAL, "only port A has a descriptor");

	/* no camera locked: refuse to stream; with a lock, the output turns on and off */
	CHECK(shim_sd->ops->video->s_stream(shim_sd, 1) == -ENOLINK, "streamed with no link locked");
	shim_chip.reg[0x001a] = LINK_LOCKED;
	CHECK(shim_sd->ops->video->s_stream(shim_sd, 1) == 0 && (reg(REG_BACKTOP12) & CSI_OUT_EN), "stream on");
	CHECK(shim_sd->ops->video->s_stream(shim_sd, 0) == 0 && !(reg(REG_BACKTOP12) & CSI_OUT_EN), "stream off");

	/* the sysfs file finds the driver's state through the client data, which is the subdevice */
	{
		char buf[16] = "";

		shim_chip.reg[0x000b] = LINK_LOCKED;		/* link 2 */
		dev_attr_links_locked.show(&client.dev, NULL, buf);
		CHECK(!strcmp(buf, "0x5\n"), "links_locked reads \"%s\", want links 0 and 2", buf);
	}
}

static void four_ports(void)
{
	const struct shim_prop props[] = { { "uno,merged", 0 } };
	unsigned int n;

	CHECK(probe(props, 1) == 0, "four-port probe");
	CHECK((reg(REG_PHY0) & 0x1f) == PHY_4X2, "PHY mode %#x, want 4 x 2", reg(REG_PHY0));
	CHECK(reg(REG_PHY2) >> 4 == 0xf, "PHYs enabled %#x", reg(REG_PHY2) >> 4);
	for (n = 0; n < 4; n++) {
		CHECK(reg(REG_MAP_DEST(n)) == (n | n << 2 | n << 4), "pipe %u: destination %#x", n, reg(REG_MAP_DEST(n)));
		CHECK(reg(REG_MAP_DST(n, 0)) == DT_RAW10, "pipe %u: virtual channel must stay 0", n);
		CHECK(reg(REG_DPLL(n)) == (BIT(5) | 4), "PHY%u rate %#x, want 400 Mbps", n, reg(REG_DPLL(n)));
		CHECK(reg(REG_TX10(n)) >> 6 == 1, "controller %u lane count", n);
	}
}

static void refused(const char *name, u32 value)
{
	const struct shim_prop props[] = { { name, value } };

	CHECK(probe(props, 1) == -EINVAL, "%s = %u was accepted", name, value);
}

int main(void)
{
	const struct shim_prop none[1] = { { NULL, 0 } };

	merged(0xf);
	merged(0x5);			/* two cameras fitted: they keep their own virtual channels */
	CHECK(probe(none, 0) == 0 && (reg(REG_PHY0) & 0x1f) == PHY_2X4, "merged is the default");
	four_ports();
	refused("uno,merged", 2);
	refused("uno,links", 0);
	refused("uno,links", 0x10);
	refused("uno,csi-mbps-per-lane", 1600);
	refused("uno,csi-mbps-per-lane", 450);
	refused("uno,csi-data-type", 0x40);
	shim_chip.reg[REG_DEV_ID] = 0;
	memset(&shim_chip, 0, sizeof(shim_chip));
	CHECK(shim_driver->probe(&client) == -ENODEV, "a chip with the wrong id was accepted");
	printf("%s: %d checks, %d failed\n", failed ? "FAIL" : "PASS", checks, failed);
	return failed != 0;
}
