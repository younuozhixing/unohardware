// SPDX-License-Identifier: GPL-2.0
/*
 * UNO capture board: the eight UARTs as tty devices.
 *
 * The capture FPGA receives UART bytes and queues them as records; uno_capture reads them. This
 * driver takes its share of those records (uno_capture_tap.h) and hands each channel's bytes to
 * its tty, so ordinary serial software works without knowing the board:
 *
 *   stty -F /dev/ttyUNO0 raw 115200
 *   cat /dev/ttyUNO0
 *   printf 'AT\r\n' > /dev/ttyUNO4      # channel 4: RS-485, the driver is enabled for the bytes
 *
 * What the hardware sets:
 *   - Eight channels: 0-3 RS-232 (channels with a transceiver), 4-7 RS-485 half duplex. On 4-7 the
 *     FPGA holds the RS-485 driver enabled for exactly the bytes of one record and turns that
 *     channel's receiver off for as long: the driver must not see its own bytes.
 *   - The bit rate of a channel is the FPGA's divisor, set through uno_capture's `uart_baud`
 *     attribute (`echo "4 9600" > /sys/.../uart_baud`) and shared with the character device. The
 *     tty's termios speed is not wired to the hardware and is ignored.
 *   - One record carries 1 to 64 bytes, so a tty write goes out in chunks of at most 64, one record
 *     at a time; a write waits for each record to leave the FPGA. Writes and CAN share the board's
 *     one transmit path.
 *   - Received bytes keep the FPGA's nanosecond timestamp only as records on /dev/uno_captureN;
 *     the tty path carries the bytes, not the timestamps.
 *
 * The records still reach /dev/uno_captureN. This driver has not run on hardware.
 */
#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/platform_device.h>
#include <linux/slab.h>
#include <linux/tty.h>
#include <linux/tty_driver.h>
#include <linux/tty_flip.h>
#include <linux/version.h>

#include "uno_capture_tap.h"
#include "uno_compat.h"

#define UNO_TTY_PORTS	UNO_NUM_UART
#define UNO_TTY_CHUNK	UNO_DATA_MAX	/* bytes in one record */

struct uno_tty;

struct uno_tty_port {
	struct tty_port port;
	struct uno_tty *u;
	unsigned int idx;		/* the board's channel */
};

struct uno_tty {
	struct device *fpga;		/* the capture FPGA's SPI device */
	struct tty_driver *driver;
	struct uno_tty_port *ports;
	bool registered;		/* the driver reached tty_register_driver() */
	unsigned int n_devs;		/* ttys registered with tty_register_device() */
};

/* ---- the tap: records to the tty of their channel ----------------------- */

static void uno_tty_event(void *ctx, const struct uno_event *ev)
{
	struct uno_tty *u = ctx;
	struct uno_tty_port *p;
	unsigned long flags;
	bool live;

	if (!ev->len || ev->channel >= UNO_TTY_PORTS)
		return;
	p = &u->ports[ev->channel];
	/* The port's lock is what tty_insert_flip_string() expects its caller to hold, and it makes
	 * the check of `tty` and the delivery one step: a close cannot clear the pointer between them.
	 * The push is queued, so the lock is not held across the wake-up. */
	spin_lock_irqsave(&p->port.lock, flags);
	live = p->port.tty != NULL;
	if (live)
		tty_insert_flip_string(&p->port, ev->data, ev->len);
	spin_unlock_irqrestore(&p->port.lock, flags);
	if (live)
		tty_flip_buffer_push(&p->port);
}

/* ---- tty operations ----------------------------------------------------- */

static int uno_tty_install(struct tty_driver *driver, struct tty_struct *tty)
{
	struct uno_tty *u = driver->driver_state;
	struct uno_tty_port *p;

	if (tty->index < 0 || tty->index >= UNO_TTY_PORTS)
		return -ENODEV;
	p = &u->ports[tty->index];
	tty->driver_data = p;
	return tty_port_install(&p->port, driver, tty);
}

static int uno_tty_open(struct tty_struct *tty, struct file *file)
{
	struct uno_tty_port *p = tty->driver_data;

	return tty_port_open(&p->port, tty, file);
}

static void uno_tty_close(struct tty_struct *tty, struct file *file)
{
	struct uno_tty_port *p = tty->driver_data;

	tty_port_close(&p->port, tty, file);
}

static void uno_tty_hangup(struct tty_struct *tty)
{
	struct uno_tty_port *p = tty->driver_data;

	tty_port_hangup(&p->port);
}

UNO_TTY_WRITE(uno_tty_write)
{
	struct uno_tty_port *p = tty->driver_data;
	size_t i, len = min_t(size_t, count, INT_MAX);	/* the tty layer asks for at most INT_MAX; 6.18's count is size_t */
	int ret;

	for (i = 0; i < len; i += UNO_TTY_CHUNK) {
		unsigned int n = min_t(size_t, len - i, UNO_TTY_CHUNK);

		ret = uno_capture_uart_send(p->u->fpga, p->idx, buf + i, n);
		if (ret)		/* what went out is out; report the failure of the rest */
			return i ? (int)i : ret;
	}
	return (int)len;
}

