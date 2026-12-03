// SPDX-License-Identifier: GPL-2.0
/*
 * GMSL2 adapter cards (ADP-G, ADP-G12): Analog Devices MAX96724 quad deserializer.
 *
 * Sets the chip up the way the cards are wired: four GMSL2 coax inputs merged
 * onto the two lanes DA0 and DA1 of CSI-2 port A, one virtual channel per
 * camera. Link n -> video pipe n -> CSI-2 controller 1 (port A), VC n.
 * The 12-camera card carries three of these chips, one per camera port, so
 * camera 4p + v arrives on port p as virtual channel v.
 *
 * "uno,merged = <0>" selects the other wiring instead: four separate 2-lane
 * ports, link n -> pipe n -> controller n -> PHY n. No UNO card is built so.
 *
 * Register addresses and bit fields are from the ADI MAX96724/F/R data sheet
 * register map; the merged set-up follows the sequence ADI's tools and Linux's
 * max96712 driver use for port A in 2 x 4 mode. This driver has not run on
 * hardware.
 *
 * The camera serializers and image sensors are not handled here; they sit
 * behind the GMSL control channel and need their own drivers.
 * The MAX20087 camera power protector powers all four outputs after reset
 * (CONFIG register default 0x1f, EN pin tied high), so no driver is needed to
 * bring the cameras up; Linux has one (max20086-regulator) for readback.
 */
#include <linux/delay.h>
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/property.h>
#include <linux/regmap.h>
#include <linux/version.h>
#include <media/v4l2-subdev.h>

#define MAX96724_LINKS		4

#define REG_LINK		0x0006	/* [7:4] GMSL2 per link, [3:0] link enable */
#define REG_DEV_ID		0x000d
#define DEV_ID_MAX96724		0xa2
#define REG_PWR1		0x0013
#define PWR1_RESET_ALL		BIT(6)
#define REG_ONESHOT		0x0018	/* [3:0] one-shot link reset */
#define REG_PIPE_SEL(n)		(0x00f0 + (n) / 2)	/* per pipe: link << 2 | serializer pipe */
#define REG_PIPE_EN		0x00f4	/* [3:0] */
#define REG_BACKTOP12		0x040b
#define CSI_OUT_EN		BIT(1)
#define REG_DPLL(n)		(0x0415 + 3 * (n))	/* [4:0] rate / 100 Mbps, [5] use it */
#define REG_PHY0		0x08a0
#define PHY_4X2			BIT(0)
#define PHY_2X4			BIT(2)
#define REG_PHY2		0x08a2	/* [7:4] PHY enable */
#define PHY_PORT_A		0x3	/* 2 x 4 mode: PHY0 and PHY1 make port A */
#define CTRL_PORT_A		1	/* 2 x 4 mode: controller 1 drives port A */
#define REG_TX10(n)		(0x090a + 0x40 * (n))	/* [7:6] data lanes - 1, [5] C-PHY */
#define REG_MAP_EN_L(n)		(0x090b + 0x40 * (n))
#define REG_MAP_SRC(n, k)	(0x090d + 0x40 * (n) + 2 * (k))	/* VC << 6 | data type */
#define REG_MAP_DST(n, k)	(0x090e + 0x40 * (n) + 2 * (k))
#define REG_MAP_DEST(n)		(0x092d + 0x40 * (n))	/* 2 bits per map: CSI-2 controller */

#define SER_PIPE_Z		2	/* default video pipe of a GMSL2 serializer */
#define DT_FRAME_START		0x00
#define DT_FRAME_END		0x01
#define DT_RAW10		0x2b

static const u16 lock_reg[MAX96724_LINKS] = { 0x001a, 0x000a, 0x000b, 0x000c };
#define LINK_LOCKED		BIT(3)

struct max96724 {
	struct device *dev;
	struct regmap *regmap;
	struct v4l2_subdev sd;
	struct media_pad pads[2 * MAX96724_LINKS];	/* 0-3 GMSL in, 4-7 CSI-2 out */
	u32 links;		/* bit n: camera n fitted */
	u32 mbps;		/* CSI-2 rate per lane */
	u32 data_type;
	u32 merged;		/* all cameras on port A, camera n on virtual channel n */
};

