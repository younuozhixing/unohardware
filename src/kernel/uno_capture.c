// SPDX-License-Identifier: GPL-2.0
/*
 * UNO capture board: PCIe driver for the FPGA.
 *
 * Provides
 *   /dev/uno_captureN   timestamped event records (UART, CAN, ultrasonic, IMU,
 *                       GPIO edges, frame starts); read() receives, write() sends
 *   a GPIO chip         GPIO0-7 on connector J4
 *   two I2C adapters    camera I2C bus 0 and 1 on the adapter connector J2
 *   sysfs attributes    sensor power, fault and status
 *
 * It also creates the I2C devices of whichever camera adapter card is fitted.
 * Video capture (V4L2) is not implemented.
 *
 * The register map is in include/uno_capture.h.
 */
#include <linux/delay.h>
#include <linux/dma-mapping.h>
#include <linux/gpio/driver.h>
#include <linux/i2c.h>
#include <linux/i2c-algo-bit.h>
#include <linux/interrupt.h>
#include <linux/io.h>
#include <linux/iopoll.h>
#include <linux/miscdevice.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/pci.h>
#include <linux/poll.h>
#include <linux/uaccess.h>
#include <linux/wait.h>

#include "uno_capture.h"

#define UNO_RING_RECORDS	8192		/* 640 KiB */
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
	struct pci_dev *pdev;
	void __iomem *regs;
	spinlock_t lock;		/* CTRL and GPIO read-modify-write */
	struct mutex tx_lock;
	struct miscdevice misc;
	unsigned long opened;
	wait_queue_head_t wq;
	struct uno_event *ring;
	dma_addr_t ring_dma;
	u32 rd;				/* next record to hand to user space */
	struct gpio_chip gpio;
	struct uno_i2c i2c[UNO_NUM_I2C];
	struct i2c_client *clients[5];		/* EEPROM plus up to three deserializers, or the mux */
};

static atomic_t uno_instances;

static u32 uno_rmw(struct uno_capture *uno, u32 reg, u32 mask, u32 val)
{
	unsigned long flags;
	u32 v;

	spin_lock_irqsave(&uno->lock, flags);
	v = (readl(uno->regs + reg) & ~mask) | (val & mask);
	writel(v, uno->regs + reg);
	spin_unlock_irqrestore(&uno->lock, flags);
	return v;
}

/* ---- event stream ------------------------------------------------------ */

static u32 uno_wr(struct uno_capture *uno)
{
	return readl(uno->regs + UNO_REG_EVT_WR) & (UNO_RING_RECORDS - 1);
}

static irqreturn_t uno_irq(int irq, void *data)
{
	struct uno_capture *uno = data;
	u32 status = readl(uno->regs + UNO_REG_IRQ_STATUS);

	if (!status)
		return IRQ_NONE;
	writel(status, uno->regs + UNO_REG_IRQ_STATUS);
	if (status & UNO_IRQ_FAULT)
		dev_warn_ratelimited(&uno->pdev->dev, "status changed: %#x\n",
				     readl(uno->regs + UNO_REG_STATUS));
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
		return -EBUSY;		/* one reader: the ring has one read pointer */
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
	size_t want = count / sizeof(struct uno_event), done = 0;
	u32 wr;

	if (!want)
		return -EINVAL;
	if (uno_wr(uno) == uno->rd) {
		if (file->f_flags & O_NONBLOCK)
			return -EAGAIN;
		if (wait_event_interruptible(uno->wq, uno_wr(uno) != uno->rd))
			return -ERESTARTSYS;
	}
	wr = uno_wr(uno);
	while (done < want && uno->rd != wr) {
		u32 end = wr > uno->rd ? wr : UNO_RING_RECORDS;
		size_t n = min_t(size_t, want - done, end - uno->rd);

		if (copy_to_user(buf + done * sizeof(struct uno_event), &uno->ring[uno->rd],
				 n * sizeof(struct uno_event)))
			return -EFAULT;
		done += n;
		uno->rd = (uno->rd + n) & (UNO_RING_RECORDS - 1);
	}
	writel(uno->rd, uno->regs + UNO_REG_EVT_RD);
	return done * sizeof(struct uno_event);
}

static ssize_t uno_write(struct file *file, const char __user *buf, size_t count, loff_t *pos)
{
	struct uno_capture *uno = to_uno(file);
	struct uno_event ev;
	u32 busy, word;
	int i, ret;

	if (count != sizeof(ev))
		return -EINVAL;
	if (copy_from_user(&ev, buf, sizeof(ev)))
		return -EFAULT;
	if (ev.len > UNO_DATA_MAX || (ev.source != UNO_SRC_UART && ev.source != UNO_SRC_CAN))
		return -EINVAL;

	ret = mutex_lock_interruptible(&uno->tx_lock);
	if (ret)
		return ret;
	ret = readl_poll_timeout(uno->regs + UNO_REG_TX_GO, busy, !busy, 50, 100000);
	if (!ret) {
		for (i = 0; i < DIV_ROUND_UP(ev.len, 4); i++) {
			memcpy(&word, &ev.data[4 * i], 4);
			writel(le32_to_cpu((__force __le32)word),
			       uno->regs + UNO_REG_TX_DATA + 4 * i);
		}
		writel(ev.id, uno->regs + UNO_REG_TX_ID);
		writel(ev.source | ev.channel << 8 | ev.len << 16 | ev.flags << 24,
		       uno->regs + UNO_REG_TX_HDR);
		writel(1, uno->regs + UNO_REG_TX_GO);
	}
	mutex_unlock(&uno->tx_lock);
	return ret ? ret : count;
}

