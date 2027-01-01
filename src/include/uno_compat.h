/* SPDX-License-Identifier: GPL-2.0 */
/*
 * The kernel interfaces this module set spans: the C8550 BSP's 5.15 and a current mainline.
 *
 * The modules are built out of tree for both, so the version checks live here rather than in each
 * driver, where they read as kernel history beside the hardware they describe. A driver says what
 * its teardown does; this header says what shape the callback has this kernel.
 *
 * The user-space harnesses that compile these files unmodified (cosim/, cosim/gmsl/) provide
 * LINUX_VERSION_CODE in their shims, so <linux/version.h> is only pulled in for a kernel build.
 */
#ifndef UNO_COMPAT_H
#define UNO_COMPAT_H

#ifndef LINUX_VERSION_CODE
#include <linux/version.h>
#endif

/* A platform driver's remove callback returned int until Linux 6.11 and void after. */
#if LINUX_VERSION_CODE < KERNEL_VERSION(6, 11, 0)
#define UNO_PLATFORM_REMOVE(fn)		static int fn(struct platform_device *pdev)
#define UNO_SPI_REMOVE(fn)		static int fn(struct spi_device *spi)
#define UNO_REMOVE_RETURN		return 0;
#else
#define UNO_PLATFORM_REMOVE(fn)		static void fn(struct platform_device *pdev)
#define UNO_SPI_REMOVE(fn)		static void fn(struct spi_device *spi)
#define UNO_REMOVE_RETURN
#endif

/* An I2C driver's remove callback returned int until Linux 6.1 and void after. */
#if LINUX_VERSION_CODE < KERNEL_VERSION(6, 1, 0)
#define UNO_I2C_REMOVE(fn)		static int fn(struct i2c_client *client)
#define UNO_I2C_REMOVE_RETURN		return 0;
#else
#define UNO_I2C_REMOVE(fn)		static void fn(struct i2c_client *client)
#define UNO_I2C_REMOVE_RETURN
#endif

/* i2c_driver.probe() took the i2c_device_id as well until Linux 6.3 and only the client after.
 * UNO_I2C_PROBE() supplies the compatibility callback; UNO_I2C_PROBE_FN() names the one the
 * struct i2c_driver should point at. */
#if LINUX_VERSION_CODE < KERNEL_VERSION(6, 3, 0)
#define UNO_I2C_PROBE(fn) \
	static int fn##_id(struct i2c_client *client, const struct i2c_device_id *id) \
	{ return fn(client); }
#define UNO_I2C_PROBE_FN(fn)		fn##_id
#else
#define UNO_I2C_PROBE(fn)
#define UNO_I2C_PROBE_FN(fn)		fn
#endif

/* tty_operations.write() returned int and took an int count until Linux 6.18; it returns ssize_t
 * and takes size_t after. */
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 18, 0)
#define UNO_TTY_WRITE(fn)	static ssize_t fn(struct tty_struct *tty, const u8 *buf, size_t count)
#else
#define UNO_TTY_WRITE(fn)	static int fn(struct tty_struct *tty, const u8 *buf, int count)
#endif

/* gpio_chip.set() returned void until Linux 6.18 and returns int after. */
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 18, 0)
#define UNO_GPIO_SET(fn)	static int fn(struct gpio_chip *gc, unsigned int offset, int value)
#define UNO_GPIO_SET_RETURN	return 0;
#else
#define UNO_GPIO_SET(fn)	static void fn(struct gpio_chip *gc, unsigned int offset, int value)
#define UNO_GPIO_SET_RETURN
#endif

/* netif_rx() accepts a call from any context from Linux 5.18; before that a threaded caller used
 * netif_rx_ni(). uno_can delivers from its tap thread. */
#if LINUX_VERSION_CODE < KERNEL_VERSION(5, 18, 0)
#define uno_netif_rx(skb)		netif_rx_ni(skb)
#else
#define uno_netif_rx(skb)		netif_rx(skb)
#endif

/* hex_to_bin() is declared in <linux/hex.h>, which <linux/kernel.h> includes from Linux 6.18 to
 * 6.18's successor; Linux 7.0 dropped the include, so a driver that uses it asks for the header. */
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 18, 0)
#include <linux/hex.h>
#endif

/* can_change_mtu() was removed in Linux 7.0. The CAN core now sets min_mtu and max_mtu from the
 * control mode (can_setup(), can_set_default_mtu()) and the network core checks the new MTU
 * against them, so a classic-CAN device leaves ndo_change_mtu unset there. */
#if LINUX_VERSION_CODE >= KERNEL_VERSION(7, 0, 0)
#define UNO_CAN_CHANGE_MTU	NULL
#else
#define UNO_CAN_CHANGE_MTU	can_change_mtu
#endif

#endif /* UNO_COMPAT_H */
