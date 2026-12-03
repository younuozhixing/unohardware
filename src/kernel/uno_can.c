// SPDX-License-Identifier: GPL-2.0
/*
 * UNO capture board: the ten CAN channels as SocketCAN interfaces.
 *
 * The capture FPGA receives classic CAN frames and queues them as records; uno_capture reads
 * them. This driver takes its share of those records (uno_capture_tap.h) and hands each frame to
 * the network stack on the interface of its channel, so candump, cantools and python-can work
 * without knowing the board:
 *
 *   ip link set unocan0 up type can bitrate 500000
 *   candump -H unocan0
 *
 * What the hardware sets:
 *   - Classic CAN data frames, sent and received. A CAN FD frame on the bus is an error record,
 *     counted in rx_errors; a remote frame cannot be sent and is dropped.
 *   - One frame at a time for the whole board: a frame is handed to the FPGA over SPI and the
 *     driver waits for it, so ten busy channels share a few hundred frames a second.
 *   - The FPGA tries a frame sixteen times and then gives it up; it sends no error frames and
 *     keeps no error counters, so an interface never goes error-passive or bus-off. A frame that
 *     no node acknowledged is counted in tx_errors and tx_aborted_errors.
 *   - `listen-only on` makes a channel drive nothing at all, not even an acknowledge.
 *   - One bit rate for all ten channels: the FPGA has one divider. The first interface brought
 *     up sets it; another rate is refused with -EBUSY until all are down.
 *   - A remote frame arrives as a data frame of length 0: the record has no flag for it.
 *   - Each frame's hardware timestamp is the FPGA's nanosecond counter when the frame ended,
 *     the same clock as the camera frame-sync records. It is not the system's time.
 *
 * The records still reach /dev/uno_captureN. The can_bit_hz and can_mask attributes of
 * uno_capture write the same two registers this driver does: use one or the other.
 *
 * This driver has not run on hardware.
 */
#include <linux/can.h>
#include <linux/can/dev.h>
#include <linux/can/skb.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/netdevice.h>
#include <linux/platform_device.h>
#include <linux/skbuff.h>
#include <linux/version.h>
#include <linux/workqueue.h>

#include "uno_capture_tap.h"

#define UNO_CAN_CHANNELS	10
#define UNO_CAN_CLK_HZ		25000000	/* the FPGA's clock: whole clocks per bit */

/* rates the 25 MHz clock divides into exactly, with at least eight clocks per bit */
static const u32 uno_can_rates[] = {
	10000, 20000, 50000, 100000, 125000, 250000, 500000, 1000000,
};

struct uno_can;

struct uno_can_port {
	struct can_priv can;	/* must be first */
	struct uno_can *bus;
	struct net_device *ndev;
	struct work_struct tx_work;	/* a frame goes out over SPI, which sleeps */
	struct can_frame tx;		/* the one frame the stopped queue is waiting on */
	u8 channel;
};

struct uno_can {
	struct device *fpga;	/* the capture FPGA's SPI device */
	struct net_device *ndev[UNO_CAN_CHANNELS];
	struct mutex lock;	/* open_mask and rate, and the two registers behind them */
	u32 open_mask;		/* channels whose interface is up */
	u32 listen_mask;	/* those of them that only listen */
	u32 rate;		/* the bit rate they share */
};

static int uno_can_open(struct net_device *ndev)
{
	struct uno_can_port *port = netdev_priv(ndev);
	struct uno_can *bus = port->bus;
	u32 rate = port->can.bittiming.bitrate;
	u32 bit = BIT(port->channel);
	u32 listen;
	int ret;

	ret = open_candev(ndev);
	if (ret)
		return ret;
	mutex_lock(&bus->lock);
	listen = port->can.ctrlmode & CAN_CTRLMODE_LISTENONLY ? bus->listen_mask | bit :
								 bus->listen_mask & ~bit;
	if (bus->open_mask && bus->rate != rate)
		ret = -EBUSY;
	else
		ret = uno_capture_can(bus->fpga, rate, bus->open_mask | bit, listen);
	if (!ret) {
		bus->rate = rate;
		bus->open_mask |= bit;
		bus->listen_mask = listen;
	}
	mutex_unlock(&bus->lock);
	if (ret) {
		netdev_err(ndev, "bit rate %u refused: %d (the ten channels share one rate)\n",
			   rate, ret);
		close_candev(ndev);
		return ret;
	}
	port->can.state = CAN_STATE_ERROR_ACTIVE;
	netif_start_queue(ndev);
	return 0;
}

