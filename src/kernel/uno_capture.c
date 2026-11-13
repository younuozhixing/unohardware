// SPDX-License-Identifier: GPL-2.0
/*
 * UNO capture board: SPI driver for the FPGA.
 *
 * Provides
 *   /dev/uno_captureN   timestamped event records (UART, CAN, ultrasonic, IMU,
 *                       GPIO edges, frame sync); read() receives, write() sends
 *   a GPIO chip         GPIO0-7 on connector J4
 *   two I2C adapters    camera I2C bus 0 and 1 on the adapter connector J2
 *   sysfs attributes    sensor power, fault and status
 *
 * It also creates the I2C devices of whichever camera adapter card is fitted.
 * Video does not pass through the FPGA: the cameras feed the processor's own
 * camera inputs, and the frame-sync records here give each frame its time.
 *
 * The register map and the SPI protocol are in include/uno_capture.h.
 */
#include <linux/delay.h>
#include <linux/gpio/driver.h>
#include <linux/i2c.h>
#include <linux/i2c-algo-bit.h>
#include <linux/interrupt.h>
#include <linux/kfifo.h>
#include <linux/miscdevice.h>
#include <linux/mod_devicetable.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/poll.h>
#include <linux/slab.h>
#include <linux/spi/spi.h>
#include <linux/uaccess.h>
#include <linux/version.h>
#include <linux/wait.h>

#include "uno_capture.h"

#define UNO_QUEUE_RECORDS	4096		/* 320 KiB waiting for user space */
#define UNO_BURST_RECORDS	32		/* records fetched per SPI transfer */
#define UNO_ADDR_EEPROM		0x57		/* adapter identity, both cards */
#define UNO_ADDR_DESER		0x27		/* MAX96724 on the GMSL2 cards */
#define UNO_ADDR_DESER_B	0x2e		/* second and third MAX96724 on the 12-camera card */
#define UNO_ADDR_DESER_C	0x4e
#define UNO_ADDR_MUX		0x70		/* TCA9546A on the HDMI card */

struct uno_capture;

struct uno_i2c {
	struct uno_capture *uno;
	struct i2c_adapter adap;
	struct i2c_algo_bit_data bit;
	u32 reg;		/* register offset */
	u32 out;		/* last value written */
};

struct uno_capture {
	struct spi_device *spi;
	struct mutex lock;		/* register read-modify-write, and the two-word time read */
	struct mutex tx_lock;
	struct miscdevice misc;
	unsigned long opened;
	wait_queue_head_t wq;
	DECLARE_KFIFO_PTR(queue, struct uno_event);
	struct mutex queue_lock;	/* one reader of the queue at a time */
	struct uno_event *burst;	/* UNO_BURST_RECORDS records, straight off the wire */
	u32 overflow;			/* records lost because user space was too slow */
	u32 bad;			/* records or queue levels that made no sense */
	struct gpio_chip gpio;
	struct uno_i2c i2c[UNO_NUM_I2C];
	struct i2c_client *clients[5];		/* EEPROM plus up to three deserializers, or the mux */
};

static atomic_t uno_instances;

/* ---- register access over SPI ------------------------------------------- */

static u32 uno_rd(struct uno_capture *uno, u32 reg)
{
	u8 cmd[3] = { reg >> 8 & 0xf, reg & 0xff, 0 };
	__be32 val = 0;
	int ret = spi_write_then_read(uno->spi, cmd, sizeof(cmd), &val, sizeof(val));

	if (ret)
		dev_err_ratelimited(&uno->spi->dev, "read of register %#x failed: %d\n",
				    reg, ret);
	return be32_to_cpu(val);
}

static void uno_wr(struct uno_capture *uno, u32 reg, u32 val)
{
	u8 cmd[6] = { UNO_SPI_WRITE | (reg >> 8 & 0xf), reg & 0xff,
		      val >> 24, val >> 16, val >> 8, val };
	int ret = spi_write_then_read(uno->spi, cmd, sizeof(cmd), NULL, 0);

	if (ret)
		dev_err_ratelimited(&uno->spi->dev, "write of register %#x failed: %d\n",
				    reg, ret);
}

