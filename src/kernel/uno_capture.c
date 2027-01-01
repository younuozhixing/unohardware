// SPDX-License-Identifier: GPL-2.0
/*
 * UNO capture board: SPI driver for the FPGA.
 *
 * Provides
 *   /dev/uno_captureN   timestamped event records (UART, CAN, ultrasonic, IMU,
 *                       GPIO edges, frame sync); read() receives records. write()
 *                       sends one UART record (channel 0-7, up to 64 bytes) or one
 *                       classic CAN frame (channel 0-9).
 *   a GPIO chip         GPIO0-7 on connector J4
 *   two I2C adapters    camera I2C bus 0 and 1 on the adapter connector J2
 *   sysfs attributes    sensor power, fault and status
 *   a tap               for another kernel driver that wants one source's records
 *                       (uno_capture_tap.h); uno_can turns CAN frames into SocketCAN
 *
 * It also creates the I2C devices of whichever camera adapter card is fitted.
 * Video does not pass through the FPGA: the cameras feed the processor's own
 * camera inputs, and the frame-sync records here give each frame its time.
 *
 * The register map and the SPI protocol are in include/uno_capture.h.
 */
#include <linux/ctype.h>
#include <linux/delay.h>
#include <linux/gpio/consumer.h>
#include <linux/gpio/driver.h>
#include <linux/i2c.h>
#include <linux/i2c-algo-bit.h>
#include <linux/idr.h>
#include <linux/interrupt.h>
#include <linux/kernel.h>
#include <linux/kfifo.h>
#include <linux/kref.h>
#include <linux/miscdevice.h>
#include <linux/mod_devicetable.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/platform_device.h>
#include <linux/poll.h>
#include <linux/slab.h>
#include <linux/spi/spi.h>
#include <linux/string.h>
#include <linux/uaccess.h>
#include <linux/version.h>
#include <linux/wait.h>
#include <linux/workqueue.h>

#include "uno_capture.h"
#include "uno_capture_tap.h"
#include "uno_compat.h"

#define UNO_QUEUE_RECORDS	4096		/* 320 KiB waiting for user space */
#define UNO_BURST_RECORDS	32		/* records fetched per SPI transfer */
#define UNO_CAPTURE_CLK_HZ	25000000	/* the TCXO on CLK25_TCXO, the logic's only clock */
#define UNO_ADDR_EEPROM		0x57		/* adapter identity, both cards */
#define UNO_ADDR_DESER		0x27		/* MAX96724 on the GMSL2 cards */
#define UNO_ADDR_DESER_B	0x2e		/* second and third MAX96724 on the 12-camera card */
#define UNO_ADDR_DESER_C	0x4e
#define UNO_ADDR_POC		0x28		/* MAX20087 camera power, both GMSL2 cards */
#define UNO_ADDR_POC_B		0x29		/* second and third on the 12-camera card */
#define UNO_ADDR_POC_C		0x2a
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
	struct miscdevice misc;
	unsigned long opened;
	wait_queue_head_t wq;
	DECLARE_KFIFO_PTR(queue, struct uno_event);
	struct mutex queue_lock;	/* one reader of the queue at a time */
	struct mutex tx_lock;		/* one record in the FPGA's transmit registers at a time */
	u32 can_hz;			/* the CAN bit rate in force, 0 = off */
	u32 uart_baud[UNO_NUM_UART];	/* each UART's bit rate, as its divisor gives it */
	/* the capture board's supply and the FPGA's configuration, where the device tree names them */
	struct gpio_desc *power, *pgood, *program, *done;
	struct uno_event *burst;	/* UNO_BURST_RECORDS records, straight off the wire */
	u32 overflow;			/* records lost because user space was too slow */
	u32 bad;			/* records or queue levels that made no sense */
	struct gpio_chip gpio;
	struct uno_i2c i2c[UNO_NUM_I2C];
	/* EEPROM, up to three deserializers and three power protectors, or the mux */
	struct i2c_client *clients[8];
	struct i2c_client *sensors[2];		/* magnetometer and barometer on the sensor bus */
	/* the adapter card's identity block, from the EEPROM at 0x57 (UNO_EEPROM_*) */
	bool card_present;
	bool card_known;
	u8 card_type;
	u16 card_rev;
	u32 card_serial;
	/* The structure and the queue outlive unbind while a file is open: one reference is the
	 * device's (dropped by devres after the interrupt is freed), one each open file's. */
	struct kref ref;
	int id;				/* N of /dev/uno_captureN, free again after unbind */
	bool gone;			/* the device was unbound: readers must stop, not wait */
	u32 spurious;			/* interrupts in a row with no pending status */
	struct work_struct fault_work;	/* re-scan the adapter card after a presence change */
	struct delayed_work irq_retry;	/* a masked interrupt is tried again after a second */
	struct uno_tap tap[UNO_SRC_FRAME + 1];	/* another driver's share of one source */
	struct mutex tap_lock;		/* a tap is not removed while it is being called */
	struct platform_device *can;	/* child device that uno_can binds to */
	struct platform_device *tty;	/* child device that uno_tty binds to */
};

static DEFINE_IDA(uno_ida);

static void uno_free(struct kref *ref)
{
	struct uno_capture *uno = container_of(ref, struct uno_capture, ref);

	kfifo_free(&uno->queue);
	kfree(uno);
}

static void uno_put(void *data)
{
	struct uno_capture *uno = data;

	kref_put(&uno->ref, uno_free);
}

/* ---- register access over SPI ------------------------------------------- */

static int uno_rd_chk(struct uno_capture *uno, u32 reg, u32 *val)
{
	u8 cmd[3] = { reg >> 8 & 0xf, reg & 0xff, 0 };
	__be32 raw = 0;
	int ret = spi_write_then_read(uno->spi, cmd, sizeof(cmd), &raw, sizeof(raw));

	if (ret) {
		dev_err_ratelimited(&uno->spi->dev, "read of register %#x failed: %d\n",
				    reg, ret);
		return ret;
	}
	*val = be32_to_cpu(raw);
	return 0;
}

static u32 uno_rd(struct uno_capture *uno, u32 reg)
{
	u32 val;

	return uno_rd_chk(uno, reg, &val) ? 0 : val;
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

/* The channel ranges of src/include/uno_capture.h. A consumer that indexes a per-channel
 * array with ev->channel must never see a value outside its source's range, so a record
 * that breaks the contract is dropped rather than handed on. */
static bool uno_channel_ok(u8 source, u8 channel)
{
	switch (source) {
	case UNO_SRC_UART:
		return channel <= 7;
	case UNO_SRC_CAN:
		return channel <= 9;
	case UNO_SRC_ULTRASONIC:
		return channel < 12;
	case UNO_SRC_FRAME:
		return channel < UNO_NUM_CAMERAS || channel == UNO_FRAME_SYNC;
	case UNO_SRC_IMU:
		return channel < 2;
	case UNO_SRC_GPIO:
		return channel == 0;
	default:
		return false;
	}
}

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
			if (!ev->source || ev->source > UNO_SRC_FRAME || ev->len > UNO_DATA_MAX ||
			    !uno_channel_ok(ev->source, ev->channel)) {
				uno->bad++;
				continue;
			}
			/* the wire is little endian, like the structure */
			ev->timestamp_ns = le64_to_cpu((__force __le64)ev->timestamp_ns);
			ev->id = le32_to_cpu((__force __le32)ev->id);
			mutex_lock(&uno->tap_lock);
			if (uno->tap[ev->source].event)
				uno->tap[ev->source].event(uno->tap[ev->source].ctx, ev);
			mutex_unlock(&uno->tap_lock);
			if (!kfifo_put(&uno->queue, *ev))
				uno->overflow++;
		}
	}
}

