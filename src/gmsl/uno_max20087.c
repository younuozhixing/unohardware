// SPDX-License-Identifier: GPL-2.0
/*
 * GMSL2 adapter cards (ADP-G, ADP-G12): Analog Devices MAX20087 quad camera
 * power protector. One chip feeds four cameras over their coax; the 12-camera
 * card has three, at 0x28, 0x29 and 0x2a.
 *
 * The chip powers every output by itself after reset, so the cameras come up
 * without this driver. What it adds is what a camera that does not answer needs:
 * switching one camera's supply off and on, its current, its voltage and the
 * fault that took it down. It is a hwmon device:
 *
 *   in0   VIN, the 12 V camera rail      in1   VDD, the chip's own 3.3 V
 *   in2..in5    output voltage of OUT1..OUT4, with inN_enable to switch it
 *   curr1..curr4   output current of OUT1..OUT4
 *   *_min_alarm, *_max_alarm, currN_crit_alarm   undervoltage, overvoltage, overcurrent
 *   faults      every fault seen since it was last read, by name
 *
 * The labels say which camera an output feeds (cam0 to cam11).
 *
 * Registers, bit fields and the ADC scale factors are from the ADI
 * MAX20086-MAX20089 data sheet (Tables 2 to 9). Mainline has a regulator driver
 * for the family (max20086-regulator) which does not read the ADC or the fault
 * registers. This driver has not run on hardware.
 */
#include <linux/delay.h>
#include <linux/hwmon.h>
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/property.h>
#include <linux/regmap.h>
#include <linux/version.h>

#include "uno_compat.h"

#define MAX20087_OUTPUTS	4

#define REG_MASK		0x00	/* 1 = that fault does not pull INT low */
#define MASK_ACC		BIT(6)	/* ADC conversion complete */
#define REG_CONFIG		0x01
#define CONFIG_MUX		0xc0	/* what the ADC measures */
#define CONFIG_MUX_SHIFT	6
#define CONFIG_ENC		BIT(5)	/* convert continuously */
#define CONFIG_CLR		BIT(4)	/* 1 = status is live, 0 = latched until read */
#define CONFIG_EN		0x0f	/* output n enabled; the EN pin is tied high */
#define REG_ID			0x02
#define ID_PART			0x30
#define ID_MAX20087		0x20
#define REG_STAT1		0x03
#define STAT1_ACC		BIT(4)	/* conversion complete; reading ADC1 clears it */
#define REG_ADC(n)		(0x06 + (n))

#define MUX_CURRENT		0	/* ADC1-4: output current, 3 mA per count */
#define MUX_VOUT		1	/* ADC1-4: output voltage, 70 mV per count */
#define MUX_SUPPLY		2	/* ADC1: VIN at 70 mV, ADC2: VDD at 25 mV per count */

/*
 * Faults as this driver keeps them: STAT1 in bits 7:0, STAT2 in bits 23:8, so output n has the
 * four bits from 8 + 4n.
 */
#define FAULT_UVDD		BIT(0)
#define FAULT_OVDD		BIT(1)
#define FAULT_UVIN		BIT(2)
#define FAULT_OVIN		BIT(3)
#define FAULT_ISET		BIT(5)	/* current-limit resistor open or shorted */
#define FAULT_STAT1		(FAULT_UVDD | FAULT_OVDD | FAULT_UVIN | FAULT_OVIN | FAULT_ISET)
#define FAULT_UV(n)		BIT(8 + 4 * (n))
#define FAULT_OV(n)		BIT(9 + 4 * (n))
#define FAULT_OC(n)		BIT(10 + 4 * (n))
#define FAULT_TS(n)		BIT(11 + 4 * (n))	/* thermal shutdown */

#define ADC_POLL_US		1000
#define ADC_TRIES		50	/* the data sheet gives no conversion time */

struct max20087 {
	struct device *dev;
	struct regmap *regmap;
	struct mutex lock;	/* one conversion at a time; guards faults */
	u32 first;		/* the camera on OUT1 */
	u32 faults;		/* seen and not yet shown */
	char label[MAX20087_OUTPUTS][8];
};

