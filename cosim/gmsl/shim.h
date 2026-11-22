/* User-space stand-in for the kernel interfaces uno_max96724.c uses, so its register sequence can
 * be run and checked on any machine: the chip is an array of bytes, the firmware properties a
 * table the test fills in. Built by cosim/gmsl/run.sh. */
#ifndef UNO_GMSL_SHIM_H
#define UNO_GMSL_SHIM_H
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
#include <sys/types.h>
#define BIT(n)			(1u << (n))
#define ARRAY_SIZE(a)		(sizeof(a) / sizeof((a)[0]))
#define container_of(p, t, m)	((t *)((char *)(p) - offsetof(t, m)))
#define GFP_KERNEL		0
#define KERNEL_VERSION(a, b, c)	(((a) << 16) + ((b) << 8) + (c))
#define LINUX_VERSION_CODE	KERNEL_VERSION(6, 8, 0)
#define IS_ERR(p)		((p) == NULL)
#define PTR_ERR(p)		(-ENOMEM)

struct device { void *drvdata; };
struct device_attribute { int unused; };
struct attribute { int unused; };
struct attribute_group;
#define DEVICE_ATTR_RO(name) \
	struct { struct attribute attr; \
		 ssize_t (*show)(struct device *, struct device_attribute *, char *); } \
	dev_attr_##name = { .show = name##_show }
#define ATTRIBUTE_GROUPS(name) \
	static const struct attribute_group *name##_groups[] = { NULL }
#define sysfs_emit(buf, ...)	sprintf(buf, __VA_ARGS__)
#define dev_info(dev, ...)	((void)(dev), printf(__VA_ARGS__))
#define dev_warn(dev, ...)	((void)(dev), printf(__VA_ARGS__))
#define dev_err_probe(dev, err, ...)	((void)(dev), printf(__VA_ARGS__), (err))
#define devm_kzalloc(dev, size, gfp)	calloc(1, size)
#define msleep(ms)		((void)(ms))
#define usleep_range(a, b)	((void)(a), (void)(b))
#define dev_get_drvdata(d)	((d)->drvdata)
#define sysfs_emit_at(buf, at, ...)	sprintf((buf) + (at), __VA_ARGS__)
struct mutex { int held; };
#define mutex_init(m)		((m)->held = 0)
extern int shim_lock_errors;		/* a lock taken twice, or released when not held */
#define mutex_lock(m)		((m)->held++ ? shim_lock_errors++ : 0)
#define mutex_unlock(m)		(--(m)->held ? shim_lock_errors++ : 0)
typedef unsigned short umode_t;

/* firmware properties: the test sets shim_prop[] before probe */
struct shim_prop { const char *name; u32 value; };
extern struct shim_prop shim_prop[8];
static inline int device_property_read_u32(struct device *dev, const char *name, u32 *val)
{
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(shim_prop); i++)
		if (shim_prop[i].name && !strcmp(shim_prop[i].name, name)) {
			*val = shim_prop[i].value;
			return 0;
		}
	return -EINVAL;
}

/* the chip: register addresses up to 16 bits, 8-bit values; every write is logged in order. A test
 * that needs the chip to react (a read that clears a flag, a conversion) sets the two hooks. */
struct regmap {
	u8 reg[0x2000];
	u16 log[512];
	unsigned int writes;
	void (*on_read)(struct regmap *map, unsigned int reg);		/* after the value is taken */
	void (*on_write)(struct regmap *map, unsigned int reg, unsigned int val);
};
struct regmap_config { int reg_bits, val_bits; unsigned int max_register; };
extern struct regmap shim_chip;
struct i2c_client { struct device dev; unsigned short addr; };
#define devm_regmap_init_i2c(client, config)	((void)(config), &shim_chip)
static inline int regmap_read(struct regmap *map, unsigned int reg, unsigned int *val)
{
	*val = map->reg[reg];
	if (map->on_read)
		map->on_read(map, reg);		/* the side effect follows the read */
	return 0;
}

static inline int regmap_bulk_read(struct regmap *map, unsigned int reg, void *val, size_t count)
{
	unsigned int one;
	size_t i;

	for (i = 0; i < count; i++) {
		regmap_read(map, reg + i, &one);
		((u8 *)val)[i] = one;
	}
	return 0;
}

static inline int regmap_write(struct regmap *map, unsigned int reg, unsigned int val)
{
	map->reg[reg] = val;
	if (map->writes < ARRAY_SIZE(map->log))
		map->log[map->writes++] = reg;
	if (map->on_write)
		map->on_write(map, reg, val);
	return 0;
}

static inline int regmap_update_bits(struct regmap *map, unsigned int reg, unsigned int mask,
				     unsigned int val)
{
	return regmap_write(map, reg, (map->reg[reg] & ~mask) | (val & mask));
}