static irqreturn_t uno_irq(int irq, void *data)
{
	struct uno_capture *uno = data;
	u32 status;

	/* HOST_IRQ_N is level-low and neither a failed SPI transfer nor a stuck line can be
	 * cleared by this handler, so returning IRQ_NONE would re-enter at once and pin a
	 * CPU. After a few empty entries in a row, mask the line instead and try it again
	 * a second later: a glitch or a transient transfer error must not leave the board
	 * deaf for good. */
	if (uno_rd_chk(uno, UNO_REG_IRQ_STATUS, &status) || !status) {
		if (++uno->spurious >= 3) {
			dev_warn(&uno->spi->dev, "interrupt with no pending status: masking it\n");
			disable_irq_nosync(irq);
			uno->spurious = 0;
			schedule_delayed_work(&uno->irq_retry, HZ);
		}
		return IRQ_HANDLED;
	}
	uno->spurious = 0;
	uno_wr(uno, UNO_REG_IRQ_STATUS, status);
	if (status & UNO_IRQ_FAULT) {
		dev_warn_ratelimited(&uno->spi->dev, "status changed: %#x\n",
				     uno_rd(uno, UNO_REG_STATUS));
		/* a card may have been plugged in or pulled out: rescan away from this context */
		schedule_work(&uno->fault_work);
	}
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
	/* misc_open() runs under the lock misc_deregister() takes, so the device's own
	 * reference is still held here */
	kref_get(&uno->ref);
	return stream_open(inode, file);
}

static int uno_release(struct inode *inode, struct file *file)
{
	struct uno_capture *uno = to_uno(file);

	clear_bit(0, &uno->opened);
	uno_put(uno);		/* after unbind, the last one frees the structure and the queue */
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
	for (;;) {
		if (kfifo_is_empty(&uno->queue)) {
			if (file->f_flags & O_NONBLOCK)
				return -EAGAIN;
			if (wait_event_interruptible(uno->wq,
						     !kfifo_is_empty(&uno->queue) || READ_ONCE(uno->gone)))
				return -ERESTARTSYS;
		}
		if (READ_ONCE(uno->gone))
			return -ENODEV;
		ret = mutex_lock_interruptible(&uno->queue_lock);
		if (ret)
			return ret;
		/* a second reader on the same description can drain the queue between the
		 * wait and this lock: go back and wait again rather than return 0 (EOF) */
		if (!kfifo_is_empty(&uno->queue))
			break;
		mutex_unlock(&uno->queue_lock);
	}
	ret = kfifo_to_user(&uno->queue, buf, count, &copied);
	mutex_unlock(&uno->queue_lock);
	return ret ? ret : copied;
}

/* Hand one record to the FPGA's transmit registers and wait until it is out. `wait_ms` is how
 * long the record can take on its wire. -ECOMM: the FPGA gave the record up (UNO_TX_FAILED). */
static int uno_tx(struct uno_capture *uno, u32 hdr, u32 id, const u8 *data, unsigned int len,
		  unsigned int wait_ms)
{
	unsigned long deadline;
	unsigned int i;
	u32 go = UNO_TX_BUSY;
	int ret;

	ret = mutex_lock_interruptible(&uno->tx_lock);
	if (ret)
		return ret;
	if (READ_ONCE(uno->gone)) {
		ret = -ENODEV;
		goto out;
	}
	uno_wr(uno, UNO_REG_TX_HDR, hdr);
	uno_wr(uno, UNO_REG_TX_ID, id);
	for (i = 0; i < len; i += 4) {		/* byte 0 in bits 7:0, as the record is laid out */
		u8 w[4] = { 0 };

		memcpy(w, data + i, len - i < 4 ? len - i : 4);
		uno_wr(uno, UNO_REG_TX_DATA + i, w[0] | w[1] << 8 | w[2] << 16 | (u32)w[3] << 24);
	}
	uno_wr(uno, UNO_REG_TX_GO, 1);
	/* success must not be claimed for bytes that never left: wait for the FPGA to say so */
	deadline = jiffies + msecs_to_jiffies(wait_ms);
	for (;;) {
		ret = uno_rd_chk(uno, UNO_REG_TX_GO, &go);
		if (ret || !(go & UNO_TX_BUSY) || !time_before(jiffies, deadline))
			break;
		usleep_range(200, 400);
	}
	if (!ret && (go & UNO_TX_BUSY))
		ret = -ETIMEDOUT;
	else if (!ret && (go & UNO_TX_FAILED))
		ret = -ECOMM;
out:
	mutex_unlock(&uno->tx_lock);
	return ret;
}

static int uno_can_tx(struct uno_capture *uno, u8 channel, u32 id, bool ext, const u8 *data, u8 len)
{
	unsigned int bit_us;

	if (channel >= UNO_NUM_CAN || len > UNO_CAN_DATA_MAX ||
	    (id & ~(ext ? UNO_CAN_ID_EXT_MASK : UNO_CAN_ID_STD_MASK)))
		return -EINVAL;
	bit_us = READ_ONCE(uno->can_hz);	/* read once: a rate change to 0 must not reach the division */
	if (!bit_us)
		return -ENETDOWN;
	/* sixteen tries of a frame of at most 160 bits with its idle time, and as much again for
	 * other nodes' frames in between; then the bus is not letting it out */
	bit_us = 1000000 / bit_us;
	return uno_tx(uno, UNO_SRC_CAN | channel << 8 | len << 16 | (ext ? UNO_FLAG_CAN_EXT << 24 : 0),
		      id, data, len, 10 + 2 * 16 * 175 * bit_us / 1000);
}

/* One record to send. A UART record is UNO_SRC_UART, channel 0-7, 1 to 64 bytes, sent at 115200 8N1
 * like the receivers (uart_baud changes a channel's rate); on channels 4-7 the FPGA holds the RS-485 driver enabled for the record. A
 * CAN record is UNO_SRC_CAN, channel 0-9, the identifier in `id`, UNO_FLAG_CAN_EXT for 29 bits and
 * up to 8 bytes; it fails with -ECOMM if no node acknowledges it. write() returns when the record
 * is out, so two writers cannot interleave. */