static const struct regmap_config max20087_regmap = {
	.reg_bits = 8,
	.val_bits = 8,
	.max_register = 0x09,
};

/* Collect the status registers. They latch until read, so what is read is kept here. */
static int max20087_status(struct max20087 *priv)
{
	u8 stat[3];
	int ret;

	ret = regmap_bulk_read(priv->regmap, REG_STAT1, stat, sizeof(stat));
	if (ret)
		return ret;
	priv->faults |= (stat[0] & FAULT_STAT1) | stat[1] << 8 | stat[2] << 16;
	return 0;
}

/*
 * One conversion of the four ADC registers with the given selection. Reading ADC1 starts it and
 * clears ACC; ACC comes back when all four are done.
 */
static int max20087_convert(struct max20087 *priv, unsigned int mux, u8 *adc)
{
	struct regmap *map = priv->regmap;
	unsigned int val, tries;
	int ret;

	ret = regmap_update_bits(map, REG_CONFIG, CONFIG_MUX, mux << CONFIG_MUX_SHIFT);
	if (ret)
		return ret;
	ret = regmap_read(map, REG_ADC(0), &val);
	if (ret)
		return ret;
	for (tries = 0; tries < ADC_TRIES; tries++) {
		usleep_range(ADC_POLL_US, 2 * ADC_POLL_US);
		ret = regmap_read(map, REG_STAT1, &val);
		if (ret)
			return ret;
		priv->faults |= val & FAULT_STAT1;	/* this read cleared them in the chip */
		if (val & STAT1_ACC)
			return regmap_bulk_read(map, REG_ADC(0), adc, MAX20087_OUTPUTS);
	}
	return -ETIMEDOUT;
}

/* Report one fault bit and forget it, so an alarm reads 1 once per event. */
static int max20087_alarm(struct max20087 *priv, u32 bit, long *val)
{
	int ret = max20087_status(priv);

	if (ret)
		return ret;
	*val = !!(priv->faults & bit);
	priv->faults &= ~bit;
	return 0;
}

static int max20087_read_in(struct max20087 *priv, u32 attr, int channel, long *val)
{
	int out = channel - 2;		/* in0 is VIN, in1 is VDD, in2 to in5 the outputs */
	u8 adc[MAX20087_OUTPUTS];
	unsigned int config;
	int ret;

	if (channel < 0 || channel > 1 + MAX20087_OUTPUTS)
		return -EINVAL;
	switch (attr) {
	case hwmon_in_input:
		ret = max20087_convert(priv, out < 0 ? MUX_SUPPLY : MUX_VOUT, adc);
		if (ret)
			return ret;
		if (out < 0)
			*val = channel ? adc[1] * 25 : adc[0] * 70;
		else
			*val = adc[out] * 70;
		return 0;
	case hwmon_in_min_alarm:
		return max20087_alarm(priv, channel == 0 ? FAULT_UVIN :
				      channel == 1 ? FAULT_UVDD : FAULT_UV(out), val);
	case hwmon_in_max_alarm:
		return max20087_alarm(priv, channel == 0 ? FAULT_OVIN :
				      channel == 1 ? FAULT_OVDD : FAULT_OV(out), val);
	case hwmon_in_enable:
		if (out < 0)		/* the two supplies have no enable */
			return -EOPNOTSUPP;
		ret = regmap_read(priv->regmap, REG_CONFIG, &config);
		if (ret)
			return ret;
		*val = !!(config & BIT(out));
		return 0;
	default:
		return -EOPNOTSUPP;
	}
}

static int max20087_read(struct device *dev, enum hwmon_sensor_types type, u32 attr,
			 int channel, long *val)
{
	struct max20087 *priv = dev_get_drvdata(dev);
	u8 adc[MAX20087_OUTPUTS];
	int ret = -EOPNOTSUPP;

	mutex_lock(&priv->lock);
	if (type == hwmon_in) {
		ret = max20087_read_in(priv, attr, channel, val);
	} else if (type == hwmon_curr && attr == hwmon_curr_input) {
		if (channel >= MAX20087_OUTPUTS) {
			ret = -EINVAL;
		} else {
			ret = max20087_convert(priv, MUX_CURRENT, adc);
			if (!ret)
				*val = adc[channel] * 3;
		}
	} else if (type == hwmon_curr && attr == hwmon_curr_crit_alarm) {
		ret = channel < MAX20087_OUTPUTS ? max20087_alarm(priv, FAULT_OC(channel), val) :
						   -EINVAL;
	}
	mutex_unlock(&priv->lock);
	return ret;
}

