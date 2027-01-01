/* Runs uno_max20087.c against a model of the chip and checks what it reads, writes and reports. The
 * model follows the ADI data sheet: reading ADC1 starts a conversion and clears ACC, the four ADC
 * registers then hold what CONFIG.MUX selects, and with CONFIG.CLR = 0 a status register is cleared
 * by reading it. It proves the driver against that description, not against a chip. */
#include "shim.h"

struct shim_prop shim_prop[8];
struct regmap shim_chip;
struct v4l2_subdev *shim_sd;
struct device shim_hwmon;
const struct hwmon_chip_info *shim_hwmon_info;
int shim_lock_errors;

#include "../../src/gmsl/uno_max20087.c"

static int failed, checks;
#define CHECK(cond, ...) \
	do { checks++; if (!(cond)) { failed++; printf("FAIL: " __VA_ARGS__); printf("\n"); } } while (0)

/* the model: what is on the pins, and how many status polls a conversion takes (0 = never ends) */
static struct { int ma[4], out_mv[4], vin_mv, vdd_mv, polls, pending, started; } chip;

static void chip_read(struct regmap *map, unsigned int reg)
{
	unsigned int mux = map->reg[REG_CONFIG] >> 6, n;
	int latched = !(map->reg[REG_CONFIG] & CONFIG_CLR);

	if (reg == REG_ADC(0)) {			/* starts a conversion, clears ACC */
		map->reg[REG_STAT1] &= ~STAT1_ACC;
		chip.pending = chip.polls;
		chip.started++;
	} else if (reg == REG_STAT1) {
		if (latched)
			map->reg[REG_STAT1] &= STAT1_ACC;
		if (chip.pending && !--chip.pending) {
			for (n = 0; n < 4; n++)
				map->reg[REG_ADC(n)] = mux == 0 ? chip.ma[n] / 3 :
						       mux == 1 ? chip.out_mv[n] / 70 : 0;
			if (mux == 2) {
				map->reg[REG_ADC(0)] = chip.vin_mv / 70;
				map->reg[REG_ADC(1)] = chip.vdd_mv / 25;
			}
			map->reg[REG_STAT1] |= STAT1_ACC;
		}
	} else if ((reg == 0x04 || reg == 0x05) && latched) {
		map->reg[reg] = 0;
	}
}

static struct i2c_client client;

static int probe(unsigned short addr, unsigned int id, const struct shim_prop *props, unsigned int count)
{
	memset(&shim_chip, 0, sizeof(shim_chip));
	memset(shim_prop, 0, sizeof(shim_prop));
	memcpy(shim_prop, props, count * sizeof(*props));
	memset(&chip, 0, sizeof(chip));
	chip.polls = 2;
	shim_chip.reg[REG_ID] = id;
	shim_chip.reg[REG_CONFIG] = 0x1f;		/* power-on reset: live status, all outputs on */
	shim_chip.on_read = chip_read;
	client.addr = addr;
	return shim_driver->probe(&client);
}

static long rd(enum hwmon_sensor_types type, u32 attr, int channel)
{
	long val = -1;
	int ret = shim_hwmon_info->ops->read(&shim_hwmon, type, attr, channel, &val);

	return ret ? ret : val;
}

static int wr(u32 attr, int channel, long val)
{
	return shim_hwmon_info->ops->write(&shim_hwmon, hwmon_in, attr, channel, val);
}

static const char *label(enum hwmon_sensor_types type, int channel)
{
	const char *s = "?";

	shim_hwmon_info->ops->read_string(&shim_hwmon, type, 0, channel, &s);
	return s;
}

static const char *faults(void)
{
	static char buf[4096];

	memset(buf, 0, sizeof(buf));
	dev_attr_faults.show(&shim_hwmon, NULL, buf);
	return buf;
}

static unsigned int reg(unsigned int addr)
{
	return shim_chip.reg[addr];
}