static ssize_t uno_write(struct file *file, const char __user *buf, size_t count, loff_t *pos)
{
	struct uno_capture *uno = to_uno(file);
	struct uno_event ev;
	int ret;

	if (count != sizeof(ev))
		return -EINVAL;
	if (copy_from_user(&ev, buf, sizeof(ev)))
		return -EFAULT;
	if (ev.len > UNO_DATA_MAX)
		return -EINVAL;
	if (ev.source == UNO_SRC_CAN && ev.channel < UNO_NUM_CAN) {
		if (ev.flags & ~UNO_FLAG_CAN_EXT)	/* CAN FD and bit-rate switch cannot be sent */
			return -EOPNOTSUPP;
		ret = uno_can_tx(uno, ev.channel, ev.id, ev.flags & UNO_FLAG_CAN_EXT, ev.data, ev.len);
		return ret ? ret : count;
	}
	/* nothing else has a transmitter: refuse rather than lose the record without a trace */
	if (ev.source != UNO_SRC_UART || ev.channel >= UNO_NUM_UART)
		return -EOPNOTSUPP;
	if (!ev.len)
		return -EINVAL;
	/* ten bit times a byte: 64 bytes take 5.6 ms at 115200 baud. Allow twice the record's time. */
	/* the same path as the tty driver: one place that reads the rate once and refuses zero */
	ret = uno_capture_uart_send(&uno->spi->dev, ev.channel, ev.data, ev.len);
	return ret ? ret : count;
}

static __poll_t uno_poll(struct file *file, poll_table *wait)
{
	struct uno_capture *uno = to_uno(file);

	poll_wait(file, &uno->wq, wait);
	if (READ_ONCE(uno->gone))
		return EPOLLHUP | EPOLLERR;	/* unbound: the reader must stop, not block */
	/* a record to send is taken at once and write() waits for it itself: always writable */
	return EPOLLOUT | EPOLLWRNORM | (kfifo_is_empty(&uno->queue) ? 0 : EPOLLIN | EPOLLRDNORM);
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

UNO_GPIO_SET(uno_gpio_set)
{
	uno_rmw(gpiochip_get_data(gc), UNO_REG_GPIO_OUT, BIT(offset), value ? BIT(offset) : 0);
	UNO_GPIO_SET_RETURN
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

static int uno_gpio_add(struct uno_capture *uno)
{
	struct device *dev = &uno->spi->dev;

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
	return devm_gpiochip_add_data(dev, &uno->gpio, uno);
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
	/* every edge is a full SPI round trip (11 bytes plus SPI core overhead, tens of us),
	 * so the bus runs at a few kHz, not the 100 kHz a 5 us udelay alone would suggest. The
	 * callbacks sleep, which is what i2c-algo-bit assumes unless can_do_atomic is set. */
	bus->bit.udelay = 5;
	bus->bit.timeout = msecs_to_jiffies(100);
	bus->adap.owner = THIS_MODULE;
	bus->adap.algo_data = &bus->bit;
	bus->adap.dev.parent = &uno->spi->dev;
	/* bus 2 is the on-board sensor bus, 0 and 1 go to the adapter card's cameras */
	snprintf(bus->adap.name, sizeof(bus->adap.name),
		 n == UNO_NUM_I2C - 1 ? "uno-capture %s sensors" : "uno-capture %s cam%d",
		 dev_name(&uno->spi->dev), n);
	return i2c_bit_add_bus(&bus->adap);
}

static bool uno_i2c_present(struct i2c_adapter *adap, u16 addr)
{
	union i2c_smbus_data data;

	return i2c_smbus_xfer(adap, addr, 0, I2C_SMBUS_READ, 0, I2C_SMBUS_BYTE, &data) >= 0;
}

/* CRC-16/CCITT-FALSE, the check in the card's identity block. */
static u16 uno_crc16(const u8 *p, size_t n)
{
	u16 crc = 0xffff;
	int i;

	while (n--) {
		crc ^= (u16)*p++ << 8;
		for (i = 0; i < 8; i++)
			crc = crc & 0x8000 ? (crc << 1) ^ 0x1021 : crc << 1;
	}
	return crc;
}

/* Read and check the identity block (UNO_EEPROM_*). The EEPROM answers random reads byte by byte
 * through the bit-banged bus, so this is fourteen short transfers, at probe only. */
static void uno_card_id(struct uno_capture *uno)
{
	struct i2c_adapter *adap = &uno->i2c[0].adap;
	u8 buf[UNO_EEPROM_BYTES];
	int i;

	uno->card_known = false;
	for (i = 0; i < UNO_EEPROM_BYTES; i++) {
		union i2c_smbus_data data;

		if (i2c_smbus_xfer(adap, UNO_ADDR_EEPROM, 0, I2C_SMBUS_READ, i,
				   I2C_SMBUS_BYTE_DATA, &data) < 0)
			return;
		buf[i] = data.byte;
	}
	if (memcmp(buf, UNO_EEPROM_MAGIC, 4) || buf[4] != UNO_EEPROM_VERSION ||
	    (u16)(buf[12] | buf[13] << 8) != uno_crc16(buf, 12))
		return;
	uno->card_type = buf[5];
	uno->card_rev = buf[6] | buf[7] << 8;
	uno->card_serial = buf[8] | buf[9] << 8 | buf[10] << 16 | (u32)buf[11] << 24;
	uno->card_known = true;
}

/* Create the I2C devices of the adapter card that is plugged in. Runs at probe and again from
 * the fault work item, so it removes whatever the previous card created first. */
static void uno_adapter_card(struct uno_capture *uno)
{
	struct i2c_adapter *adap = &uno->i2c[0].adap;
	struct i2c_board_info info[] = {
		{ I2C_BOARD_INFO("24c02", UNO_ADDR_EEPROM) },
		{ I2C_BOARD_INFO("uno_max96724", UNO_ADDR_DESER) },
		{ I2C_BOARD_INFO("uno_max96724", UNO_ADDR_DESER_B) },
		{ I2C_BOARD_INFO("uno_max96724", UNO_ADDR_DESER_C) },
		{ I2C_BOARD_INFO("uno_max20087", UNO_ADDR_POC) },
		{ I2C_BOARD_INFO("uno_max20087", UNO_ADDR_POC_B) },
		{ I2C_BOARD_INFO("uno_max20087", UNO_ADDR_POC_C) },
		{ I2C_BOARD_INFO("pca9546", UNO_ADDR_MUX) },
	};
	int i, n = 0;

	for (i = 0; i < ARRAY_SIZE(uno->clients); i++) {	/* the card may have changed */
		i2c_unregister_device(uno->clients[i]);
		uno->clients[i] = NULL;
	}
	/* Acknowledge the change that brought us here before reading the status, not after the
	 * scan: a card pulled or plugged while the scan runs then raises the fault again and is
	 * scanned for, instead of being acknowledged unseen. */
	if (uno_rd(uno, UNO_REG_IRQ_STATUS) & UNO_IRQ_FAULT)
		uno_wr(uno, UNO_REG_IRQ_STATUS, UNO_IRQ_FAULT);
	uno->card_present = !!(uno_rd(uno, UNO_REG_STATUS) & UNO_STATUS_ADAPTER);
	if (uno->card_present) {
		uno_card_id(uno);
		for (i = 0; i < ARRAY_SIZE(info); i++) {
			struct i2c_client *client;

			if (!uno_i2c_present(adap, info[i].addr))
				continue;
			client = i2c_new_client_device(adap, &info[i]);
			if (!IS_ERR(client))
				uno->clients[n++] = client;
		}
		dev_info(&uno->spi->dev, "camera adapter card: %d I2C devices, %s\n", n,
			 uno->card_known ? "identity read" : "no identity block");
	} else {
		uno->card_known = false;
		dev_info(&uno->spi->dev, "no camera adapter card\n");
	}
}

static void uno_fault_work(struct work_struct *w)
{
	struct uno_capture *uno = container_of(w, struct uno_capture, fault_work);

	mutex_lock(&uno->lock);
	uno_adapter_card(uno);
	mutex_unlock(&uno->lock);
}

/* The line masked in uno_irq() after empty entries: listen to it again. The teardown cancels
 * this before it disables the interrupt for good, and `gone` keeps a late run harmless. */
static void uno_irq_retry_work(struct work_struct *w)
{
	struct uno_capture *uno = container_of(w, struct uno_capture, irq_retry.work);

	if (!READ_ONCE(uno->gone))
		enable_irq(uno->spi->irq);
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

/* A time in ns held in one register: 0 turns the generator off, anything else must be at least
 * 1 us, or the FPGA could not place the pulse. */
static ssize_t uno_ns_show(struct device *dev, u32 reg, char *buf)
{
	return sysfs_emit(buf, "%u\n", uno_rd(dev_get_drvdata(dev), reg));
}

static ssize_t uno_ns_store(struct device *dev, u32 reg, const char *buf, size_t count)
{
	u32 ns;
	int ret = kstrtou32(buf, 0, &ns);

	if (ret)
		return ret;
	if (ns && ns < 1000)
		return -EINVAL;
	uno_wr(dev_get_drvdata(dev), reg, ns);
	return count;
}

/* A channel mask held in one register, shown as three hex digits; bits beyond limit are refused. */
static ssize_t uno_mask_show(struct device *dev, u32 reg, u32 limit, char *buf)
{
	return sysfs_emit(buf, "%03x\n", uno_rd(dev_get_drvdata(dev), reg) & limit);
}

static ssize_t uno_mask_store(struct device *dev, u32 reg, u32 limit, const char *buf,
			      size_t count)
{
	u32 mask;
	int ret = kstrtou32(buf, 0, &mask);

	if (ret)
		return ret;
	if (mask & ~limit)
		return -EINVAL;
	uno_wr(dev_get_drvdata(dev), reg, mask);
	return count;
}

#define UNO_NS_ATTR(name, reg)								\
static ssize_t name##_show(struct device *dev, struct device_attribute *attr, char *buf)	\
{											\
	return uno_ns_show(dev, reg, buf);						\
}											\
static ssize_t name##_store(struct device *dev, struct device_attribute *attr,		\
			    const char *buf, size_t count)				\
{											\
	return uno_ns_store(dev, reg, buf, count);					\
}

#define UNO_MASK_ATTR(name, reg, limit)							\
static ssize_t name##_show(struct device *dev, struct device_attribute *attr, char *buf)	\
{											\
	return uno_mask_show(dev, reg, limit, buf);					\
}											\
static ssize_t name##_store(struct device *dev, struct device_attribute *attr,		\
			    const char *buf, size_t count)				\
{											\
	return uno_mask_store(dev, reg, limit, buf, count);				\
}

/* CAM_FSYNC period in ns; 0 stops the pulse. The FPGA generates the pulse and records its
 * time, which is how a frame gets its timestamp, so this has to be reachable from user space. */
UNO_NS_ATTR(fsync_period_ns, UNO_REG_FSYNC_PERIOD)
static DEVICE_ATTR_RW(fsync_period_ns);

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

/* ---- ultrasonic trigger generator --------------------------------------- */

static ssize_t us_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct uno_capture *uno = dev_get_drvdata(dev);

	return sysfs_emit(buf, "period_ns %u\nwidth_ns %u\nmask 0x%03x\n",
			  uno_rd(uno, UNO_REG_US_PERIOD), uno_rd(uno, UNO_REG_US_WIDTH),
			  uno_rd(uno, UNO_REG_US_MASK) & 0xfff);
}
static DEVICE_ATTR_RO(us);