/* inN_enable: a camera that hangs is restarted by taking its supply away and giving it back. */
static int max20087_write(struct device *dev, enum hwmon_sensor_types type, u32 attr,
			  int channel, long val)
{
	struct max20087 *priv = dev_get_drvdata(dev);
	int ret;

	if (type != hwmon_in || attr != hwmon_in_enable || channel < 2)
		return -EOPNOTSUPP;
	if (val != 0 && val != 1)
		return -EINVAL;
	mutex_lock(&priv->lock);
	ret = regmap_update_bits(priv->regmap, REG_CONFIG, BIT(channel - 2),
				 val ? BIT(channel - 2) : 0);
	mutex_unlock(&priv->lock);
	return ret;
}

static int max20087_read_string(struct device *dev, enum hwmon_sensor_types type, u32 attr,
				int channel, const char **str)
{
	struct max20087 *priv = dev_get_drvdata(dev);

	if (type == hwmon_curr) {
		if (channel < 0 || channel >= MAX20087_OUTPUTS)
			return -EINVAL;
		*str = priv->label[channel];
	} else if (channel < 0 || channel > 1 + MAX20087_OUTPUTS) {
		return -EINVAL;
	} else if (channel >= 2) {
		*str = priv->label[channel - 2];
	} else {
		*str = channel ? "VDD" : "VIN";
	}
	return 0;
}

static umode_t max20087_is_visible(const void *data, enum hwmon_sensor_types type, u32 attr,
				   int channel)
{
	return type == hwmon_in && attr == hwmon_in_enable ? 0644 : 0444;
}

static const struct hwmon_ops max20087_hwmon_ops = {
	.is_visible = max20087_is_visible,
	.read = max20087_read,
	.read_string = max20087_read_string,
	.write = max20087_write,
};

#define IN_SUPPLY	(HWMON_I_INPUT | HWMON_I_LABEL | HWMON_I_MIN_ALARM | HWMON_I_MAX_ALARM)
#define IN_OUTPUT	(IN_SUPPLY | HWMON_I_ENABLE)
#define CURR_OUTPUT	(HWMON_C_INPUT | HWMON_C_LABEL | HWMON_C_CRIT_ALARM)

static const struct hwmon_channel_info *max20087_info[] = {
	HWMON_CHANNEL_INFO(in, IN_SUPPLY, IN_SUPPLY, IN_OUTPUT, IN_OUTPUT, IN_OUTPUT, IN_OUTPUT),
	HWMON_CHANNEL_INFO(curr, CURR_OUTPUT, CURR_OUTPUT, CURR_OUTPUT, CURR_OUTPUT),
	NULL
};

static const struct hwmon_chip_info max20087_chip_info = {
	.ops = &max20087_hwmon_ops,
	.info = max20087_info,
};

/* Every fault since the last read, by name: "cam5:overcurrent cam5:undervoltage" or "none". */
static ssize_t faults_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	static const char * const supply[] = { "vdd-under", "vdd-over", "vin-under", "vin-over",
					       NULL, "iset" };
	static const char * const output[] = { "undervoltage", "overvoltage", "overcurrent",
					       "overtemperature" };
	struct max20087 *priv = dev_get_drvdata(dev);
	unsigned int n, k;
	ssize_t len = 0;
	u32 faults;
	int ret;

	mutex_lock(&priv->lock);
	ret = max20087_status(priv);
	faults = priv->faults;
	/* only a successful read hands the faults over: the chip clears its register on read, so
	 * faults already collected must survive a failed status read */
	if (!ret)
		priv->faults = 0;
	mutex_unlock(&priv->lock);
	if (ret)
		return ret;

	for (k = 0; k < ARRAY_SIZE(supply); k++)
		if (supply[k] && (faults & BIT(k)))
			len += sysfs_emit_at(buf, len, "%s ", supply[k]);
	for (n = 0; n < MAX20087_OUTPUTS; n++)
		for (k = 0; k < ARRAY_SIZE(output); k++)
			if (faults & BIT(8 + 4 * n + k))
				len += sysfs_emit_at(buf, len, "%s:%s ", priv->label[n], output[k]);
	if (!len)
		return sysfs_emit(buf, "none\n");
	buf[len - 1] = '\n';
	return len;
}
static DEVICE_ATTR_RO(faults);

