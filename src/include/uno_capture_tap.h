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

/* CAN: bit rate in Hz (0 = off), which of the ten channels are received, and which of those only
 * listen (drive nothing: no acknowledge, no frame). */
int uno_capture_can(struct device *dev, u32 bit_hz, u32 mask, u32 listen);

/* Send one classic CAN data frame on a channel and wait for it: 0 when another node acknowledged
 * it, -ECOMM when none did after the FPGA's retries (or the channel is off or listen-only),
 * -ETIMEDOUT when the bus never let it out. Sleeps; one frame at a time for the whole board. */
int uno_capture_can_send(struct device *dev, u8 channel, u32 id, bool ext, const u8 *data, u8 len);

#endif