/* `event` is the FPGA triggering by itself: `echo us_period_ns 25000`, `echo 0 > us_period_ns`.
 * The echoes then arrive as UNO_SRC_ULTRASONIC records and need nothing from this side. */
UNO_NS_ATTR(us_period_ns, UNO_REG_US_PERIOD)
static DEVICE_ATTR_RW(us_period_ns);

UNO_NS_ATTR(us_width_ns, UNO_REG_US_WIDTH)
static DEVICE_ATTR_RW(us_width_ns);

UNO_MASK_ATTR(us_mask, UNO_REG_US_MASK, 0xfff)		/* twelve sensors */
static DEVICE_ATTR_RW(us_mask);

UNO_MASK_ATTR(can_mask, UNO_REG_CAN_MASK, 0x3ff)		/* ten transceivers */
static DEVICE_ATTR_RW(can_mask);

/* bit n = channel n only listens: no acknowledge, no frame. All ten after reset. */
UNO_MASK_ATTR(can_listen, UNO_REG_CAN_LISTEN, 0x3ff)
static DEVICE_ATTR_RW(can_listen);

/* the status LED beside J2 */
static ssize_t led_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%d\n", !!(uno_rd(dev_get_drvdata(dev), UNO_REG_CTRL) & UNO_CTRL_LED));
}

static ssize_t led_store(struct device *dev, struct device_attribute *attr, const char *buf, size_t count)
{
	bool on;
	int ret = kstrtobool(buf, &on);

	if (ret)
		return ret;
	uno_rmw(dev_get_drvdata(dev), UNO_REG_CTRL, UNO_CTRL_LED, on ? UNO_CTRL_LED : 0);
	return count;
}
static DEVICE_ATTR_RW(led);

/* the sensors' interrupt lines as the pins are now: the levels, not latched events */
static ssize_t sensor_int_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	u32 v = uno_rd(dev_get_drvdata(dev), UNO_REG_SENS_INT);

	return sysfs_emit(buf, "imu0 %d\nmag %d\nbaro %d\nimu1 %d\n", !!(v & UNO_SENS_INT_IMU0),
			  !!(v & UNO_SENS_INT_MAG), !!(v & UNO_SENS_INT_BARO), !!(v & UNO_SENS_INT_IMU1));
}
static DEVICE_ATTR_RO(sensor_int);