static u32 uno_rmw(struct uno_capture *uno, u32 reg, u32 mask, u32 val)
{
	u32 v;

	mutex_lock(&uno->lock);
	v = (uno_rd(uno, reg) & ~mask) | (val & mask);
	uno_wr(uno, reg, v);
	mutex_unlock(&uno->lock);
	return v;
}

/* ---- event stream ------------------------------------------------------ */

/* Move every record the FPGA holds into the queue for user space. */
static void uno_fetch(struct uno_capture *uno)
{
	static const u8 cmd[2] = { UNO_SPI_EVENTS, 0 };
	u32 level;

	int bursts = 2 * UNO_EVT_QUEUE / UNO_BURST_RECORDS;	/* never loop for ever on a stuck line */

	while ((level = uno_rd(uno, UNO_REG_EVT_LEVEL)) != 0 && bursts--) {
		u32 i, n = min_t(u32, level, UNO_BURST_RECORDS);

		if (level > UNO_EVT_QUEUE) {	/* MISO stuck high, or not our FPGA */
			uno->bad++;
			dev_err_ratelimited(&uno->spi->dev, "impossible queue level %u\n", level);
			return;
		}

		if (spi_write_then_read(uno->spi, cmd, sizeof(cmd), uno->burst,
					n * sizeof(*uno->burst)))
			return;
		for (i = 0; i < n; i++) {
			struct uno_event *ev = &uno->burst[i];

			/* an empty or damaged record: drop it, never hand it to user space */
			if (!ev->source || ev->source > UNO_SRC_FRAME || ev->len > UNO_DATA_MAX) {
				uno->bad++;
				continue;
			}
			/* the wire is little endian, like the structure */
			ev->timestamp_ns = le64_to_cpu((__force __le64)ev->timestamp_ns);
			ev->id = le32_to_cpu((__force __le32)ev->id);
			if (!kfifo_put(&uno->queue, *ev))
				uno->overflow++;
		}
	}
}

static irqreturn_t uno_irq(int irq, void *data)
{
	struct uno_capture *uno = data;
	u32 status = uno_rd(uno, UNO_REG_IRQ_STATUS);

	if (!status)
		return IRQ_NONE;
	uno_wr(uno, UNO_REG_IRQ_STATUS, status);
	if (status & UNO_IRQ_FAULT)
		dev_warn_ratelimited(&uno->spi->dev, "status changed: %#x\n",
				     uno_rd(uno, UNO_REG_STATUS));
	uno_fetch(uno);
	wake_up_interruptible(&uno->wq);
	return IRQ_HANDLED;
}

static struct uno_capture *to_uno(struct file *file)
{
	return container_of(file->private_data, struct uno_capture, misc);
}

static int uno_open(struct inode *inode, struct file *file)
{
	struct uno_capture *uno = to_uno(file);

	if (test_and_set_bit(0, &uno->opened))
		return -EBUSY;		/* one reader: records are handed out once */
	return stream_open(inode, file);
}

static int uno_release(struct inode *inode, struct file *file)
{
	clear_bit(0, &to_uno(file)->opened);
	return 0;
}

static ssize_t uno_read(struct file *file, char __user *buf, size_t count, loff_t *pos)
{
	struct uno_capture *uno = to_uno(file);
	unsigned int copied;
	int ret;

	count -= count % sizeof(struct uno_event);
	if (!count)
		return -EINVAL;
	if (kfifo_is_empty(&uno->queue)) {
		if (file->f_flags & O_NONBLOCK)
			return -EAGAIN;
		if (wait_event_interruptible(uno->wq, !kfifo_is_empty(&uno->queue)))
			return -ERESTARTSYS;
	}
	ret = mutex_lock_interruptible(&uno->queue_lock);
	if (ret)
		return ret;
	ret = kfifo_to_user(&uno->queue, buf, count, &copied);
	mutex_unlock(&uno->queue_lock);
	return ret ? ret : copied;
}