static __poll_t uno_poll(struct file *file, poll_table *wait)
{
	struct uno_capture *uno = to_uno(file);

	poll_wait(file, &uno->wq, wait);
	return (uno_wr(uno) != uno->rd ? EPOLLIN | EPOLLRDNORM : 0) | EPOLLOUT | EPOLLWRNORM;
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

	return !!(readl(uno->regs + UNO_REG_GPIO_IN) & BIT(offset));
}

static void uno_gpio_set(struct gpio_chip *gc, unsigned int offset, int value)
{
	uno_rmw(gpiochip_get_data(gc), UNO_REG_GPIO_OUT, BIT(offset), value ? BIT(offset) : 0);
}

static int uno_gpio_get_direction(struct gpio_chip *gc, unsigned int offset)
{
	struct uno_capture *uno = gpiochip_get_data(gc);

	return readl(uno->regs + UNO_REG_GPIO_OE) & BIT(offset) ?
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
	writel(bus->out, bus->uno->regs + bus->reg);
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

	return !!(readl(bus->uno->regs + bus->reg) & UNO_I2C_SDA_IN);
}

static int uno_i2c_getscl(void *data)
{
	struct uno_i2c *bus = data;

	return !!(readl(bus->uno->regs + bus->reg) & UNO_I2C_SCL_IN);
}

static int uno_i2c_add(struct uno_capture *uno, int n)
{
	struct uno_i2c *bus = &uno->i2c[n];

	bus->uno = uno;
	bus->reg = UNO_REG_I2C(n);
	bus->out = UNO_I2C_SCL_OUT | UNO_I2C_SDA_OUT;
	writel(bus->out, uno->regs + bus->reg);
	bus->bit.data = bus;
	bus->bit.setsda = uno_i2c_setsda;
	bus->bit.setscl = uno_i2c_setscl;
	bus->bit.getsda = uno_i2c_getsda;
	bus->bit.getscl = uno_i2c_getscl;
	bus->bit.udelay = 5;			/* about 100 kHz */
	bus->bit.timeout = msecs_to_jiffies(100);
	bus->adap.owner = THIS_MODULE;
	bus->adap.algo_data = &bus->bit;
	bus->adap.dev.parent = &uno->pdev->dev;
	snprintf(bus->adap.name, sizeof(bus->adap.name), "uno-capture %s cam%d",
		 pci_name(uno->pdev), n);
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

	if (!(readl(uno->regs + UNO_REG_STATUS) & UNO_STATUS_ADAPTER)) {
		dev_info(&uno->pdev->dev, "no camera adapter card\n");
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
	dev_info(&uno->pdev->dev, "camera adapter card: %d I2C devices\n", n);
}

/* ---- sysfs -------------------------------------------------------------- */

static ssize_t sensor_power_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct uno_capture *uno = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%d\n", !!(readl(uno->regs + UNO_REG_CTRL) & UNO_CTRL_SENS_EN));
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
	u32 s = readl(uno->regs + UNO_REG_STATUS);

	return sysfs_emit(buf, "sensor_fault %d\nadapter_present %d\npps_locked %d\ndropped %u\n",
			  !!(s & UNO_STATUS_SENS_FAULT), !!(s & UNO_STATUS_ADAPTER),
			  !!(s & UNO_STATUS_PPS_LOCK), readl(uno->regs + UNO_REG_EVT_DROPPED));
}
static DEVICE_ATTR_RO(status);

static ssize_t time_ns_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct uno_capture *uno = dev_get_drvdata(dev);
	u32 lo = readl(uno->regs + UNO_REG_TIME_LO);	/* latches HI */

	return sysfs_emit(buf, "%llu\n", (u64)readl(uno->regs + UNO_REG_TIME_HI) << 32 | lo);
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
	writel(0, uno->regs + UNO_REG_IRQ_ENABLE);
	writel(0, uno->regs + UNO_REG_EVT_CTRL);
	/* sensors off, CAN transceivers in standby, cameras in reset */
	writel(UNO_CTRL_CAN_STB_A | UNO_CTRL_CAN_STB_B, uno->regs + UNO_REG_CTRL);
}