/* how often the FPGA repeats the last sensor SPI read by itself; see sensor_spi below */
UNO_NS_ATTR(imu_poll_ns, UNO_REG_IMU_POLL)
static DEVICE_ATTR_RW(imu_poll_ns);

/* ---- UART bit rates ------------------------------------------------------ */

/* `cat uart_baud` lists the eight channels; `echo "4 9600" > uart_baud` sets one. The FPGA counts
 * whole clocks of its 25 MHz per bit, so a rate is taken only if that lands within 2 % of it
 * (a UART tolerates about 4 % between its two ends) and gives at least eight clocks to a bit:
 * 382 baud to 3 Mbaud, every common rate up to 921600 among them. */
static ssize_t uart_baud_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct uno_capture *uno = dev_get_drvdata(dev);
	int i, n = 0;

	for (i = 0; i < UNO_NUM_UART; i++)
		n += sysfs_emit_at(buf, n, "%d %u\n", i, uno->uart_baud[i]);
	return n;
}

static ssize_t uart_baud_store(struct device *dev, struct device_attribute *attr, const char *buf,
			       size_t count)
{
	struct uno_capture *uno = dev_get_drvdata(dev);
	unsigned int ch, baud, div, got;

	if (sscanf(buf, "%u %u", &ch, &baud) != 2 || ch >= UNO_NUM_UART || !baud)
		return -EINVAL;
	div = (UNO_CAPTURE_CLK_HZ + baud / 2) / baud;
	if (div < UNO_UART_DIV_MIN || div > 0xffff)
		return -EINVAL;
	got = UNO_CAPTURE_CLK_HZ / div;
	if ((got > baud ? got - baud : baud - got) * 50 > baud)
		return -EINVAL;
	mutex_lock(&uno->tx_lock);		/* not under a record that is being sent */
	uno_wr(uno, UNO_REG_UART_DIV(ch), div);
	uno->uart_baud[ch] = baud;
	mutex_unlock(&uno->tx_lock);
	return count;
}
static DEVICE_ATTR_RW(uart_baud);

/* ---- CAN receive -------------------------------------------------------- */

/* The clocks-per-bit divisor for a bit rate, from the board's 25 MHz; 0 stops reception. */
static int uno_can_timing(struct uno_capture *uno, u32 hz)
{
	u32 div;

	if (!hz) {
		uno_wr(uno, UNO_REG_CAN_TIMING, 0);
		WRITE_ONCE(uno->can_hz, 0);
		return 0;
	}
	div = UNO_CAPTURE_CLK_HZ / hz;
	if (div < 8 || div > 0xffff)	/* fewer than eight clocks cannot be sampled reliably */
		return -EINVAL;
	uno_wr(uno, UNO_REG_CAN_TIMING, BIT(31) | div);
	WRITE_ONCE(uno->can_hz, hz);	/* read once by uno_can_tx: a rate change must not race it */
	return 0;
}

int uno_capture_tap(struct device *dev, u8 source, const struct uno_tap *tap)
{
	struct uno_capture *uno = dev_get_drvdata(dev);
	int ret = 0;

	if (!uno || !source || source > UNO_SRC_FRAME)
		return -EINVAL;
	mutex_lock(&uno->tap_lock);
	if (tap && uno->tap[source].event)
		ret = -EBUSY;
	else if (tap)
		uno->tap[source] = *tap;
	else
		memset(&uno->tap[source], 0, sizeof(uno->tap[source]));
	mutex_unlock(&uno->tap_lock);
	return ret;
}
EXPORT_SYMBOL_GPL(uno_capture_tap);

int uno_capture_can(struct device *dev, u32 bit_hz, u32 mask, u32 listen)
{
	struct uno_capture *uno = dev_get_drvdata(dev);
	int ret;

	if (!uno || (mask & ~0x3ffu) || (listen & ~0x3ffu))	/* ten transceivers */
		return -EINVAL;
	/* a channel stops driving the bus before anything else about it changes */
	uno_wr(uno, UNO_REG_CAN_LISTEN, (listen | ~mask) & 0x3ff);
	ret = uno_can_timing(uno, bit_hz);
	if (!ret)
		uno_wr(uno, UNO_REG_CAN_MASK, mask);
	return ret;
}
EXPORT_SYMBOL_GPL(uno_capture_can);

int uno_capture_can_send(struct device *dev, u8 channel, u32 id, bool ext, const u8 *data, u8 len)
{
	struct uno_capture *uno = dev_get_drvdata(dev);

	return uno ? uno_can_tx(uno, channel, id, ext, data, len) : -ENODEV;
}
EXPORT_SYMBOL_GPL(uno_capture_can_send);

/* Send bytes on one UART, at its current bit rate; returns when they are out. Channels 4-7 hold
 * their RS-485 driver enabled for exactly these bytes. */
int uno_capture_uart_send(struct device *dev, u8 channel, const u8 *data, u8 len)
{
	struct uno_capture *uno = dev_get_drvdata(dev);
	u32 baud;

	if (!uno || channel >= UNO_NUM_UART || !len || len > UNO_DATA_MAX)
		return -EINVAL;
	baud = READ_ONCE(uno->uart_baud[channel]);
	if (!baud)		/* not set yet: the record would be timed against a zero rate */
		return -EAGAIN;
	return uno_tx(uno, UNO_SRC_UART | channel << 8 | len << 16, 0, data, len,
		      20 + 2 * len * 10 * 1000 / baud);
}
EXPORT_SYMBOL_GPL(uno_capture_uart_send);

/* `echo 500000 > can_bit_hz` sets the bit rate and starts reception on the enabled channels; the
 * clocks-per-bit divisor is derived here from the board's 25 MHz, so user space never spells out
 * a divider. `echo 0` stops reception. */
static ssize_t can_bit_hz_store(struct device *dev, struct device_attribute *attr,
				const char *buf, size_t count)
{
	u32 hz;
	int ret = kstrtou32(buf, 0, &hz);

	if (!ret)
		ret = uno_can_timing(dev_get_drvdata(dev), hz);
	return ret ? ret : count;
}
static ssize_t can_bit_hz_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	u32 t = uno_rd(dev_get_drvdata(dev), UNO_REG_CAN_TIMING);

	if (!(t & BIT(31)) || !(t & 0xffff))
		return sysfs_emit(buf, "0\n");
	return sysfs_emit(buf, "%u\n", UNO_CAPTURE_CLK_HZ / (t & 0xffff));
}
static DEVICE_ATTR_RW(can_bit_hz);

/* ---- sensor SPI --------------------------------------------------------- */

/* len bytes, each one or two hex digits, separated by white space and nothing after them */
static int uno_parse_hex(const char *p, u8 *out, unsigned int len)
{
	unsigned int i;

	for (i = 0; i < len; i++) {
		int hi, lo;

		p = skip_spaces(p);
		hi = hex_to_bin(p[0]);
		if (hi < 0)
			return -EINVAL;
		lo = hex_to_bin(p[1]);
		if (lo < 0) {
			out[i] = hi;
			p += 1;
		} else {
			out[i] = hi << 4 | lo;
			p += 2;
		}
		if (*p && !isspace(*p))
			return -EINVAL;
	}
	return *skip_spaces(p) ? -EINVAL : 0;
}