static int uno_can_stop(struct net_device *ndev)
{
	struct uno_can_port *port = netdev_priv(ndev);
	struct uno_can *bus = port->bus;

	netif_stop_queue(ndev);
	cancel_work_sync(&port->tx_work);	/* a frame not yet handed over is not sent */
	mutex_lock(&bus->lock);
	bus->open_mask &= ~BIT(port->channel);
	bus->listen_mask &= ~BIT(port->channel);
	uno_capture_can(bus->fpga, bus->open_mask ? bus->rate : 0, bus->open_mask, bus->listen_mask);
	mutex_unlock(&bus->lock);
	close_candev(ndev);
	port->can.state = CAN_STATE_STOPPED;
	return 0;
}

/* The frame the queue stopped for: hand it to the FPGA, wait for it, count it, and let the next
 * one in. */
static void uno_can_tx_work(struct work_struct *work)
{
	struct uno_can_port *port = container_of(work, struct uno_can_port, tx_work);
	struct net_device *ndev = port->ndev;
	const struct can_frame *cf = &port->tx;
	bool ext = cf->can_id & CAN_EFF_FLAG;
	int ret;

	ret = uno_capture_can_send(port->bus->fpga, port->channel,
				   cf->can_id & (ext ? CAN_EFF_MASK : CAN_SFF_MASK), ext, cf->data, cf->len);
	if (ret) {
		ndev->stats.tx_errors++;
		if (ret == -ECOMM)		/* nobody acknowledged it */
			ndev->stats.tx_aborted_errors++;
	} else {
		ndev->stats.tx_packets++;
		ndev->stats.tx_bytes += cf->len;
	}
	netif_wake_queue(ndev);
}

static netdev_tx_t uno_can_xmit(struct sk_buff *skb, struct net_device *ndev)
{
	struct uno_can_port *port = netdev_priv(ndev);
	const struct can_frame *cf = (struct can_frame *)skb->data;

	if (can_dropped_invalid_skb(ndev, skb))
		return NETDEV_TX_OK;
	/* what cannot be sent is counted, not pretended: a listening channel drives nothing, and
	 * the FPGA sends data frames only */
	if ((port->can.ctrlmode & CAN_CTRLMODE_LISTENONLY) || (cf->can_id & CAN_RTR_FLAG) ||
	    cf->len > CAN_MAX_DLEN) {
		ndev->stats.tx_dropped++;
		kfree_skb(skb);
		return NETDEV_TX_OK;
	}
	netif_stop_queue(ndev);		/* one frame at a time: the work wakes the queue */
	port->tx = *cf;
	consume_skb(skb);
	schedule_work(&port->tx_work);
	return NETDEV_TX_OK;
}

static const struct net_device_ops uno_can_netdev_ops = {
	.ndo_open = uno_can_open,
	.ndo_stop = uno_can_stop,
	.ndo_start_xmit = uno_can_xmit,
	.ndo_change_mtu = can_change_mtu,
};

/* One CAN record from the FPGA, called by uno_capture from its interrupt thread. */
static void uno_can_rx(void *ctx, const struct uno_event *ev)
{
	struct uno_can *bus = ctx;
	struct net_device *ndev;
	struct can_frame *cf;
	struct sk_buff *skb;

	if (ev->channel >= UNO_CAN_CHANNELS)
		return;
	ndev = bus->ndev[ev->channel];
	if (!ndev || !netif_running(ndev))
		return;
	if (ev->flags & UNO_FLAG_CAN_TX)
		return;		/* this interface's own frame: counted when it was sent */
	if (ev->flags & (UNO_FLAG_ERROR | UNO_FLAG_CAN_FD)) {
		ndev->stats.rx_errors++;
		return;
	}
	skb = alloc_can_skb(ndev, &cf);
	if (!skb) {
		ndev->stats.rx_dropped++;
		return;
	}
	if (ev->flags & UNO_FLAG_CAN_EXT)
		cf->can_id = (ev->id & CAN_EFF_MASK) | CAN_EFF_FLAG;
	else
		cf->can_id = ev->id & CAN_SFF_MASK;
	cf->len = min_t(u8, ev->len, CAN_MAX_DLEN);
	memcpy(cf->data, ev->data, cf->len);
	skb_hwtstamps(skb)->hwtstamp = ns_to_ktime(ev->timestamp_ns);
	ndev->stats.rx_packets++;
	ndev->stats.rx_bytes += cf->len;
#if LINUX_VERSION_CODE < KERNEL_VERSION(5, 18, 0)
	netif_rx_ni(skb);	/* thread context; from 5.18 netif_rx() works from any */
#else
	netif_rx(skb);
#endif
}