static ssize_t uno_write(struct file *file, const char __user *buf, size_t count, loff_t *pos)
{
	struct uno_capture *uno = to_uno(file);
	struct uno_event ev;
	u32 word;
	int i, ret, tries = 2000;

	if (count != sizeof(ev))
		return -EINVAL;
	if (copy_from_user(&ev, buf, sizeof(ev)))
		return -EFAULT;
	if (ev.len > UNO_DATA_MAX || (ev.source != UNO_SRC_UART && ev.source != UNO_SRC_CAN))
		return -EINVAL;

	ret = mutex_lock_interruptible(&uno->tx_lock);
	if (ret)
		return ret;
	while (uno_rd(uno, UNO_REG_TX_GO) && --tries)
		usleep_range(50, 100);
	if (tries) {
		for (i = 0; i < DIV_ROUND_UP(ev.len, 4); i++) {
			memcpy(&word, &ev.data[4 * i], 4);
			uno_wr(uno, UNO_REG_TX_DATA + 4 * i,
			       le32_to_cpu((__force __le32)word));
		}
		uno_wr(uno, UNO_REG_TX_ID, ev.id);
		uno_wr(uno, UNO_REG_TX_HDR,
		       ev.source | ev.channel << 8 | ev.len << 16 | ev.flags << 24);
		uno_wr(uno, UNO_REG_TX_GO, 1);
	}
	mutex_unlock(&uno->tx_lock);
	return tries ? count : -ETIMEDOUT;
}

static __poll_t uno_poll(struct file *file, poll_table *wait)
{
	struct uno_capture *uno = to_uno(file);

	poll_wait(file, &uno->wq, wait);
	return (kfifo_is_empty(&uno->queue) ? 0 : EPOLLIN | EPOLLRDNORM) | EPOLLOUT | EPOLLWRNORM;
}

static const struct file_operations uno_fops = {
	.owner = THIS_MODULE,
	.open = uno_open,
	.release = uno_release,
	.read = uno_read,
	.write = uno_write,
	.poll = uno_poll,
};

/* ---- GPIO --------------------------------------------------------------- */

static int uno_gpio_get(struct gpio_chip *gc, unsigned int offset)
{
	struct uno_capture *uno = gpiochip_get_data(gc);

	return !!(uno_rd(uno, UNO_REG_GPIO_IN) & BIT(offset));
}

static void uno_gpio_set(struct gpio_chip *gc, unsigned int offset, int value)
{
	uno_rmw(gpiochip_get_data(gc), UNO_REG_GPIO_OUT, BIT(offset), value ? BIT(offset) : 0);
}

static int uno_gpio_get_direction(struct gpio_chip *gc, unsigned int offset)
{
	struct uno_capture *uno = gpiochip_get_data(gc);

	return uno_rd(uno, UNO_REG_GPIO_OE) & BIT(offset) ?
		GPIO_LINE_DIRECTION_OUT : GPIO_LINE_DIRECTION_IN;
}

static int uno_gpio_input(struct gpio_chip *gc, unsigned int offset)
{
	uno_rmw(gpiochip_get_data(gc), UNO_REG_GPIO_OE, BIT(offset), 0);
	return 0;
}

static int uno_gpio_output(struct gpio_chip *gc, unsigned int offset, int value)
{
	uno_gpio_set(gc, offset, value);
	uno_rmw(gpiochip_get_data(gc), UNO_REG_GPIO_OE, BIT(offset), BIT(offset));
	return 0;
}

/* ---- camera I2C buses (bit-banged through one register each) ------------ */

static void uno_i2c_out(struct uno_i2c *bus, u32 bit, int state)
{
	bus->out = state ? bus->out | bit : bus->out & ~bit;
	uno_wr(bus->uno, bus->reg, bus->out);
}

static void uno_i2c_setsda(void *data, int state)
{
	uno_i2c_out(data, UNO_I2C_SDA_OUT, state);
}

static void uno_i2c_setscl(void *data, int state)
{
	uno_i2c_out(data, UNO_I2C_SCL_OUT, state);
}