/* One transfer, described in the FPGA's registers. `echo "0 0 6 0x2f" > sensor_spi` starts a read
 * of six bytes from register 0x2f on port 0 (the on-board ICM-45686); reading the attribute
 * returns the bytes that came back. `write` transfers carry their payload as hex after the
 * header: "port write len reg hex...". The FPGA can also repeat the last read by itself; see
 * `imu_poll_ns`, which is how a sensor stream is produced without one wakeup per sample. */
static ssize_t sensor_spi_store(struct device *dev, struct device_attribute *attr,
				const char *buf, size_t count)
{
	struct uno_capture *uno = dev_get_drvdata(dev);
	unsigned int port, write, len, reg, i;
	u8 tx[64] = { 0 };
	u32 ctrl;
	unsigned long deadline;
	int ret = 0, n, used = -1;

	n = sscanf(buf, "%u %u %u %x%n", &port, &write, &len, &reg, &used);
	if (n != 4)
		return -EINVAL;
	if (port >= UNO_IMU_PORTS || write > 1 || len < 1 || len > 64 || reg > 0xff)
		return -EINVAL;
	if (write && (used < 0 || uno_parse_hex(buf + used, tx, len)))
		return -EINVAL;

	ctrl = (len << 16) | (port << 8) | (write << 1);
	mutex_lock(&uno->lock);
	/* the FPGA files TX words under the port of the last CTRL write: select this one first,
	 * without starting, or the bytes land in the other port's buffer */
	uno_wr(uno, UNO_REG_IMU_CTRL, ctrl);
	for (i = 0; i < len; i += 4) {
		u32 word = 0;
		int b;

		for (b = 0; b < 4; b++)
			if (i + b < len)
				word |= tx[i + b] << (8 * b);
		uno_wr(uno, UNO_REG_IMU_TX + 4 * (i / 4), word);
	}
	uno_wr(uno, UNO_REG_IMU_ADDR, reg);
	uno_wr(uno, UNO_REG_IMU_CTRL, ctrl | 1);
	/* the transfer is 1 MHz at most: 64 bytes of 8 bits is about 520 us. Allow a second. */
	deadline = jiffies + HZ;
	/* -EBUSY only if the deadline passes with the FPGA still moving bytes. The result has to
	 * be decided by the last look, not the first: the transfer is always busy on the first. */
	for (;;) {
		ctrl = uno_rd(uno, UNO_REG_IMU_CTRL);
		ret = ctrl & 1 ? -EBUSY : 0;
		if (!ret || !time_before(jiffies, deadline))
			break;
		usleep_range(1000, 2000);
	}
	mutex_unlock(&uno->lock);
	if (ret)
		return ret;
	return count;
}

static ssize_t sensor_spi_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct uno_capture *uno = dev_get_drvdata(dev);
	u32 ctrl = uno_rd(uno, UNO_REG_IMU_CTRL);
	/* the field is seven bits wide but RX holds 64 bytes: never read past it */
	u32 len = min_t(u32, (ctrl >> 16) & 0x7f, UNO_DATA_MAX);
	unsigned int i;
	int n = 0;

	for (i = 0; i < len && n < PAGE_SIZE - 3; i++) {
		u32 word = uno_rd(uno, UNO_REG_IMU_RX + 4 * (i / 4));

		n += scnprintf(buf + n, PAGE_SIZE - n, "%02x", (word >> (8 * (i % 4))) & 0xff);
	}
	n += scnprintf(buf + n, PAGE_SIZE - n, "\n");
	return n;
}
static DEVICE_ATTR_RW(sensor_spi);

/* The adapter card's identity block (UNO_EEPROM_*): "gmsl12 rev 2 serial 00001234", "unknown" for a
 * card whose EEPROM has no valid block, "none" with no card fitted. */
static ssize_t card_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct uno_capture *uno = dev_get_drvdata(dev);
	static const char *const names[] = {
		[UNO_CARD_HDMI] = "hdmi", [UNO_CARD_GMSL4] = "gmsl4", [UNO_CARD_GMSL12] = "gmsl12",
	};
	const char *name;
	bool present, known;
	u8 type;
	u16 rev;
	u32 serial;

	/* the fault work rewrites the identity block under the register lock: read it as one set */
	mutex_lock(&uno->lock);
	present = uno->card_present;
	known = uno->card_known;
	type = uno->card_type;
	rev = uno->card_rev;
	serial = uno->card_serial;
	mutex_unlock(&uno->lock);
	name = type < ARRAY_SIZE(names) ? names[type] : NULL;
	if (!present)
		return sysfs_emit(buf, "none\n");
	if (!known || !name)
		return sysfs_emit(buf, "unknown\n");
	return sysfs_emit(buf, "%s rev %u serial %08x\n", name, rev, serial);
}
static DEVICE_ATTR_RO(card);

static struct attribute *uno_attrs[] = {
	&dev_attr_sensor_power.attr,
	&dev_attr_fsync_period_ns.attr,
	&dev_attr_status.attr,
	&dev_attr_time_ns.attr,
	&dev_attr_us.attr,
	&dev_attr_us_period_ns.attr,
	&dev_attr_us_width_ns.attr,
	&dev_attr_us_mask.attr,
	&dev_attr_can_bit_hz.attr,
	&dev_attr_can_mask.attr,
	&dev_attr_can_listen.attr,
	&dev_attr_uart_baud.attr,
	&dev_attr_led.attr,
	&dev_attr_sensor_int.attr,
	&dev_attr_sensor_spi.attr,
	&dev_attr_card.attr,
	&dev_attr_imu_poll_ns.attr,
	NULL
};
ATTRIBUTE_GROUPS(uno);

/* ---- probe / remove ----------------------------------------------------- */

static void uno_stop(struct uno_capture *uno)
{
	uno_wr(uno, UNO_REG_IRQ_ENABLE, 0);
	uno_wr(uno, UNO_REG_EVT_CTRL, 0);
	uno_wr(uno, UNO_REG_CAN_LISTEN, 0x3ff);		/* no channel drives its bus */
	/* sensors off, CAN transceivers in standby, cameras in reset, LED off */
	uno_wr(uno, UNO_REG_CTRL, UNO_CTRL_CAN_STB_A | UNO_CTRL_CAN_STB_B);
}

/* The on-board sensor bus: the BMM350 magnetometer and the BMP581 barometer sit on it permanently.
 * Their drivers bind if the kernel has them; the address is the board's, so the device is right
 * whether or not a driver is loaded. */
#define UNO_ADDR_MAG		0x14		/* BMM350 with ADSEL low, which is how it is wired */
#define UNO_ADDR_BARO		0x47		/* BMP581 with SDO high, which is how it is wired */

