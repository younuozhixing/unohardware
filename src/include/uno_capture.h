/* SPDX-License-Identifier: GPL-2.0 WITH Linux-syscall-note */
/*
 * UNO capture board: register map of the FPGA, its SPI protocol and the event
 * record format. This file is the contract between the Linux driver and the
 * FPGA logic in rtl/, whose constants are generated from it.
 *
 * SPI mode 0, most significant bit first, chip select low for one command:
 *   write a register   [UNO_SPI_WRITE | addr 11:8] [addr 7:0] [data 31:24] ... [data 7:0]
 *   read a register    [addr 11:8] [addr 7:0] [dummy]   then 4 bytes, data 31:24 first
 *   read records       [UNO_SPI_EVENTS] [dummy]         then 80 bytes per record, for as
 *                      long as chip select stays low; an empty queue returns zeros
 * HOST_IRQ_N is low while an enabled interrupt is pending.
 */
#ifndef UNO_CAPTURE_H
#define UNO_CAPTURE_H

#include <linux/types.h>

#define UNO_SPI_WRITE		0x80
#define UNO_SPI_EVENTS		0x40
#define UNO_SPI_MAX_HZ		5000000		/* the FPGA samples SCLK with its 25 MHz clock: a fifth of it */

#define UNO_REG_ID		0x000		/* reads UNO_ID_MAGIC */
#define UNO_ID_MAGIC		0x554e4f43	/* "UNOC" */
#define UNO_REG_VERSION		0x004		/* major << 16 | minor */
#define UNO_VERSION_MAJOR	1
#define UNO_REG_IRQ_STATUS	0x010		/* write 1 to clear */
#define UNO_REG_IRQ_ENABLE	0x014
#define UNO_IRQ_EVENT		0x1		/* new records in the queue */
#define UNO_IRQ_FAULT		0x2		/* a UNO_REG_STATUS bit changed */
#define UNO_REG_TIME_LO		0x020		/* nanosecond counter; reading LO latches HI */
#define UNO_REG_TIME_HI		0x024

#define UNO_REG_CTRL		0x030
#define UNO_CTRL_SENS_EN	0x1		/* +5V_SENS switch on (SENS_EN) */
#define UNO_CTRL_CAN_STB_A	0x2		/* 1 = CAN 0-5 transceivers in standby */
#define UNO_CTRL_CAN_STB_B	0x4		/* 1 = CAN 6-9 transceivers in standby */
#define UNO_CTRL_CAM_RUN	0x8		/* 1 = CAM_RST_N released (high) */
#define UNO_REG_STATUS		0x034
#define UNO_STATUS_SENS_FAULT	0x1		/* SENS_FAULT_N asserted */
#define UNO_STATUS_ADAPTER	0x2		/* adapter card present (ADP_PRSNT_N low) */
#define UNO_STATUS_PPS_LOCK	0x4		/* a PPS edge arrived within 1.5 s (presence, not discipline) */

#define UNO_REG_FSYNC_PERIOD	0x038		/* ns between camera frame-sync pulses on CAM_FSYNC; 0 = off */

#define UNO_REG_GPIO_IN		0x040		/* GPIO0-7 pin levels */
#define UNO_REG_GPIO_OUT	0x044
#define UNO_REG_GPIO_OE		0x048		/* 1 = output */
#define UNO_NUM_GPIO		8

#define UNO_REG_I2C(n)		(0x050 + 4 * (n))	/* camera I2C bus 0 and 1, bit-banged; bus 2 is the
							 * on-board sensor bus (IMU0_AUX_*, U21 and U22) */
#define UNO_I2C_SCL_OUT		0x001		/* 1 = released, 0 = driven low */
#define UNO_I2C_SDA_OUT		0x002
#define UNO_I2C_SCL_IN		0x100
#define UNO_I2C_SDA_IN		0x200
#define UNO_NUM_I2C		3

/* Ultrasonic triggers. The FPGA pulses TRIG on the enabled channels every UNO_REG_US_PERIOD ns,
 * so the echoes arrive as UNO_SRC_ULTRASONIC records without the host doing anything per sample.
 * The record's id is the echo width in ns, which is the round trip the sensor measured. */
#define UNO_REG_US_PERIOD	0x060		/* ns between trigger bursts; 0 = off */
#define UNO_REG_US_MASK		0x064		/* bit n = channel n is triggered; reset all twelve */
#define UNO_REG_US_WIDTH	0x068		/* ns the trigger stays high; reset 10000 */