static const struct regmap_config max96724_regmap = {
	.reg_bits = 16,
	.val_bits = 8,
	.max_register = 0x1f17,
};

/* Which links are locked, as a bit mask. A register read that fails is an error rather than
 * "not locked": a dead I2C bus must not be reported as a coax link that is down. */
static int max96724_locked(struct max96724 *priv, unsigned int *mask)
{
	unsigned int val, i;
	int ret;

	*mask = 0;
	for (i = 0; i < MAX96724_LINKS; i++) {
		ret = regmap_read(priv->regmap, lock_reg[i], &val);
		if (ret)
			return ret;
		if (val & LINK_LOCKED)
			*mask |= BIT(i);
	}
	return 0;
}

/* Route one video pipe's pixel data and its frame start / end to a CSI-2 controller. The camera
 * sends on virtual channel 0; it leaves on virtual channel vc.
 */
static int max96724_map(struct max96724 *priv, unsigned int pipe, unsigned int ctrl,
			unsigned int vc)
{
	const u8 types[] = { priv->data_type, DT_FRAME_START, DT_FRAME_END };
	struct regmap *map = priv->regmap;
	unsigned int k;
	int ret;

	for (k = 0; k < ARRAY_SIZE(types); k++) {
		ret = regmap_write(map, REG_MAP_SRC(pipe, k), types[k]);
		if (ret)
			return ret;
		ret = regmap_write(map, REG_MAP_DST(pipe, k), vc << 6 | types[k]);
		if (ret)
			return ret;
	}
	ret = regmap_write(map, REG_MAP_DEST(pipe), ctrl | ctrl << 2 | ctrl << 4);
	if (ret)
		return ret;
	return regmap_write(map, REG_MAP_EN_L(pipe), 0x07);
}

static int max96724_setup(struct max96724 *priv)
{
	struct regmap *map = priv->regmap;
	unsigned int n, phys;
	int ret;

	/* The chip drops off the bus while it resets, so the write may not be acknowledged. */
	regmap_write(map, REG_PWR1, PWR1_RESET_ALL);
	msleep(100);

	ret = regmap_update_bits(map, REG_BACKTOP12, CSI_OUT_EN, 0);
	if (ret)
		return ret;
	/* all links GMSL2; enable only the fitted ones so the others do not hunt for lock.
	 * Every write is checked: a chip that NAKs one of these has links that never lock, and
	 * a bare -ENOLINK at stream time would not say why. */
	ret = regmap_write(map, REG_LINK, 0xf0 | priv->links);
	if (ret)
		return ret;
	/* merged: two 4-lane ports, of which port A is used with two lanes;
	 * otherwise four independent 2-lane D-PHY ports
	 */
	ret = regmap_update_bits(map, REG_PHY0, PHY_4X2 | PHY_2X4,
				 priv->merged ? PHY_2X4 : PHY_4X2);
	if (ret)
		return ret;

	if (priv->merged) {
		ret = regmap_update_bits(map, REG_TX10(CTRL_PORT_A), 0xe0, 1 << 6);
		if (ret)
			return ret;
		for (n = 0; n < 2; n++) {	/* port A is clocked by PHY0 and PHY1 */
			ret = regmap_update_bits(map, REG_DPLL(n), 0x3f,
						 BIT(5) | priv->mbps / 100);
			if (ret)
				return ret;
		}
	}
	for (n = 0; n < MAX96724_LINKS; n++) {
		unsigned int shift = 4 * (n & 1);

		ret = regmap_update_bits(map, REG_PIPE_SEL(n), 0xf << shift,
					 (n << 2 | SER_PIPE_Z) << shift);
		if (ret)
			return ret;
		if (priv->merged) {
			ret = max96724_map(priv, n, CTRL_PORT_A, n);
			if (ret)
				return ret;
			continue;
		}
		ret = regmap_update_bits(map, REG_TX10(n), 0xe0, 1 << 6);
		if (ret)
			return ret;
		ret = regmap_update_bits(map, REG_DPLL(n), 0x3f, BIT(5) | priv->mbps / 100);
		if (ret)
			return ret;
		ret = max96724_map(priv, n, n, 0);
		if (ret)
			return ret;
	}
	ret = regmap_update_bits(map, REG_PIPE_EN, 0x0f, priv->links);
	if (ret)
		return ret;
	phys = priv->merged ? PHY_PORT_A : priv->links;
	ret = regmap_update_bits(map, REG_PHY2, 0xf0, phys << 4);
	if (ret)
		return ret;
	/* restart link training with the new settings */
	return regmap_write(map, REG_ONESHOT, priv->links);
}