static int uno_probe(struct pci_dev *pdev, const struct pci_device_id *id)
{
	struct device *dev = &pdev->dev;
	struct uno_capture *uno;
	u32 version;
	int i, ret;

	uno = devm_kzalloc(dev, sizeof(*uno), GFP_KERNEL);
	if (!uno)
		return -ENOMEM;
	uno->pdev = pdev;
	spin_lock_init(&uno->lock);
	mutex_init(&uno->tx_lock);
	init_waitqueue_head(&uno->wq);
	pci_set_drvdata(pdev, uno);

	ret = pcim_enable_device(pdev);
	if (ret)
		return ret;
	ret = pcim_iomap_regions(pdev, BIT(0), KBUILD_MODNAME);
	if (ret)
		return ret;
	uno->regs = pcim_iomap_table(pdev)[0];

	if (readl(uno->regs + UNO_REG_ID) != UNO_ID_MAGIC)
		return dev_err_probe(dev, -ENODEV, "not a UNO capture FPGA (id %#x)\n",
				     readl(uno->regs + UNO_REG_ID));
	version = readl(uno->regs + UNO_REG_VERSION);
	if (version >> 16 != UNO_VERSION_MAJOR)
		return dev_err_probe(dev, -ENODEV, "FPGA register map %u.%u, driver needs %u.x\n",
				     version >> 16, version & 0xffff, UNO_VERSION_MAJOR);

	ret = dma_set_mask_and_coherent(dev, DMA_BIT_MASK(64));
	if (ret)
		ret = dma_set_mask_and_coherent(dev, DMA_BIT_MASK(32));
	if (ret)
		return ret;
	uno->ring = dmam_alloc_coherent(dev, UNO_RING_RECORDS * sizeof(struct uno_event),
					&uno->ring_dma, GFP_KERNEL);
	if (!uno->ring)
		return -ENOMEM;
	pci_set_master(pdev);

	uno_stop(uno);
	writel(lower_32_bits(uno->ring_dma), uno->regs + UNO_REG_EVT_ADDR_LO);
	writel(upper_32_bits(uno->ring_dma), uno->regs + UNO_REG_EVT_ADDR_HI);
	writel(UNO_RING_RECORDS, uno->regs + UNO_REG_EVT_RECORDS);
	uno->rd = uno_wr(uno);
	writel(uno->rd, uno->regs + UNO_REG_EVT_RD);

	ret = pci_alloc_irq_vectors(pdev, 1, 1, PCI_IRQ_MSI | PCI_IRQ_MSIX);
	if (ret < 0)
		return ret;
	ret = devm_request_irq(dev, pci_irq_vector(pdev, 0), uno_irq, 0, KBUILD_MODNAME, uno);
	if (ret)
		return ret;

	uno->gpio.label = KBUILD_MODNAME;
	uno->gpio.parent = dev;
	uno->gpio.owner = THIS_MODULE;
	uno->gpio.base = -1;
	uno->gpio.ngpio = UNO_NUM_GPIO;
	uno->gpio.get = uno_gpio_get;
	uno->gpio.set = uno_gpio_set;
	uno->gpio.get_direction = uno_gpio_get_direction;
	uno->gpio.direction_input = uno_gpio_input;
	uno->gpio.direction_output = uno_gpio_output;
	ret = devm_gpiochip_add_data(dev, &uno->gpio, uno);
	if (ret)
		return ret;

	/* cameras out of reset, CAN transceivers active, sensor power still off */
	writel(UNO_CTRL_CAM_RUN, uno->regs + UNO_REG_CTRL);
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

	writel(1, uno->regs + UNO_REG_EVT_CTRL);
	writel(UNO_IRQ_EVENT | UNO_IRQ_FAULT, uno->regs + UNO_REG_IRQ_ENABLE);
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
	return ret;
}

static void uno_remove(struct pci_dev *pdev)
{
	struct uno_capture *uno = pci_get_drvdata(pdev);
	int i;

	misc_deregister(&uno->misc);
	for (i = 0; i < ARRAY_SIZE(uno->clients); i++)
		i2c_unregister_device(uno->clients[i]);
	for (i = 0; i < UNO_NUM_I2C; i++)
		i2c_del_adapter(&uno->i2c[i].adap);
	uno_stop(uno);
}

/* Power-off or reboot: only make the field outputs safe, do not tear the devices down. */
static void uno_shutdown(struct pci_dev *pdev)
{
	uno_stop(pci_get_drvdata(pdev));
}

static const struct pci_device_id uno_ids[] = {
	{ PCI_DEVICE(UNO_PCI_VENDOR_ID, UNO_PCI_DEVICE_ID) },
	{ }
};
MODULE_DEVICE_TABLE(pci, uno_ids);

static struct pci_driver uno_driver = {
	.name = KBUILD_MODNAME,
	.id_table = uno_ids,
	.probe = uno_probe,
	.remove = uno_remove,
	.shutdown = uno_shutdown,
	.driver.dev_groups = uno_groups,
};
module_pci_driver(uno_driver);

MODULE_DESCRIPTION("UNO capture board FPGA (PCIe)");
MODULE_LICENSE("GPL");