static int uno_i2c_getsda(void *data)
{
	struct uno_i2c *bus = data;

	return !!(uno_rd(bus->uno, bus->reg) & UNO_I2C_SDA_IN);
}

static int uno_i2c_getscl(void *data)
{
	struct uno_i2c *bus = data;

	return !!(uno_rd(bus->uno, bus->reg) & UNO_I2C_SCL_IN);
}

static int uno_i2c_add(struct uno_capture *uno, int n)
{
	struct uno_i2c *bus = &uno->i2c[n];

	bus->uno = uno;
	bus->reg = UNO_REG_I2C(n);
	bus->out = UNO_I2C_SCL_OUT | UNO_I2C_SDA_OUT;
	uno_wr(uno, bus->reg, bus->out);
	bus->bit.data = bus;
	bus->bit.setsda = uno_i2c_setsda;
	bus->bit.setscl = uno_i2c_setscl;
	bus->bit.getsda = uno_i2c_getsda;
	bus->bit.getscl = uno_i2c_getscl;
	bus->bit.udelay = 5;			/* about 100 kHz */
	bus->bit.timeout = msecs_to_jiffies(100);
	bus->adap.owner = THIS_MODULE;
	bus->adap.algo_data = &bus->bit;
	bus->adap.dev.parent = &uno->spi->dev;
	snprintf(bus->adap.name, sizeof(bus->adap.name), "uno-capture %s cam%d",
		 dev_name(&uno->spi->dev), n);
	return i2c_bit_add_bus(&bus->adap);
}

static bool uno_i2c_present(struct i2c_adapter *adap, u16 addr)
{
	union i2c_smbus_data data;

	return i2c_smbus_xfer(adap, addr, 0, I2C_SMBUS_READ, 0, I2C_SMBUS_BYTE, &data) >= 0;
}

/* Create the I2C devices of the adapter card that is plugged in. */
static void uno_adapter_card(struct uno_capture *uno)
{
	struct i2c_adapter *adap = &uno->i2c[0].adap;
	struct i2c_board_info info[] = {
		{ I2C_BOARD_INFO("24c02", UNO_ADDR_EEPROM) },
		{ I2C_BOARD_INFO("uno_max96724", UNO_ADDR_DESER) },
		{ I2C_BOARD_INFO("uno_max96724", UNO_ADDR_DESER_B) },
		{ I2C_BOARD_INFO("uno_max96724", UNO_ADDR_DESER_C) },
		{ I2C_BOARD_INFO("pca9546", UNO_ADDR_MUX) },
	};
	int i, n = 0;

	if (!(uno_rd(uno, UNO_REG_STATUS) & UNO_STATUS_ADAPTER)) {
		dev_info(&uno->spi->dev, "no camera adapter card\n");
		return;
	}
	for (i = 0; i < ARRAY_SIZE(info); i++) {
		struct i2c_client *client;

		if (!uno_i2c_present(adap, info[i].addr))
			continue;
		client = i2c_new_client_device(adap, &info[i]);
		if (!IS_ERR(client))
			uno->clients[n++] = client;
	}
	dev_info(&uno->spi->dev, "camera adapter card: %d I2C devices\n", n);
}

/* ---- sysfs -------------------------------------------------------------- */

static ssize_t sensor_power_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct uno_capture *uno = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%d\n", !!(uno_rd(uno, UNO_REG_CTRL) & UNO_CTRL_SENS_EN));
}

static ssize_t sensor_power_store(struct device *dev, struct device_attribute *attr,
				  const char *buf, size_t count)
{
	bool on;
	int ret = kstrtobool(buf, &on);

	if (ret)
		return ret;
	uno_rmw(dev_get_drvdata(dev), UNO_REG_CTRL, UNO_CTRL_SENS_EN, on ? UNO_CTRL_SENS_EN : 0);
	return count;
}
static DEVICE_ATTR_RW(sensor_power);