static void uno_can_free(struct uno_can *bus)
{
	int i;

	for (i = 0; i < UNO_CAN_CHANNELS; i++) {
		if (!bus->ndev[i])
			continue;
		unregister_candev(bus->ndev[i]);
		free_candev(bus->ndev[i]);
		bus->ndev[i] = NULL;
	}
}

static int uno_can_probe(struct platform_device *pdev)
{
	struct uno_tap tap = { .event = uno_can_rx };
	struct device *dev = &pdev->dev;
	struct uno_can *bus;
	int i, ret;

	if (!dev->parent)
		return -ENODEV;
	bus = devm_kzalloc(dev, sizeof(*bus), GFP_KERNEL);
	if (!bus)
		return -ENOMEM;
	bus->fpga = dev->parent;
	mutex_init(&bus->lock);
	platform_set_drvdata(pdev, bus);

	for (i = 0; i < UNO_CAN_CHANNELS; i++) {
		struct net_device *ndev = alloc_candev(sizeof(struct uno_can_port), 0);
		struct uno_can_port *port;

		if (!ndev) {
			ret = -ENOMEM;
			goto err;
		}
		port = netdev_priv(ndev);
		port->bus = bus;
		port->channel = i;
		port->can.clock.freq = UNO_CAN_CLK_HZ;
		port->can.bitrate_const = uno_can_rates;
		port->can.bitrate_const_cnt = ARRAY_SIZE(uno_can_rates);
		port->ndev = ndev;
		INIT_WORK(&port->tx_work, uno_can_tx_work);
		/* `listen-only on` is the one mode there is to choose: the channel then drives nothing */
		port->can.ctrlmode_supported = CAN_CTRLMODE_LISTENONLY;
		ndev->netdev_ops = &uno_can_netdev_ops;
		ndev->dev_port = i;		/* the board's channel, whatever the name */
		strscpy(ndev->name, "unocan%d", sizeof(ndev->name));
		SET_NETDEV_DEV(ndev, dev);
		ret = register_candev(ndev);
		if (ret) {
			free_candev(ndev);
			goto err;
		}
		bus->ndev[i] = ndev;
	}
	/* last: from here records arrive, and every interface they could go to exists */
	tap.ctx = bus;
	ret = uno_capture_tap(bus->fpga, UNO_SRC_CAN, &tap);
	if (ret)
		goto err;
	dev_info(dev, "%d CAN channels, classic CAN\n", UNO_CAN_CHANNELS);
	return 0;

err:
	uno_can_free(bus);
	return ret;
}

static void uno_can_unbind(struct platform_device *pdev)
{
	struct uno_can *bus = platform_get_drvdata(pdev);

	/* first: once this returns no record is on its way to an interface */
	uno_capture_tap(bus->fpga, UNO_SRC_CAN, NULL);
	uno_can_free(bus);
}

/* A platform driver's remove callback returned int until Linux 6.11. */
#if LINUX_VERSION_CODE < KERNEL_VERSION(6, 11, 0)
static int uno_can_remove(struct platform_device *pdev)
{
	uno_can_unbind(pdev);
	return 0;
}
#else
#define uno_can_remove uno_can_unbind
#endif

static struct platform_driver uno_can_driver = {
	.driver = {
		.name = "uno-can",
	},
	.probe = uno_can_probe,
	.remove = uno_can_remove,
};
module_platform_driver(uno_can_driver);

MODULE_ALIAS("platform:uno-can");
MODULE_DESCRIPTION("UNO capture board: CAN channels as SocketCAN interfaces (classic CAN)");
MODULE_LICENSE("GPL");