static int max96724_s_stream(struct v4l2_subdev *sd, int enable)
{
	struct max96724 *priv = container_of(sd, struct max96724, sd);

	if (enable) {
		unsigned int locked = 0;
		int ret = max96724_locked(priv, &locked);

		if (ret)
			return ret;
		if (!locked)
			return -ENOLINK;
		if (locked != priv->links)
			dev_warn(priv->dev, "links locked %#x, expected %#x\n", locked,
				 priv->links);
	}
	return regmap_update_bits(priv->regmap, REG_BACKTOP12, CSI_OUT_EN, enable ? CSI_OUT_EN : 0);
}

static const struct v4l2_subdev_video_ops max96724_video_ops = {
	.s_stream = max96724_s_stream,
};

/* Which camera is on which virtual channel of the merged output, for the receiver. The 5.15
 * kernel's frame descriptor has no CSI-2 fields, so there the mapping is the fixed one in the
 * header of this file.
 */
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 1, 0)
static int max96724_get_frame_desc(struct v4l2_subdev *sd, unsigned int pad,
				   struct v4l2_mbus_frame_desc *fd)
{
	struct max96724 *priv = container_of(sd, struct max96724, sd);
	unsigned int n;

	if (!priv->merged || pad != MAX96724_LINKS)
		return -EINVAL;
	memset(fd, 0, sizeof(*fd));
	fd->type = V4L2_MBUS_FRAME_DESC_TYPE_CSI2;
	for (n = 0; n < MAX96724_LINKS; n++) {
		struct v4l2_mbus_frame_desc_entry *entry = &fd->entry[fd->num_entries];

		if (!(priv->links & BIT(n)))
			continue;
		entry->bus.csi2.vc = n;
		entry->bus.csi2.dt = priv->data_type;
		fd->num_entries++;
	}
	return 0;
}

static const struct v4l2_subdev_pad_ops max96724_pad_ops = {
	.get_frame_desc = max96724_get_frame_desc,
};
#endif

static const struct v4l2_subdev_ops max96724_ops = {
	.video = &max96724_video_ops,
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 1, 0)
	.pad = &max96724_pad_ops,
#endif
};

static ssize_t links_locked_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	/* v4l2_i2c_subdev_init() makes the client data the subdevice, not this structure */
	struct v4l2_subdev *sd = i2c_get_clientdata(to_i2c_client(dev));
	struct max96724 *priv = container_of(sd, struct max96724, sd);
	unsigned int mask = 0;
	int ret = max96724_locked(priv, &mask);

	if (ret)		/* the bus failed, not the links: the caller must not read 0 as "none" */
		return ret;
	return sysfs_emit(buf, "%#x\n", mask);
}
static DEVICE_ATTR_RO(links_locked);

static struct attribute *max96724_attrs[] = {
	&dev_attr_links_locked.attr,
	NULL
};
ATTRIBUTE_GROUPS(max96724);

