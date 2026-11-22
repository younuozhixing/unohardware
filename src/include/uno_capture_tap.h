/* SPDX-License-Identifier: GPL-2.0 */
/*
 * UNO capture board: what uno_capture offers to other kernel drivers. A driver that wants one
 * source's records as something more useful than bytes on /dev/uno_captureN (uno_can: CAN frames
 * as SocketCAN interfaces) registers a tap. The records still go to the character device.
 *
 * `dev` is the capture FPGA's SPI device. uno_capture creates a platform device "uno-can" below
 * it, so a driver bound to that finds it as its parent.
 */
#ifndef UNO_CAPTURE_TAP_H
#define UNO_CAPTURE_TAP_H

#include "uno_capture.h"

struct device;

struct uno_tap {
	/* called for every valid record of the source, from the interrupt thread: may sleep */
	void (*event)(void *ctx, const struct uno_event *ev);
	void *ctx;
};

/* One tap per source. NULL removes it; once that returns the callback is not running. */
int uno_capture_tap(struct device *dev, u8 source, const struct uno_tap *tap);

/* CAN reception: bit rate in Hz (0 = off) and which of the ten channels are received. */
int uno_capture_can(struct device *dev, u32 bit_hz, u32 mask);

#endif