static void uno_sensor_bus(struct uno_capture *uno, bool add)
{
	static const struct i2c_board_info info[] = {
		{ I2C_BOARD_INFO("bmm350", UNO_ADDR_MAG) },
		{ I2C_BOARD_INFO("bmp581", UNO_ADDR_BARO) },
	};
	struct i2c_adapter *adap = &uno->i2c[UNO_NUM_I2C - 1].adap;
	int i;

	for (i = 0; i < ARRAY_SIZE(info); i++) {
		if (!add) {
			i2c_unregister_device(uno->sensors[i]);
			uno->sensors[i] = NULL;
			continue;
		}
		/* Created whether or not the chip answers: the bus is the board's, and whether the
		 * sensor is there is its own driver's decision, not this one's. */
		uno->sensors[i] = i2c_new_client_device(adap, &info[i]);
		if (IS_ERR(uno->sensors[i]))
			uno->sensors[i] = NULL;
	}
}

/* ---- power and configuration ------------------------------------------- */

static int uno_wait_high(struct gpio_desc *line, unsigned int ms)
{
	unsigned long deadline = jiffies + msecs_to_jiffies(ms);

	for (;;) {
		if (gpiod_get_value_cansleep(line) > 0)
			return 0;
		if (!time_before(jiffies, deadline))
			return -ETIMEDOUT;
		usleep_range(1000, 2000);
	}
}

static void uno_power_off(void *data)
{
	struct uno_capture *uno = data;

	gpiod_set_value_cansleep(uno->power, 0);
}

/*
 * The capture board's three converters are off until CAPT_PWR_EN is raised (100 k to ground on the
 * board), and the FPGA then loads itself from its flash. Four optional lines in the device tree:
 *   power-gpios    CAPT_PWR_EN, enables the converters
 *   pgood-gpios    CAPT_PGOOD, high when all three are in regulation
 *   program-gpios  CFG_PROGRAMN (active low, open drain): a pulse makes the FPGA load again
 *   done-gpios     CFG_DONE, high when it has
 * Without them the board is taken to be powered and configured by something else.
 *
 * The FPGA is an AMD Artix-7 XC7A100T (CSG324) configured in Master SPI x1 from a W25Q128: after
 * power or a PROGRAM_B pulse it clears its configuration and clocks the bitstream in from the
 * flash at the CCLK its bitstream selects (a few MHz by default), and the part's configuration is
 * tens of Mbit, so DONE takes seconds to rise. The Lattice LFCPNX-100 the board had before loaded
 * in well under a second; a timeout sized for it would pulse PROGRAM_B again while the first load
 * was still running and then fail the probe.
 */
#define UNO_CONFIG_TIMEOUT_MS	20000

static int uno_power_on(struct uno_capture *uno)
{
	struct device *dev = &uno->spi->dev;
	unsigned int waited;
	int ret;

	uno->power = devm_gpiod_get_optional(dev, "power", GPIOD_OUT_LOW);
	if (IS_ERR(uno->power))
		return PTR_ERR(uno->power);
	uno->pgood = devm_gpiod_get_optional(dev, "pgood", GPIOD_IN);
	if (IS_ERR(uno->pgood))
		return PTR_ERR(uno->pgood);
	uno->program = devm_gpiod_get_optional(dev, "program", GPIOD_OUT_LOW);	/* not asserted */
	if (IS_ERR(uno->program))
		return PTR_ERR(uno->program);
	uno->done = devm_gpiod_get_optional(dev, "done", GPIOD_IN);
	if (IS_ERR(uno->done))
		return PTR_ERR(uno->done);

	ret = devm_add_action_or_reset(dev, uno_power_off, uno);
	if (ret)
		return ret;
	if (uno->power) {
		gpiod_set_value_cansleep(uno->power, 1);
		if (!uno->pgood)
			msleep(20);
		else if (uno_wait_high(uno->pgood, 100))
			return dev_err_probe(dev, -ETIMEDOUT, "the capture board's supplies did not come up\n");
	}
	if (uno->done) {
		ret = uno_wait_high(uno->done, UNO_CONFIG_TIMEOUT_MS);
		if (ret && uno->program) {	/* once more, from the top */
			gpiod_set_value_cansleep(uno->program, 1);
			usleep_range(1000, 2000);
			gpiod_set_value_cansleep(uno->program, 0);
			ret = uno_wait_high(uno->done, UNO_CONFIG_TIMEOUT_MS);
		}
		if (ret)
			return dev_err_probe(dev, ret, "the FPGA did not configure: CFG_DONE stays low\n");
	} else if (uno->power) {
		/* No DONE line to watch: the FPGA answers in its ID register once the load is done. */
		for (waited = 0; waited < UNO_CONFIG_TIMEOUT_MS; waited += 100) {
			if (uno_rd(uno, UNO_REG_ID) == UNO_ID_MAGIC)
				break;
			msleep(100);
		}
		if (waited >= UNO_CONFIG_TIMEOUT_MS)
			return dev_err_probe(dev, -ETIMEDOUT,
					     "the FPGA did not answer in %u ms (no done-gpios to watch)\n",
					     UNO_CONFIG_TIMEOUT_MS);
	}
	return 0;
}