int main(void)
{
	const struct shim_prop none[1] = { { NULL, 0 } };
	const struct shim_prop two[] = { { "uno,outputs", 0x3 }, { "uno,first-camera", 8 } };
	const struct shim_prop bad[] = { { "uno,outputs", 0x10 } };
	const struct hwmon_ops *ops;
	int n;

	/* the second chip of the 12-camera card */
	CHECK(probe(0x29, 0x21, none, 0) == 0, "probe");
	ops = shim_hwmon_info->ops;
	CHECK(reg(REG_MASK) == MASK_ACC, "interrupt mask %#x", reg(REG_MASK));
	CHECK(reg(REG_CONFIG) == 0x0f, "CONFIG %#x: all outputs on, faults latched, convert on demand",
	      reg(REG_CONFIG));
	CHECK(!strcmp(label(hwmon_curr, 0), "cam4") && !strcmp(label(hwmon_in, 5), "cam7"),
	      "labels %s, %s", label(hwmon_curr, 0), label(hwmon_in, 5));
	CHECK(!strcmp(label(hwmon_in, 0), "VIN") && !strcmp(label(hwmon_in, 1), "VDD"), "supply labels");
	CHECK(ops->is_visible(NULL, hwmon_in, hwmon_in_enable, 2) == 0644, "enable must be writable");
	CHECK(ops->is_visible(NULL, hwmon_in, hwmon_in_input, 2) == 0444 &&
	      ops->is_visible(NULL, hwmon_curr, hwmon_curr_input, 0) == 0444, "readings are read-only");

	/* readings: 3 mA, 70 mV and 25 mV per count (data sheet Table 9) */
	chip.ma[0] = 123; chip.ma[1] = 0; chip.ma[2] = 270; chip.ma[3] = 600;
	for (n = 0; n < 4; n++) {
		chip.out_mv[n] = 11900 - 700 * n;
		CHECK(rd(hwmon_curr, hwmon_curr_input, n) == chip.ma[n] / 3 * 3, "curr%d %ld mA", n + 1,
		      rd(hwmon_curr, hwmon_curr_input, n));
		CHECK(reg(REG_CONFIG) >> 6 == MUX_CURRENT, "mux for a current reading");
	}
	for (n = 0; n < 4; n++) {
		CHECK(rd(hwmon_in, hwmon_in_input, 2 + n) == chip.out_mv[n] / 70 * 70, "in%d %ld mV", 2 + n,
		      rd(hwmon_in, hwmon_in_input, 2 + n));
		CHECK(reg(REG_CONFIG) >> 6 == MUX_VOUT, "mux for an output voltage");
	}
	chip.vin_mv = 12040; chip.vdd_mv = 3300;
	CHECK(rd(hwmon_in, hwmon_in_input, 0) == 12040, "VIN %ld mV", rd(hwmon_in, hwmon_in_input, 0));
	CHECK(rd(hwmon_in, hwmon_in_input, 1) == 3300, "VDD %ld mV", rd(hwmon_in, hwmon_in_input, 1));
	CHECK(reg(REG_CONFIG) >> 6 == MUX_SUPPLY, "mux for the supplies");
	CHECK((reg(REG_CONFIG) & 0x3f) == 0x0f, "a reading changed more than the mux: %#x", reg(REG_CONFIG));
	n = chip.started;
	rd(hwmon_curr, hwmon_curr_input, 0);
	CHECK(chip.started - n == 2, "one reading started %d conversions; expected the one it waits for "
	      "and the one its own read of the result starts", chip.started - n);

	/* switching one camera */
	CHECK(wr(hwmon_in_enable, 3, 0) == 0 && reg(REG_CONFIG) == (0x0d | MUX_CURRENT << 6), "cam5 off: %#x",
	      reg(REG_CONFIG));
	CHECK(rd(hwmon_in, hwmon_in_enable, 3) == 0 && rd(hwmon_in, hwmon_in_enable, 2) == 1, "enable read back");
	CHECK(wr(hwmon_in_enable, 3, 1) == 0 && (reg(REG_CONFIG) & 0x0f) == 0x0f, "cam5 on again");
	CHECK(wr(hwmon_in_enable, 3, 2) == -EINVAL, "enable takes 0 or 1");
	CHECK(wr(hwmon_in_enable, 0, 0) == -EOPNOTSUPP && wr(hwmon_in_enable, 1, 0) == -EOPNOTSUPP,
	      "the supplies cannot be switched");
	CHECK(rd(hwmon_in, hwmon_in_enable, 0) == -EOPNOTSUPP && rd(hwmon_in, hwmon_in_enable, 1) == -EOPNOTSUPP,
	      "and have no enable to read");
	CHECK(rd(hwmon_curr, hwmon_curr_input, 4) == -EINVAL && rd(hwmon_curr, hwmon_curr_crit_alarm, 4) == -EINVAL &&
	      rd(hwmon_in, hwmon_in_input, 6) == -EINVAL, "channels past the last output are refused");
	{
		const char *s = "?";

		CHECK(shim_hwmon_info->ops->read_string(&shim_hwmon, hwmon_in, 0, 6, &s) == -EINVAL &&
		      shim_hwmon_info->ops->read_string(&shim_hwmon, hwmon_curr, 0, 4, &s) == -EINVAL,
		      "labels past the last channel are refused");
	}
	CHECK(wr(hwmon_in_input, 2, 0) == -EOPNOTSUPP, "a reading cannot be written");

	/* faults: the chip forgets them when they are read, so the driver must not */
	shim_chip.reg[0x04] = BIT(6) | BIT(4);		/* OC2, UV2 */
	shim_chip.reg[REG_STAT1] |= BIT(2);		/* UVIN */
	CHECK(rd(hwmon_curr, hwmon_curr_crit_alarm, 1) == 1, "overcurrent on cam5 not reported");
	CHECK(reg(0x04) == 0, "the model did not clear on read");
	CHECK(rd(hwmon_curr, hwmon_curr_crit_alarm, 1) == 0, "an alarm must read 1 once");
	CHECK(rd(hwmon_in, hwmon_in_min_alarm, 3) == 1, "undervoltage on cam5 was lost with the overcurrent read");
	CHECK(rd(hwmon_in, hwmon_in_min_alarm, 0) == 1 && rd(hwmon_in, hwmon_in_min_alarm, 0) == 0, "VIN undervoltage");
	CHECK(rd(hwmon_curr, hwmon_curr_crit_alarm, 0) == 0 && rd(hwmon_in, hwmon_in_max_alarm, 3) == 0,
	      "alarm on an output that had none");
	/* a supply fault that a conversion's status poll reads away */
	shim_chip.reg[REG_STAT1] |= BIT(1);		/* OVDD */
	rd(hwmon_curr, hwmon_curr_input, 0);
	CHECK(!(reg(REG_STAT1) & BIT(1)), "the model kept OVDD");
	CHECK(rd(hwmon_in, hwmon_in_max_alarm, 1) == 1, "VDD overvoltage was lost during a conversion");

	shim_chip.reg[0x05] = BIT(7) | BIT(1);		/* TS4, OV3 */
	shim_chip.reg[REG_STAT1] |= BIT(5);		/* ISET */
	CHECK(!strcmp(faults(), "iset cam6:overvoltage cam7:overtemperature\n"), "faults: \"%s\"", faults());
	CHECK(!strcmp(faults(), "none\n"), "faults must be empty once read");
	CHECK(rd(hwmon_in, hwmon_in_max_alarm, 4) == 0, "the faults file must clear what it showed");

	/* a conversion that never ends is an error, not a stale number */
	chip.polls = 0;
	CHECK(rd(hwmon_curr, hwmon_curr_input, 0) == -ETIMEDOUT, "no timeout: %ld", rd(hwmon_curr, hwmon_curr_input, 0));
	CHECK(rd(hwmon_in, hwmon_in_input, 0) == -ETIMEDOUT, "no timeout on a voltage");
	CHECK(shim_lock_errors == 0, "%d lock errors", shim_lock_errors);

	/* properties and identity */
	CHECK(probe(0x28, 0x20, two, 2) == 0 && reg(REG_CONFIG) == 0x03, "uno,outputs: CONFIG %#x", reg(REG_CONFIG));
	CHECK(!strcmp(label(hwmon_curr, 3), "cam11"), "uno,first-camera: %s", label(hwmon_curr, 3));
	CHECK(probe(0x28, 0x20, none, 0) == 0 && !strcmp(label(hwmon_curr, 0), "cam0"), "first chip is cam0");
	CHECK(probe(0x2a, 0x20, none, 0) == 0 && !strcmp(label(hwmon_curr, 0), "cam8"), "third chip is cam8");
	CHECK(probe(0x28, 0x20, bad, 1) == -EINVAL, "an output mask of five bits was accepted");
	CHECK(probe(0x28, 0x10, none, 0) == -ENODEV, "a MAX20088 was accepted");
	CHECK(shim_chip.writes == 0, "a chip with the wrong id was written to");
	CHECK(shim_lock_errors == 0, "%d lock errors", shim_lock_errors);
	printf("%s: %d checks, %d failed\n", failed ? "FAIL" : "PASS", checks, failed);
	return failed != 0;
}