static unsigned int uno_tty_write_room(struct tty_struct *tty)
{
	return UNO_TTY_CHUNK;
}

static const struct tty_operations uno_tty_ops = {
	.install = uno_tty_install,
	.open = uno_tty_open,
	.close = uno_tty_close,
	.hangup = uno_tty_hangup,
	.write = uno_tty_write,
	.write_room = uno_tty_write_room,
};

/* ---- probe / remove ----------------------------------------------------- */

static void uno_tty_free(struct uno_tty *u)
{
	int i;

	/* A tty that is still open would otherwise keep pointing at ports freed with this device:
	 * hang each one up first, so its holders see EOF and the port is quiet before it goes. */
	for (i = 0; u->ports && i < UNO_TTY_PORTS; i++)
		tty_port_tty_hangup(&u->ports[i].port, false);
	if (u->driver) {
		while (u->n_devs)	/* only the ttys that were registered */
			tty_unregister_device(u->driver, --u->n_devs);
		if (u->registered)
			tty_unregister_driver(u->driver);
		tty_driver_kref_put(u->driver);
		u->driver = NULL;
	}
	for (i = 0; u->ports && i < UNO_TTY_PORTS; i++) {
		/* every tty is gone, and the tap with it: no reader is on its way in any more */
		tty_port_set_active(&u->ports[i].port, false);
		tty_port_destroy(&u->ports[i].port);
		u->ports[i].idx = 0;
	}
}

static int uno_tty_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct uno_tty *u;
	struct uno_tap tap = { .event = uno_tty_event };
	int i, ret;

	u = devm_kzalloc(dev, sizeof(*u), GFP_KERNEL);
	if (!u)
		return -ENOMEM;
	u->ports = devm_kcalloc(dev, UNO_TTY_PORTS, sizeof(*u->ports), GFP_KERNEL);
	if (!u->ports)
		return -ENOMEM;
	u->fpga = dev->parent;		/* uno_capture registers this device below its SPI device */
	platform_set_drvdata(pdev, u);

	u->driver = tty_alloc_driver(UNO_TTY_PORTS,
				     TTY_DRIVER_REAL_RAW | TTY_DRIVER_DYNAMIC_DEV);
	if (IS_ERR(u->driver))
		return PTR_ERR(u->driver);
	u->driver->driver_name = "uno_tty";
	u->driver->name = "ttyUNO";
	u->driver->major = 0;
	u->driver->owner = THIS_MODULE;		/* an open tty keeps this module loaded */
	u->driver->type = TTY_DRIVER_TYPE_SERIAL;
	u->driver->subtype = SERIAL_TYPE_NORMAL;
	u->driver->init_termios = tty_std_termios;
	u->driver->init_termios.c_cflag = B115200 | CS8 | CREAD | CLOCAL;
	u->driver->driver_state = u;
	tty_set_operations(u->driver, &uno_tty_ops);

	for (i = 0; i < UNO_TTY_PORTS; i++) {
		tty_port_init(&u->ports[i].port);
		u->ports[i].u = u;
		u->ports[i].idx = i;
	}
	ret = tty_register_driver(u->driver);
	if (ret)
		goto err;
	u->registered = true;
	for (i = 0; i < UNO_TTY_PORTS; i++) {
		struct device *ttydev = tty_register_device(u->driver, i, dev);

		if (IS_ERR(ttydev)) {
			ret = PTR_ERR(ttydev);
			goto err;
		}
		u->n_devs++;
	}
	/* last: from here records arrive, and every tty they could go to exists */
	tap.ctx = u;
	ret = uno_capture_tap(u->fpga, UNO_SRC_UART, &tap);
	if (ret)
		goto err;
	dev_info(dev, "%d UART channels as ttyUNO0-7\n", UNO_TTY_PORTS);
	return 0;

err:
	uno_tty_free(u);
	return ret;
}

static void uno_tty_unbind(struct platform_device *pdev)
{
	struct uno_tty *u = platform_get_drvdata(pdev);

	/* first: once this returns no record is on its way to a tty */
	uno_capture_tap(u->fpga, UNO_SRC_UART, NULL);
	uno_tty_free(u);
}

/* A platform driver's remove callback returned int until Linux 6.11 (uno_compat.h). */
UNO_PLATFORM_REMOVE(uno_tty_remove)
{
	uno_tty_unbind(pdev);
	UNO_REMOVE_RETURN
}

static struct platform_driver uno_tty_driver = {
	.driver = {
		.name = "uno-tty",
	},
	.probe = uno_tty_probe,
	.remove = uno_tty_remove,
};
module_platform_driver(uno_tty_driver);

MODULE_ALIAS("platform:uno-tty");
MODULE_DESCRIPTION("UNO capture board: the eight UARTs as tty devices");
MODULE_LICENSE("GPL");