static int uno_probe(struct spi_device *spi)
{
	struct device *dev = &spi->dev;
	struct uno_capture *uno;
	u32 id, version;
	int i, ret;

	/* Not devm: a file opened before unbind still points here. The device's reference is
	 * dropped by devres, after everything requested below it, the interrupt included. */
	uno = kzalloc(sizeof(*uno), GFP_KERNEL);
	if (!uno)
		return -ENOMEM;
	kref_init(&uno->ref);
	ret = devm_add_action_or_reset(dev, uno_put, uno);
	if (ret)
		return ret;
	uno->spi = spi;
	mutex_init(&uno->lock);
	mutex_init(&uno->queue_lock);
	mutex_init(&uno->tx_lock);
	mutex_init(&uno->tap_lock);
	init_waitqueue_head(&uno->wq);
	INIT_WORK(&uno->fault_work, uno_fault_work);
	INIT_DELAYED_WORK(&uno->irq_retry, uno_irq_retry_work);
	spi_set_drvdata(spi, uno);

	spi->mode = SPI_MODE_0;
	spi->bits_per_word = 8;
	/* the FPGA samples SCLK with its 25 MHz clock: a fifth of it is the ceiling */
	if (!spi->max_speed_hz || spi->max_speed_hz > UNO_SPI_MAX_HZ) {
		if (spi->max_speed_hz > UNO_SPI_MAX_HZ)
			dev_warn(dev, "%u Hz is above the %u Hz the FPGA samples; using %u Hz\n",
				 spi->max_speed_hz, UNO_SPI_MAX_HZ, UNO_SPI_MAX_HZ);
		spi->max_speed_hz = UNO_SPI_MAX_HZ;
	}
	ret = spi_setup(spi);
	if (ret)
		return ret;
	if (!spi->irq)
		return dev_err_probe(dev, -EINVAL,
				     "no interrupt: HOST_IRQ_N must be described\n");

	ret = uno_power_on(uno);
	if (ret)
		return ret;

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
	ret = kfifo_alloc(&uno->queue, UNO_QUEUE_RECORDS, GFP_KERNEL);	/* freed by uno_free() */
	if (ret)
		return ret;

	uno_stop(uno);
	for (i = 0; i < UNO_NUM_UART; i++) {	/* the reset value, whatever was there before */
		uno->uart_baud[i] = 115200;
		uno_wr(uno, UNO_REG_UART_DIV(i), UNO_CAPTURE_CLK_HZ / 115200);
	}
	ret = uno_gpio_add(uno);
	if (ret)
		return ret;

	/* cameras out of reset, CAN transceivers active, sensor power still off */
	uno_wr(uno, UNO_REG_CTRL, UNO_CTRL_CAM_RUN);
	msleep(20);
	for (i = 0; i < UNO_NUM_I2C; i++) {
		ret = uno_i2c_add(uno, i);
		if (ret)
			goto err_i2c;
	}
	uno_adapter_card(uno);
	uno_sensor_bus(uno, true);

	/* Requested only now, when everything the handler and the fault work touch exists, so
	 * no error path below has to race them. The FPGA's interrupts stay off until the end. */
	ret = devm_request_threaded_irq(dev, spi->irq, NULL, uno_irq, IRQF_ONESHOT,
					KBUILD_MODNAME, uno);
	if (ret)
		goto err_clients;

	/* the lowest free number, so an unbind and bind keeps /dev/uno_capture0 */
	uno->id = ida_alloc(&uno_ida, GFP_KERNEL);
	if (uno->id < 0) {
		ret = uno->id;
		goto err_irq;
	}
	uno->misc.minor = MISC_DYNAMIC_MINOR;
	uno->misc.name = devm_kasprintf(dev, GFP_KERNEL, "uno_capture%d", uno->id);
	if (!uno->misc.name) {
		ret = -ENOMEM;
		goto err_id;
	}
	uno->misc.fops = &uno_fops;
	uno->misc.parent = dev;
	ret = misc_register(&uno->misc);
	if (ret)
		goto err_id;

	uno_wr(uno, UNO_REG_EVT_CTRL, 1);
	uno_wr(uno, UNO_REG_IRQ_ENABLE, UNO_IRQ_EVENT | UNO_IRQ_FAULT);
	dev_info(dev, "UNO capture FPGA %u.%u, /dev/%s\n", version >> 16, version & 0xffff,
		 uno->misc.name);
	/* something for uno_can and uno_tty to bind to; the board works without them */
	uno->can = platform_device_register_data(dev, "uno-can", PLATFORM_DEVID_AUTO, NULL, 0);
	if (IS_ERR(uno->can))
		uno->can = NULL;
	uno->tty = platform_device_register_data(dev, "uno-tty", PLATFORM_DEVID_AUTO, NULL, 0);
	if (IS_ERR(uno->tty))
		uno->tty = NULL;
	return 0;

err_id:
	ida_free(&uno_ida, uno->id);
err_irq:
	devm_free_irq(dev, spi->irq, uno);
	cancel_delayed_work_sync(&uno->irq_retry);	/* no handler left to schedule it again */
	cancel_work_sync(&uno->fault_work);
err_clients:
	for (i = 0; i < ARRAY_SIZE(uno->clients); i++)
		i2c_unregister_device(uno->clients[i]);
	uno_sensor_bus(uno, false);
	i = UNO_NUM_I2C;
err_i2c:
	while (i--)
		i2c_del_adapter(&uno->i2c[i].adap);
	uno_stop(uno);
	return ret;
}

static void uno_teardown(struct spi_device *spi)
{
	struct uno_capture *uno = spi_get_drvdata(spi);
	int i;

	/* first, while all it uses is still there: their drivers remove their taps and devices */
	/* a child that failed to register at probe is NULL: the board works without it, and
	 * platform_device_unregister() does not check */
	if (uno->can)
		platform_device_unregister(uno->can);
	if (uno->tty)
		platform_device_unregister(uno->tty);
	misc_deregister(&uno->misc);	/* no new opens; open fds keep their file */
	ida_free(&uno_ida, uno->id);
	/* Wake a reader blocked in read() and tell it the device is gone. misc_deregister()
	 * does not wait for open file descriptors, and disable_irq() stops the only other
	 * caller of wake_up_interruptible(), so without this the reader would sleep for ever.
	 * Its file holds a reference: the structure and the queue stay until it is closed. */
	WRITE_ONCE(uno->gone, true);
	wake_up_interruptible_all(&uno->wq);
	/* Drain what is already inside: a write() may be waiting out a record on its wire, and a
	 * sysfs store or sensor transfer may hold the register lock. Taking and dropping each lock
	 * waits for them; uno_tx() checks `gone` after taking tx_lock, so no later writer gets as far
	 * as a register access before the interrupt, the adapters and the SPI device are torn down. */
	mutex_lock(&uno->tx_lock);
	mutex_unlock(&uno->tx_lock);
	mutex_lock(&uno->lock);
	mutex_unlock(&uno->lock);
	/* stop the interrupt thread before anything it touches is torn down: it issues SPI
	 * transfers and schedules the fault work, which uses the I2C adapters deleted below */
	disable_irq(spi->irq);
	/* after disable_irq() no handler is left to schedule it; a pending retry would otherwise
	 * run after the structure is freed */
	cancel_delayed_work_sync(&uno->irq_retry);
	/* the fault work item scans the adapter card and registers I2C devices: it must not run
	 * while those adapters are being deleted below */
	cancel_work_sync(&uno->fault_work);
	for (i = 0; i < ARRAY_SIZE(uno->clients); i++)
		i2c_unregister_device(uno->clients[i]);
	uno_sensor_bus(uno, false);
	for (i = 0; i < UNO_NUM_I2C; i++)
		i2c_del_adapter(&uno->i2c[i].adap);
	uno_stop(uno);
	/* the device's reference goes with devres (uno_put), after the interrupt is freed */
}

UNO_SPI_REMOVE(uno_remove)
{
	uno_teardown(spi);
	UNO_REMOVE_RETURN
}

/* Power-off or reboot: only make the field outputs safe, do not tear the devices down. */
static void uno_shutdown(struct spi_device *spi)
{
	struct uno_capture *uno = spi_get_drvdata(spi);

	/* same as teardown: wait out a record on its wire and any register access in progress, and
	 * turn later writers away, before the outputs are made safe */
	WRITE_ONCE(uno->gone, true);
	cancel_delayed_work_sync(&uno->irq_retry);	/* its run would see `gone` anyway; do not leave it */
	mutex_lock(&uno->tx_lock);
	mutex_unlock(&uno->tx_lock);
	mutex_lock(&uno->lock);
	mutex_unlock(&uno->lock);
	uno_stop(uno);
	gpiod_set_value_cansleep(uno->power, 0);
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