static struct attribute *max20087_attrs[] = {
	&dev_attr_faults.attr,
	NULL
};
ATTRIBUTE_GROUPS(max20087);

static int max20087_probe(struct i2c_client *client)
{
	struct device *dev = &client->dev, *hwmon;
	struct max20087 *priv;
	unsigned int id, n;
	u32 outputs = CONFIG_EN;
	int ret;

	priv = devm_kzalloc(dev, sizeof(*priv), GFP_KERNEL);
	if (!priv)
		return -ENOMEM;
	priv->dev = dev;
	mutex_init(&priv->lock);
	priv->regmap = devm_regmap_init_i2c(client, &max20087_regmap);
	if (IS_ERR(priv->regmap))
		return PTR_ERR(priv->regmap);

	ret = regmap_read(priv->regmap, REG_ID, &id);
	if (ret)
		return dev_err_probe(dev, ret, "no answer from the power protector\n");
	if ((id & ID_PART) != ID_MAX20087)
		return dev_err_probe(dev, -ENODEV, "id %#x is not a MAX20087\n", id);

	/*
	 * The cards strap the three chips to 0x28, 0x29 and 0x2a in camera order, four cameras
	 * each; "uno,first-camera" names OUT1's camera where that does not hold. "uno,outputs"
	 * is the mask of outputs to power at load, all four unless told otherwise.
	 */
	priv->first = MAX20087_OUTPUTS * (client->addr & 0x3);
	device_property_read_u32(dev, "uno,first-camera", &priv->first);
	device_property_read_u32(dev, "uno,outputs", &outputs);
	if (outputs > CONFIG_EN || priv->first > 99 - MAX20087_OUTPUTS)
		return dev_err_probe(dev, -EINVAL, "invalid output mask or camera number\n");
	for (n = 0; n < MAX20087_OUTPUTS; n++)
		snprintf(priv->label[n], sizeof(priv->label[n]), "cam%u", priv->first + n);

	/*
	 * Convert on demand, latch faults until they are read, and keep the end of a conversion
	 * off the interrupt line, which the cards share between their chips.
	 */
	ret = regmap_write(priv->regmap, REG_MASK, MASK_ACC);
	if (ret)
		return dev_err_probe(dev, ret, "setup failed\n");
	ret = regmap_write(priv->regmap, REG_CONFIG, outputs);
	if (ret)
		return dev_err_probe(dev, ret, "setup failed\n");

	hwmon = devm_hwmon_device_register_with_info(dev, "uno_max20087", priv,
						     &max20087_chip_info, max20087_groups);
	if (IS_ERR(hwmon))
		return PTR_ERR(hwmon);
	dev_info(dev, "MAX20087: cameras %u to %u, outputs %#x on\n", priv->first,
		 priv->first + MAX20087_OUTPUTS - 1, outputs);
	return 0;
}

/* The I2C probe callback lost its second argument in Linux 6.3 (uno_compat.h). */
UNO_I2C_PROBE(max20087_probe)

static const struct i2c_device_id max20087_id[] = {
	{ "uno_max20087" },
	{ }
};
MODULE_DEVICE_TABLE(i2c, max20087_id);

static struct i2c_driver max20087_driver = {
	.driver = {
		.name = "uno_max20087",
	},
	.probe = UNO_I2C_PROBE_FN(max20087_probe),
	.id_table = max20087_id,
};
module_i2c_driver(max20087_driver);

MODULE_DESCRIPTION("UNO GMSL2 adapter cards: MAX20087 camera power protector");
MODULE_LICENSE("GPL");