/* V4L2: only what the driver touches */
#define V4L2_SUBDEV_FL_HAS_DEVNODE	1
#define MEDIA_ENT_F_VID_IF_BRIDGE	1
#define MEDIA_PAD_FL_SINK		1
#define MEDIA_PAD_FL_SOURCE		2
#define V4L2_MBUS_FRAME_DESC_TYPE_CSI2	2
struct media_pad { unsigned long flags; };
struct media_entity { u32 function; };
struct v4l2_mbus_frame_desc_entry { struct { struct { u8 vc, dt; } csi2; } bus; };
struct v4l2_mbus_frame_desc {
	int type;
	struct v4l2_mbus_frame_desc_entry entry[8];
	unsigned short num_entries;
};
struct v4l2_subdev;
struct v4l2_subdev_video_ops { int (*s_stream)(struct v4l2_subdev *sd, int enable); };
struct v4l2_subdev_pad_ops {
	int (*get_frame_desc)(struct v4l2_subdev *sd, unsigned int pad,
			      struct v4l2_mbus_frame_desc *fd);
};
struct v4l2_subdev_ops {
	const struct v4l2_subdev_video_ops *video;
	const struct v4l2_subdev_pad_ops *pad;
};
struct v4l2_subdev {
	u32 flags;
	struct media_entity entity;
	const struct v4l2_subdev_ops *ops;
};
extern struct v4l2_subdev *shim_sd;
static inline void v4l2_i2c_subdev_init(struct v4l2_subdev *sd, struct i2c_client *client,
					const struct v4l2_subdev_ops *ops)
{
	sd->ops = ops;
	client->dev.drvdata = sd;
	shim_sd = sd;
}

#define i2c_get_clientdata(client)	((client)->dev.drvdata)
#define to_i2c_client(d)		container_of(d, struct i2c_client, dev)
#define media_entity_pads_init(e, n, p)	((void)(e), (void)(p), 0)
#define media_entity_cleanup(e)		((void)(e))
#define v4l2_async_register_subdev(sd)	((void)(sd), 0)
#define v4l2_async_unregister_subdev(sd) ((void)(sd))

/* hwmon: the attribute numbers and masks the drivers use, and the registration call, which hands the
 * test the driver's callbacks instead of creating files */
enum hwmon_sensor_types { hwmon_chip, hwmon_in, hwmon_curr };
enum { hwmon_in_enable, hwmon_in_input, hwmon_in_min_alarm, hwmon_in_max_alarm, hwmon_in_label };
enum { hwmon_curr_input, hwmon_curr_crit_alarm, hwmon_curr_label };
#define HWMON_I_ENABLE		BIT(hwmon_in_enable)
#define HWMON_I_INPUT		BIT(hwmon_in_input)
#define HWMON_I_MIN_ALARM	BIT(hwmon_in_min_alarm)
#define HWMON_I_MAX_ALARM	BIT(hwmon_in_max_alarm)
#define HWMON_I_LABEL		BIT(hwmon_in_label)
#define HWMON_C_INPUT		BIT(hwmon_curr_input)
#define HWMON_C_CRIT_ALARM	BIT(hwmon_curr_crit_alarm)
#define HWMON_C_LABEL		BIT(hwmon_curr_label)
struct hwmon_channel_info { enum hwmon_sensor_types type; const u32 *config; };
#define HWMON_CHANNEL_INFO(stype, ...) \
	(&(struct hwmon_channel_info) { .type = hwmon_##stype, .config = (u32 []) { __VA_ARGS__, 0 } })
struct hwmon_ops {
	umode_t (*is_visible)(const void *data, enum hwmon_sensor_types type, u32 attr, int channel);
	int (*read)(struct device *dev, enum hwmon_sensor_types type, u32 attr, int channel, long *val);
	int (*read_string)(struct device *dev, enum hwmon_sensor_types type, u32 attr, int channel,
			   const char **str);
	int (*write)(struct device *dev, enum hwmon_sensor_types type, u32 attr, int channel, long val);
};
struct hwmon_chip_info { const struct hwmon_ops *ops; const struct hwmon_channel_info **info; };
extern struct device shim_hwmon;
extern const struct hwmon_chip_info *shim_hwmon_info;
static inline struct device *devm_hwmon_device_register_with_info(struct device *dev, const char *name,
		void *data, const struct hwmon_chip_info *info, const struct attribute_group **groups)
{
	shim_hwmon.drvdata = data;
	shim_hwmon_info = info;
	return &shim_hwmon;
}

struct i2c_device_id { char name[20]; };
struct i2c_driver {
	struct { const char *name; const struct attribute_group **dev_groups; } driver;
	int (*probe)(struct i2c_client *client);
	void (*remove)(struct i2c_client *client);
	const struct i2c_device_id *id_table;
};
#define MODULE_DEVICE_TABLE(bus, table)
#define MODULE_DESCRIPTION(text)
#define MODULE_LICENSE(text)
#define module_i2c_driver(drv)	struct i2c_driver *shim_driver = &drv
#endif