/* Receive: records wait in a queue in the FPGA until the host reads them with UNO_SPI_EVENTS. */
#define UNO_REG_EVT_LEVEL	0x100		/* records waiting (read only) */
#define UNO_EVT_QUEUE		256		/* the most records the FPGA holds */
#define UNO_REG_EVT_CTRL	0x114		/* 1 = capture running */
#define UNO_REG_EVT_DROPPED	0x118		/* records lost because the queue was full */

/* Transmit: one record at a time, and only to a UART: source UNO_SRC_UART, channel 0-7, 1 to 64
 * bytes at 115200 8N1. UNO_REG_TX_GO reads 1 until the last stop bit is out. On channels 4-7 the
 * RS-485 driver is enabled for exactly that long. Anything else written here is ignored: there is
 * no CAN transmitter. */
#define UNO_REG_TX_HDR		0x200		/* source | channel << 8 | len << 16 */
#define UNO_REG_TX_ID		0x204		/* kept, not used by a UART record */
#define UNO_REG_TX_DATA		0x210		/* 16 words, 64 bytes */
#define UNO_REG_TX_GO		0x250		/* write 1 to send; reads 1 while busy */

/* CAN receive. The FPGA receives classic frames on the channels UNO_REG_CAN_MASK enables and
 * queues them as UNO_SRC_CAN records; it does not transmit and does not do CAN FD. */
#define UNO_REG_CAN_MASK	0x070		/* bit n = channel n is received; reset all ten */
#define UNO_REG_CAN_TIMING	0x074		/* bit 31 = enable, bits 15:0 clocks per bit; reset off */

/* Sensor SPI. The FPGA is the SPI master on the on-board IMU (port 0) and the J3 IMU (port 1),
 * so one transfer is described in registers rather than bit-banged from the host. A read transfer
 * of len bytes becomes an UNO_SRC_IMU record; UNO_REG_IMU_POLL repeats the last transfer. */
#define UNO_REG_IMU_CTRL	0x080		/* [0] start (reads 1 while busy), [1] write,
						 * [9:8] port, [22:16] len (1..64); reading [2:1] gives
						 * per-port completion */
#define UNO_REG_IMU_ADDR	0x084		/* first byte sent, as the sensor wants it */
#define UNO_REG_IMU_TX		0x0a0		/* 16 words of MOSI data: 0x0a0-0x0dc */
#define UNO_REG_IMU_POLL	0x120		/* ns between automatic repeats; 0 = one shot */
#define UNO_REG_IMU_RX		0x140		/* 16 words of MISO data from the last transfer: 0x140-0x17c */
#define UNO_IMU_PORTS		2

/* Record sources */
#define UNO_SRC_UART		1		/* channel 0-7; data = received bytes */
#define UNO_NUM_UART		8		/* 0-3 RS-232, 4-7 RS-485 half duplex */
#define UNO_SRC_CAN		2		/* channel 0-9; id = CAN id, data = payload */
#define UNO_SRC_ULTRASONIC	3		/* channel 0-11; id = echo time in ns */
#define UNO_SRC_IMU		4		/* channel 0-1; data = raw sample */
#define UNO_SRC_GPIO		5		/* id = pin levels after the edge */
#define UNO_SRC_FRAME		6		/* channel 0-11; frame start, id = frame number */
#define UNO_FRAME_SYNC		255		/* channel of the record for a frame-sync pulse: all cameras expose now */
#define UNO_NUM_CAMERAS		12		/* 12-camera card: CSI-2 port p, virtual channel v is camera 4p + v */

#define UNO_FLAG_CAN_EXT	0x01		/* 29-bit identifier */
#define UNO_FLAG_CAN_FD		0x02
#define UNO_FLAG_CAN_BRS	0x04
#define UNO_FLAG_ERROR		0x80		/* framing, CRC or timeout error on this channel */

#define UNO_DATA_MAX		64

/* One record, 80 bytes. read() and write() on /dev/uno_captureN move whole records. */
struct uno_event {
	__u64 timestamp_ns;	/* FPGA time counter when the event completed */
	__u8 source;		/* UNO_SRC_* */
	__u8 channel;
	__u8 len;		/* valid bytes in data[] */
	__u8 flags;		/* UNO_FLAG_* */
	__u32 id;
	__u8 data[UNO_DATA_MAX];
};

#endif