static ssize_t status_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct uno_capture *uno = dev_get_drvdata(dev);
	u32 s = uno_rd(uno, UNO_REG_STATUS);

	return sysfs_emit(buf, "sensor_fault %d\nadapter_present %d\npps_locked %d\ndropped %u\n"
			  "queue_overflow %u\nbad_records %u\n",
			  !!(s & UNO_STATUS_SENS_FAULT), !!(s & UNO_STATUS_ADAPTER),
			  !!(s & UNO_STATUS_PPS_LOCK), uno_rd(uno, UNO_REG_EVT_DROPPED),
			  uno->overflow, uno->bad);
}
static DEVICE_ATTR_RO(status);

static ssize_t time_ns_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct uno_capture *uno = dev_get_drvdata(dev);
	u32 lo, hi;

	mutex_lock(&uno->lock);
	lo = uno_rd(uno, UNO_REG_TIME_LO);	/* latches HI */
	hi = uno_rd(uno, UNO_REG_TIME_HI);
	mutex_unlock(&uno->lock);
	return sysfs_emit(buf, "%llu\n", (u64)hi << 32 | lo);
}
static DEVICE_ATTR_RO(time_ns);

static struct attribute *uno_attrs[] = {
	&dev_attr_sensor_power.attr,
	&dev_attr_status.attr,
	&dev_attr_time_ns.attr,
	NULL
};
ATTRIBUTE_GROUPS(uno);

/* ---- probe / remove ----------------------------------------------------- */

static void uno_stop(struct uno_capture *uno)
{
	uno_wr(uno, UNO_REG_IRQ_ENABLE, 0);
	uno_wr(uno, UNO_REG_EVT_CTRL, 0);
	/* sensors off, CAN transceivers in standby, cameras in reset */
	uno_wr(uno, UNO_REG_CTRL, UNO_CTRL_CAN_STB_A | UNO_CTRL_CAN_STB_B);
}

static int uno_probe(struct spi_device *spi)
{
	struct device *dev = &spi->dev;
	struct uno_capture *uno;
	u32 id, version;
	int i, ret;

	uno = devm_kzalloc(dev, sizeof(*uno), GFP_KERNEL);
	if (!uno)
		return -ENOMEM;
	uno->spi = spi;
	mutex_init(&uno->lock);
	mutex_init(&uno->tx_lock);
	mutex_init(&uno->queue_lock);
	init_waitqueue_head(&uno->wq);
	spi_set_drvdata(spi, uno);

	spi->mode = SPI_MODE_0;
	spi->bits_per_word = 8;
	if (!spi->max_speed_hz || spi->max_speed_hz > UNO_SPI_MAX_HZ)
		spi->max_speed_hz = UNO_SPI_MAX_HZ;
	ret = spi_setup(spi);
	if (ret)
		return ret;
	if (!spi->irq)
		return dev_err_probe(dev, -EINVAL,
				     "no interrupt: HOST_IRQ_N must be described\n");

	id = uno_rd(uno, UNO_REG_ID);
	if (id != UNO_ID_MAGIC)
		return dev_err_probe(dev, -ENODEV, "not a UNO capture FPGA (id %#x)\n", id);
	version = uno_rd(uno, UNO_REG_VERSION);
	if (version >> 16 != UNO_VERSION_MAJOR)
		return dev_err_probe(dev, -ENODEV, "FPGA register map %u.%u, driver needs %u.x\n",
				     version >> 16, version & 0xffff, UNO_VERSION_MAJOR);

	uno->burst = devm_kcalloc(dev, UNO_BURST_RECORDS, sizeof(*uno->burst), GFP_KERNEL);
	if (!uno->burst)
		return -ENOMEM;
	ret = kfifo_alloc(&uno->queue, UNO_QUEUE_RECORDS, GFP_KERNEL);
	if (ret)
		return ret;

	uno_stop(uno);
	ret = devm_request_threaded_irq(dev, spi->irq, NULL, uno_irq, IRQF_ONESHOT,
					KBUILD_MODNAME, uno);
	if (ret)
		goto err_queue;

	uno->gpio.label = KBUILD_MODNAME;
	uno->gpio.parent = dev;
	uno->gpio.owner = THIS_MODULE;
	uno->gpio.base = -1;
	uno->gpio.ngpio = UNO_NUM_GPIO;
	uno->gpio.can_sleep = true;		/* every access is an SPI transfer */
	uno->gpio.get = uno_gpio_get;
	uno->gpio.set = uno_gpio_set;
	uno->gpio.get_direction = uno_gpio_get_direction;
	uno->gpio.direction_input = uno_gpio_input;
	uno->gpio.direction_output = uno_gpio_output;
	ret = devm_gpiochip_add_data(dev, &uno->gpio, uno);
	if (ret)
		goto err_queue;

	/* cameras out of reset, CAN transceivers active, sensor power still off */
	uno_wr(uno, UNO_REG_CTRL, UNO_CTRL_CAM_RUN);
	msleep(20);
	for (i = 0; i < UNO_NUM_I2C; i++) {
		ret = uno_i2c_add(uno, i);
		if (ret)
			goto err_i2c;
	}
	uno_adapter_card(uno);

	uno->misc.minor = MISC_DYNAMIC_MINOR;
	uno->misc.name = devm_kasprintf(dev, GFP_KERNEL, "uno_capture%d",
					atomic_inc_return(&uno_instances) - 1);
	uno->misc.fops = &uno_fops;
	uno->misc.parent = dev;
	ret = misc_register(&uno->misc);
	if (ret)
		goto err_clients;

	uno_wr(uno, UNO_REG_EVT_CTRL, 1);
	uno_wr(uno, UNO_REG_IRQ_ENABLE, UNO_IRQ_EVENT | UNO_IRQ_FAULT);
	dev_info(dev, "UNO capture FPGA %u.%u, /dev/%s\n", version >> 16, version & 0xffff,
		 uno->misc.name);
	return 0;

err_clients:
	for (i = 0; i < ARRAY_SIZE(uno->clients); i++)
		i2c_unregister_device(uno->clients[i]);
	i = UNO_NUM_I2C;
err_i2c:
	while (i--)
		i2c_del_adapter(&uno->i2c[i].adap);
	uno_stop(uno);
err_queue:
	kfifo_free(&uno->queue);
	return ret;
}