static int max96724_probe(struct i2c_client *client)
{
	struct device *dev = &client->dev;
	struct max96724 *priv;
	unsigned int id, i;
	int ret;

	priv = devm_kzalloc(dev, sizeof(*priv), GFP_KERNEL);
	if (!priv)
		return -ENOMEM;
	priv->dev = dev;
	priv->regmap = devm_regmap_init_i2c(client, &max96724_regmap);
	if (IS_ERR(priv->regmap))
		return PTR_ERR(priv->regmap);

	ret = regmap_read(priv->regmap, REG_DEV_ID, &id);
	if (ret)
		return dev_err_probe(dev, ret, "no answer from the deserializer\n");
	if (id != DEV_ID_MAX96724)
		return dev_err_probe(dev, -ENODEV, "device id %#x, expected %#x\n", id,
				     DEV_ID_MAX96724);

	/* Optional firmware properties; the defaults suit four 1080p30 RAW10 cameras on the cards
	 * as they are wired. Four such cameras on two lanes need about 1.35 Gbps per lane; one
	 * camera on its own two lanes needs 400 Mbps.
	 */
	priv->links = 0xf;
	priv->merged = 1;
	priv->data_type = DT_RAW10;
	device_property_read_u32(dev, "uno,merged", &priv->merged);
	priv->mbps = priv->merged ? 1500 : 400;
	device_property_read_u32(dev, "uno,links", &priv->links);
	device_property_read_u32(dev, "uno,csi-mbps-per-lane", &priv->mbps);
	device_property_read_u32(dev, "uno,csi-data-type", &priv->data_type);
	/* above 1.5 Gbps per lane D-PHY needs skew calibration, which is not set up here; the DPLL
	 * register takes the rate in units of 100 Mbps, so a rate that is not a multiple of 100
	 * cannot be programmed as asked
	 */
	if (!priv->links || priv->links > 0xf || priv->merged > 1 || priv->mbps < 100 ||
	    priv->mbps > 1500 || priv->mbps % 100 || priv->data_type > 0x3f)
		return dev_err_probe(dev, -EINVAL,
				     "invalid link, rate or data type property (rate must be a multiple of 100 Mbps)\n");

	ret = max96724_setup(priv);
	if (ret)
		return dev_err_probe(dev, ret, "setup failed\n");

	v4l2_i2c_subdev_init(&priv->sd, client, &max96724_ops);
	priv->sd.flags |= V4L2_SUBDEV_FL_HAS_DEVNODE;
	priv->sd.entity.function = MEDIA_ENT_F_VID_IF_BRIDGE;
	for (i = 0; i < ARRAY_SIZE(priv->pads); i++)
		priv->pads[i].flags = i < MAX96724_LINKS ? MEDIA_PAD_FL_SINK : MEDIA_PAD_FL_SOURCE;
	ret = media_entity_pads_init(&priv->sd.entity, ARRAY_SIZE(priv->pads), priv->pads);
	if (ret)
		return ret;
	ret = v4l2_async_register_subdev(&priv->sd);
	if (ret) {
		media_entity_cleanup(&priv->sd.entity);
		return ret;
	}
	dev_info(dev, "MAX96724: links %#x, %s, %u Mbps per lane, data type %#x\n",
		 priv->links, priv->merged ? "merged on port A" : "four ports", priv->mbps,
		 priv->data_type);
	return 0;
}

static void max96724_unbind(struct i2c_client *client)
{
	struct v4l2_subdev *sd = i2c_get_clientdata(client);
	struct max96724 *priv = container_of(sd, struct max96724, sd);

	regmap_update_bits(priv->regmap, REG_BACKTOP12, CSI_OUT_EN, 0);
	v4l2_async_unregister_subdev(sd);
	media_entity_cleanup(&sd->entity);
}

/*
 * The I2C driver callbacks changed signature in Linux 6.1 (remove) and 6.3 (probe).
 * The module is built out of tree for both the 5.15 vendor kernel and current kernels,
 * so it carries both forms.
 */
#if LINUX_VERSION_CODE < KERNEL_VERSION(6, 3, 0)
static int max96724_probe_old(struct i2c_client *client, const struct i2c_device_id *id)
{
	return max96724_probe(client);
}

#define max96724_probe max96724_probe_old
#endif
#if LINUX_VERSION_CODE < KERNEL_VERSION(6, 1, 0)
static int max96724_remove(struct i2c_client *client)
{
	max96724_unbind(client);
	return 0;
}
#else
#define max96724_remove max96724_unbind
#endif

static const struct i2c_device_id max96724_id[] = {
	{ "uno_max96724" },
	{ }
};
MODULE_DEVICE_TABLE(i2c, max96724_id);

static struct i2c_driver max96724_driver = {
	.driver = {
		.name = "uno_max96724",
		.dev_groups = max96724_groups,
	},
	.probe = max96724_probe,
	.remove = max96724_remove,
	.id_table = max96724_id,
};
module_i2c_driver(max96724_driver);

MODULE_DESCRIPTION("UNO GMSL2 adapter card: MAX96724 deserializer");
MODULE_LICENSE("GPL");