static void uno_teardown(struct spi_device *spi)
{
	struct uno_capture *uno = spi_get_drvdata(spi);
	int i;

	misc_deregister(&uno->misc);
	for (i = 0; i < ARRAY_SIZE(uno->clients); i++)
		i2c_unregister_device(uno->clients[i]);
	for (i = 0; i < UNO_NUM_I2C; i++)
		i2c_del_adapter(&uno->i2c[i].adap);
	uno_stop(uno);
	disable_irq(spi->irq);
	kfifo_free(&uno->queue);
}

#if LINUX_VERSION_CODE < KERNEL_VERSION(5, 18, 0)
static int uno_remove(struct spi_device *spi)
{
	uno_teardown(spi);
	return 0;
}
#else
static void uno_remove(struct spi_device *spi)
{
	uno_teardown(spi);
}
#endif

/* Power-off or reboot: only make the field outputs safe, do not tear the devices down. */
static void uno_shutdown(struct spi_device *spi)
{
	uno_stop(spi_get_drvdata(spi));
}

static const struct of_device_id uno_of_ids[] = {
	{ .compatible = "uno,capture-fpga" },
	{ }
};
MODULE_DEVICE_TABLE(of, uno_of_ids);

static const struct spi_device_id uno_spi_ids[] = {
	{ "capture-fpga" },
	{ }
};
MODULE_DEVICE_TABLE(spi, uno_spi_ids);

static struct spi_driver uno_driver = {
	.driver = {
		.name = KBUILD_MODNAME,
		.of_match_table = uno_of_ids,
		.dev_groups = uno_groups,
	},
	.id_table = uno_spi_ids,
	.probe = uno_probe,
	.remove = uno_remove,
	.shutdown = uno_shutdown,
};
module_spi_driver(uno_driver);

MODULE_DESCRIPTION("UNO capture board FPGA (SPI)");
MODULE_LICENSE("GPL");
