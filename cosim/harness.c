// SPDX-License-Identifier: GPL-2.0
/*
 * Run the Linux driver against the FPGA logic.
 *
 * src/kernel/uno_capture.c is compiled as it is, against cosim/shim (a user-space stand-in for the
 * kernel interfaces it uses), and its SPI transfers go to the pins of rtl/uno_top.v in a simulator
 * (cosim/uno_cosim_tb.v). This file is both halves of what surrounds a driver: the "kernel" below
 * it (SPI, the interrupt, time, I2C bit-banging on the driver's own callbacks) and the "user"
 * above it (probe, open, read, sysfs, GPIO, unbind).
 *
 * What a pass means: the driver and the logic agree on every register, the SPI framing, the
 * interrupt, the record layout and each sensor path, with the driver's real code doing the talking.
 * What it does not mean: nothing here runs on silicon, and with one thread there are no races.
 */
#include <fcntl.h>
#include "kshim.h"
#include "uno_capture.h"

extern struct spi_driver *cosim_driver;
unsigned long jiffies;

static FILE *cmd, *rsp;
static int checks, failures;
static struct miscdevice *misc;
static struct gpio_chip *gpio;
static irqreturn_t (*irq_fn)(int, void *);
static void *irq_data;
static int irq_off, irq_runs;
static int force_irq_low;		/* the line reads low with no status behind it: a spurious interrupt */
static struct work_struct *works[8];	/* scheduled work, run in order by the pump */
static int n_works;
static struct delayed_work *dworks[8];	/* scheduled delayed work, run when due */
static int n_dworks;
static int n_spi;			/* SPI transfers so far */
static int fpga_dead;			/* the model's FPGA never configures: nothing to simulate */
static int no_fpga;			/* nothing answers on SPI: MISO reads high, as on an unconfigured part */
static int no_done_gpio;		/* the device tree names no done-gpios */
static struct i2c_adapter *adapters[4];
static int n_adapters, n_clients;
static char last_log[256];
static unsigned long spi_transfers;

/* ---- the child drivers' side: their platform devices, interfaces and frames, and ttys ---- */
static struct platform_driver *platform_drivers[4];
static int n_platform_drivers;
struct tty_driver *cosim_tty_driver;
struct ktermios tty_std_termios;
static struct platform_device *can_pdev;
static int can_bound;
static struct net_device *netdevs[16];
static int n_netdevs, n_names;
static struct sk_buff *rxq[32];
static int n_rx;

int cosim_platform_register(struct platform_driver *d)
{
	platform_drivers[n_platform_drivers++] = d;
	return 0;
}

struct platform_device *platform_device_register_data(struct device *parent, const char *name, int id,
						       const void *data, size_t size)
{
	struct platform_device *p = calloc(1, sizeof(*p));
	int i;

	p->dev.parent = parent;
	p->name = name;
	for (i = 0; i < n_platform_drivers; i++)	/* the kernel matches by name */
		if (!strcmp(name, platform_drivers[i]->driver.name)) {
			p->driver = platform_drivers[i];
			p->driver->probe(p);
		}
	if (p->driver && !strcmp(name, "uno-can"))
		can_bound = 1;
	if (!strcmp(name, "uno-can"))
		can_pdev = p;
	return p;
}

void platform_device_unregister(struct platform_device *pdev)
{
	if (pdev && pdev->driver)
		pdev->driver->remove(pdev);
	if (pdev == can_pdev)
		can_bound = 0;
}

int register_candev(struct net_device *n)
{
	char name[sizeof(n->name)];

	snprintf(name, sizeof(name), n->name, n_names++);	/* "unocan%d": the next free number */
	strcpy(n->name, name);
	netdevs[n_netdevs++] = n;
	return 0;
}

static int can_up(struct net_device *n)
{
	int ret;

	n->running = 1;
	ret = n->netdev_ops->ndo_open(n);
	if (ret)
		n->running = 0;
	return ret;
}

static void can_down(struct net_device *n)
{
	n->running = 0;
	n->netdev_ops->ndo_stop(n);
}

void unregister_candev(struct net_device *n)
{
	int i;

	if (n->running)
		can_down(n);
	for (i = 0; i < n_netdevs; i++)
		if (netdevs[i] == n)
			netdevs[i] = netdevs[--n_netdevs];
}

int can_change_mtu(struct net_device *n, int mtu)
{
	return -EINVAL;
}

int netif_rx(struct sk_buff *skb)
{
	if (n_rx < (int)ARRAY_SIZE(rxq))
		rxq[n_rx++] = skb;
	return 0;
}

static struct sk_buff *rx_on(struct net_device *n, int nth)
{
	int i;

	for (i = 0; i < n_rx; i++)
		if (rxq[i]->dev == n && !nth--)
			return rxq[i];
	return NULL;
}

#define CHECK(ok, ...) do { checks++; if (!(ok)) { failures++; printf("FAIL: "); \
	printf(__VA_ARGS__); printf("\n"); } } while (0)

/* ---- the pipe to the simulator ---- */
static void reply(char *line, size_t n)
{
	if (!fgets(line, n, rsp)) {
		printf("FAILED: the simulator went away\n");
		exit(2);
	}
}

static void sim(const char *bytes, size_t n)
{
	char line[32];

	fwrite(bytes, 1, n, cmd);
	fflush(cmd);
	reply(line, sizeof(line));
}

/* the last register writes the driver made, oldest first, for checks on their order */
static struct { u32 reg, val; } wlog[64];
static int n_wlog;

int cosim_spi(const u8 *tx, unsigned int ntx, u8 *rx, unsigned int nrx)
{
	n_spi++;
	if (no_fpga) {		/* an FPGA that has not loaded its bitstream drives nothing */
		memset(rx, 0xff, nrx);
		spi_transfers++;
		return 0;
	}
	if (ntx == 6 && !nrx && (tx[0] & UNO_SPI_WRITE) && n_wlog < (int)ARRAY_SIZE(wlog)) {
		wlog[n_wlog].reg = (tx[0] & 0xf) << 8 | tx[1];
		wlog[n_wlog++].val = (u32)tx[2] << 24 | tx[3] << 16 | tx[4] << 8 | tx[5];
	}

	static char line[2 * 80 * 64 + 8];
	u8 head[5] = { 'X', ntx >> 8, ntx, nrx >> 8, nrx };
	unsigned int i;

	fwrite(head, 1, 5, cmd);
	fwrite(tx, 1, ntx, cmd);
	fflush(cmd);
	reply(line, sizeof(line));
	for (i = 0; i < nrx; i++) {
		unsigned int v = 0;

		sscanf(line + 2 * i, "%2x", &v);
		rx[i] = v;
	}
	spi_transfers++;
	return 0;
}

void cosim_sleep_us(unsigned long us)
{
	unsigned long units = us > 2000 ? 500 : us * 25 / 100;	/* 100 clocks of 40 ns; long sleeps capped */
	char c[3] = { 'W', units >> 8, units };

	if (fpga_dead) {		/* waiting on a board that is not there costs no simulation */
		jiffies += us >= 1000 ? us / 1000 : 1;
		return;
	}

	if (!units)
		c[2] = 1;
	sim(c, 3);
	jiffies += us >= 1000 ? us / 1000 : 1;
}

static int irq_line(void)
{
	char line[32];

	if (force_irq_low)
		return 0;
	fputc('Q', cmd);
	fflush(cmd);
	reply(line, sizeof(line));
	return line[0] == '1';
}

int cosim_irq_pump(void)
{
	int ran = 0, i;

	if (irq_fn && !irq_off && !irq_line()) {	/* level low: the threaded handler runs */
		irq_fn(1, irq_data);
		irq_runs++;
		ran = 1;
	}
	if (n_works) {
		struct work_struct *w = works[0];

		memmove(works, works + 1, --n_works * sizeof(works[0]));
		if (w->pending) {		/* not cancelled since */
			w->pending = 0;
			w->fn(w);
		}
		ran = 1;
	}
	for (i = 0; i < n_dworks; ) {		/* delayed work whose time has come */
		struct delayed_work *dw = dworks[i];

		if (time_before(jiffies, dw->due)) {
			i++;
			continue;
		}
		memmove(dworks + i, dworks + i + 1, (--n_dworks - i) * sizeof(dworks[0]));
		dw->queued = 0;
		dw->work.fn(&dw->work);
		ran = 1;
	}
	return ran;
}

static void settle(unsigned long us)	/* let time pass with interrupts serviced */
{
	unsigned long t;

	for (t = 0; t < us; t += 100) {
		cosim_sleep_us(100);
		while (cosim_irq_pump())
			;
	}
}

/* ---- the four lines of the capture board's supply and configuration ----
 * power-good follows the enable; DONE comes up once the board has power and PROGRAMN is released,
 * unless the model is told the FPGA never configures. */
static struct gpio_desc g_power = { "power" }, g_pgood = { "pgood" }, g_program = { "program" }, g_done = { "done" };
static int gpios_named, spi_at_power = -1, program_pulses;

struct gpio_desc *devm_gpiod_get_optional(struct device *d, const char *name, enum gpiod_flags flags)
{
	struct gpio_desc *all[] = { &g_power, &g_pgood, &g_program, &g_done };
	int i;

	for (i = 0; gpios_named && i < 4; i++)
		if (!strcmp(all[i]->name, name)) {
			if (no_done_gpio && all[i] == &g_done)
				return NULL;
			if (flags != GPIOD_IN)
				all[i]->value = flags == GPIOD_OUT_HIGH;
			return all[i];
		}
	return NULL;
}

void gpiod_set_value_cansleep(struct gpio_desc *g, int value)
{
	if (!g)
		return;
	if (g == &g_power && value && !g->value)
		spi_at_power = n_spi;
	if (g == &g_program && value && !g->value)
		program_pulses++;
	g->value = value;
}

int gpiod_get_value_cansleep(const struct gpio_desc *g)
{
	if (g == &g_pgood)
		return g_power.value;
	if (g == &g_done)
		return g_power.value && !g_program.value && !fpga_dead;
	return g->value;
}

/* ---- the kernel services the driver calls ---- */
void cosim_log(const char *level, const char *fmt, ...)
{
	va_list ap;

	va_start(ap, fmt);
	vsnprintf(last_log, sizeof(last_log), fmt, ap);
	va_end(ap);
	printf("  [%s] %s", level, last_log);
}

char *devm_kasprintf(struct device *d, int f, const char *fmt, ...)
{
	char *out = malloc(64);
	va_list ap;

	va_start(ap, fmt);
	vsnprintf(out, 64, fmt, ap);
	va_end(ap);
	return out;
}

int sysfs_emit(char *buf, const char *fmt, ...)
{
	va_list ap;
	int n;

	va_start(ap, fmt);
	n = vsnprintf(buf, PAGE_SIZE, fmt, ap);
	va_end(ap);
	return n;
}

int scnprintf(char *buf, size_t size, const char *fmt, ...)
{
	va_list ap;
	int n;

	va_start(ap, fmt);
	n = vsnprintf(buf, size, fmt, ap);
	va_end(ap);
	return n >= (int)size ? (int)size - 1 : n;
}

int kstrtou32(const char *s, unsigned int base, u32 *res)
{
	char *end;
	unsigned long v = strtoul(s, &end, base);

	if (end == s || (*end && *end != '\n'))
		return -EINVAL;
	*res = v;
	return 0;
}

int kstrtobool(const char *s, bool *res)
{
	if (*s == '1' || *s == 'y' || *s == 'Y')
		*res = true;
	else if (*s == '0' || *s == 'n' || *s == 'N')
		*res = false;
	else
		return -EINVAL;
	return 0;
}

int misc_register(struct miscdevice *m) { misc = m; return 0; }
void misc_deregister(struct miscdevice *m) { }
int devm_gpiochip_add_data(struct device *d, struct gpio_chip *gc, void *data)
{
	gc->data = data;
	gpio = gc;
	return 0;
}
int devm_request_threaded_irq(struct device *d, int irq, void *hard, irqreturn_t (*thread)(int, void *),
			      unsigned long flags, const char *name, void *data)
{
	irq_fn = thread;
	irq_data = data;
	return 0;
}
void devm_free_irq(struct device *d, int irq, void *data) { irq_fn = NULL; irq_data = NULL; }
int cosim_kfrees;
static struct { void (*fn)(void *); void *data; } devres[16];
static int n_devres;
int devm_add_action_or_reset(struct device *d, void (*fn)(void *), void *data)
{
	if (n_devres == ARRAY_SIZE(devres)) {
		fn(data);
		return -ENOMEM;
	}
	devres[n_devres].fn = fn;
	devres[n_devres++].data = data;
	return 0;
}
void cosim_devres_release(void)
{
	while (n_devres--)
		devres[n_devres].fn(devres[n_devres].data);
	n_devres = 0;
	irq_fn = NULL;		/* devm_request_threaded_irq() is released with them */
}
void disable_irq(int irq) { irq_off = 1; }
void disable_irq_nosync(int irq) { irq_off = 1; }
void enable_irq(int irq) { irq_off = 0; }
void schedule_work(struct work_struct *w)
{
	if (!w->pending && n_works < (int)ARRAY_SIZE(works)) {
		w->pending = 1;
		works[n_works++] = w;
	}
}
void cancel_work_sync(struct work_struct *w) { w->pending = 0; }
bool schedule_delayed_work(struct delayed_work *w, unsigned long delay)
{
	if (w->queued || n_dworks == (int)ARRAY_SIZE(dworks))
		return false;
	w->queued = 1;
	w->due = jiffies + delay;
	dworks[n_dworks++] = w;
	return true;
}
bool cancel_delayed_work_sync(struct delayed_work *w)
{
	int i;

	if (!w->queued)
		return false;
	for (i = 0; i < n_dworks; i++)
		if (dworks[i] == w) {
			memmove(dworks + i, dworks + i + 1, (--n_dworks - i) * sizeof(dworks[0]));
			break;
		}
	w->queued = 0;
	return true;
}

int i2c_bit_add_bus(struct i2c_adapter *a) { adapters[n_adapters++] = a; return 0; }
void i2c_del_adapter(struct i2c_adapter *a) { n_adapters--; }
struct i2c_client *i2c_new_client_device(struct i2c_adapter *a, const struct i2c_board_info *info)
{
	struct i2c_client *c = calloc(1, sizeof(*c));

	strcpy(c->type, info->type);
	c->addr = info->addr;
	c->adapter = a;
	n_clients++;
	printf("  [i2c] new device %s at 0x%02x on \"%s\"\n", c->type, c->addr, a->name);
	return c;
}
void i2c_unregister_device(struct i2c_client *c)
{
	if (c) {
		n_clients--;
		free(c);
	}
}

/* A read-byte transfer, bit-banged on the driver's four callbacks as i2c-algo-bit would. The card's
 * identity EEPROM at 0x57 answers a byte-data read with its own content (magic, type, revision,
 * serial, CRC-16/CCITT-FALSE 0x15f8), so the driver's identity check runs here as on the board. */
static const u8 card_eeprom[14] = {
	'U', 'N', 'O', 'B', 1, 3, 2, 0, 0x34, 0x12, 0, 0, 0xf8, 0x15,
};

int i2c_smbus_xfer(struct i2c_adapter *a, u16 addr, unsigned short flags, char rw, u8 command, int size,
		   union i2c_smbus_data *data)
{
	struct i2c_algo_bit_data *b = a->algo_data;
	u8 byte = addr << 1 | 1, v = 0;
	int i, ack;

	b->setsda(b->data, 1); b->setscl(b->data, 1);
	b->setsda(b->data, 0); b->setscl(b->data, 0);			/* start */
	for (i = 7; i >= 0; i--) {
		b->setsda(b->data, byte >> i & 1);
		b->setscl(b->data, 1); b->setscl(b->data, 0);
	}
	b->setsda(b->data, 1); b->setscl(b->data, 1);
	ack = !b->getsda(b->data);
	b->setscl(b->data, 0);
	if (ack) {
		for (i = 7; i >= 0; i--) {
			b->setscl(b->data, 1);
			v |= b->getsda(b->data) << i;
			b->setscl(b->data, 0);
		}
		b->setsda(b->data, 1); b->setscl(b->data, 1); b->setscl(b->data, 0);	/* not acknowledged: last byte */
	}
	b->setsda(b->data, 0); b->setscl(b->data, 1); b->setsda(b->data, 1);		/* stop */
	if (!ack)
		return -ENXIO;
	if (rw == I2C_SMBUS_READ && addr == 0x57 && size == I2C_SMBUS_BYTE_DATA && command < sizeof(card_eeprom))
		v = card_eeprom[command];
	data->byte = v;
	return 0;
}

/* ---- what user space does ---- */
static struct spi_device spi = { .dev = { .name = "spi0.0" }, .irq = 1, .max_speed_hz = 20000000 };
static struct file file;

static struct device_attribute *attr(const char *name)
{
	struct attribute **a = cosim_driver->driver.dev_groups[0]->attrs;

	for (; *a; a++)
		if (!strcmp((*a)->name, name))
			return container_of(*a, struct device_attribute, attr);
	printf("FAILED: no sysfs attribute %s\n", name);
	exit(2);
}

static const char *show(const char *name)
{
	static char buf[PAGE_SIZE];
	struct device_attribute *a = attr(name);

	buf[0] = 0;
	a->show(&spi.dev, a, buf);
	return buf;
}

static long store(const char *name, const char *value)
{
	struct device_attribute *a = attr(name);

	return a->store(&spi.dev, a, value, strlen(value));
}

static struct uno_event rec[512];
static int nrec;

static int drain(void)		/* read() until it would block; returns how many records came */
{
	int first = nrec;
	long got;

	file.f_flags = O_NONBLOCK;
	while (nrec < 448 && (got = misc->fops->read(&file, (char *)&rec[nrec], 64 * sizeof(rec[0]), NULL)) > 0)
		nrec += got / sizeof(rec[0]);
	return nrec - first;
}

static int count(int from, int source, int channel)
{
	int i, n = 0;

	for (i = from; i < nrec; i++)
		n += rec[i].source == source && (channel < 0 || rec[i].channel == channel);
	return n;
}

static struct uno_event *find(int from, int source, int channel)
{
	int i;

	for (i = from; i < nrec; i++)
		if (rec[i].source == source && rec[i].channel == channel)
			return &rec[i];
	return NULL;
}

/* A classic CAN frame as the bits on the wire: stuffed from start of frame through the CRC. */
static int can_bits(u8 *out, u32 id, int ext, const u8 *data, int dlc)
{
	u8 raw[160];
	int n = 0, i, k, m = 0, run = 0, last = 1;
	u32 crc = 0;

	raw[n++] = 0;
	if (ext) {
		for (i = 28; i >= 18; i--) raw[n++] = id >> i & 1;
		raw[n++] = 1; raw[n++] = 1;				/* SRR, IDE */
		for (i = 17; i >= 0; i--) raw[n++] = id >> i & 1;
		raw[n++] = 0; raw[n++] = 0; raw[n++] = 0;		/* RTR, r1, r0 */
	} else {
		for (i = 10; i >= 0; i--) raw[n++] = id >> i & 1;
		raw[n++] = 0; raw[n++] = 0; raw[n++] = 0;		/* RTR, IDE, r0 */
	}
	for (i = 3; i >= 0; i--) raw[n++] = dlc >> i & 1;
	for (k = 0; k < dlc; k++)
		for (i = 7; i >= 0; i--) raw[n++] = data[k] >> i & 1;
	for (i = 0; i < n; i++) {
		int fb = (crc >> 14 & 1) ^ raw[i];

		crc = crc << 1 & 0x7fff;
		if (fb)
			crc ^= 0x4599;
	}
	for (i = 14; i >= 0; i--) raw[n++] = crc >> i & 1;
	for (i = 0; i < n; i++) {
		run = raw[i] == last ? run + 1 : 1;
		last = raw[i];
		out[m++] = raw[i];
		if (run == 5) {
			out[m++] = !last;
			last = !last;
			run = 1;
		}
	}
	for (i = 0; i < 1 + 1 + 1 + 7 + 3 + 12; i++) out[m++] = 1;	/* delimiters, ACK slot, EOF, idle */
	return m;
}

static void can_send(int ch, u32 id, int ext, const u8 *data, int dlc)
{
	u8 bits[260], head[4];
	char line[32];
	int n = can_bits(bits, id, ext, data, dlc);

	head[0] = 'C'; head[1] = ch; head[2] = n >> 8; head[3] = n;
	fwrite(head, 1, 4, cmd);
	fwrite(bits, 1, n, cmd);
	fflush(cmd);
	reply(line, sizeof(line));
}

int main(int argc, char **argv)
{
	static const u8 payload[8] = { 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88 };
	struct uno_event *e, ev = { 0 };
	char c[4], line[32];
	u64 t0, t1;
	int ret, n0, i, k;
	long got;

	cmd = fopen("/tmp/cosim.cmd", "wb");
	rsp = fopen("/tmp/cosim.rsp", "r");
	if (!cmd || !rsp) {
		perror("pipes");
		return 2;
	}

	printf("power and configuration\n");
	gpios_named = 1; fpga_dead = 1;
	ret = cosim_driver->probe(&spi);
	CHECK(ret == -ETIMEDOUT && n_spi == 0, "an FPGA that never configures fails the probe before any transfer: %d", ret);
	CHECK(program_pulses == 1, "after one more try through PROGRAMN");
	cosim_devres_release();
	CHECK(!g_power.value, "and the board is switched off again");
	/* the same board with no done line to watch: the driver polls the ID register instead */
	no_done_gpio = 1; no_fpga = 1; program_pulses = 0;
	ret = cosim_driver->probe(&spi);
	CHECK(ret == -ETIMEDOUT && strstr(last_log, "did not answer"),
	      "with no done line the driver waits for the ID register and gives up: %d (%s)", ret, last_log);
	CHECK(program_pulses == 0, "it does not pulse PROGRAMN");
	cosim_devres_release();
	CHECK(!g_power.value, "and the board is switched off again");
	no_done_gpio = 0; no_fpga = 0;
	fpga_dead = 0; program_pulses = 0; spi_at_power = -1; n_spi = 0;

	printf("probe\n");
	ret = cosim_driver->probe(&spi);
	CHECK(ret == 0, "probe returned %d", ret);
	CHECK(g_power.value && spi_at_power == 0 && !g_program.value && !program_pulses,
	      "the board is powered before the first transfer, and a good FPGA is not reloaded");
	if (ret)
		goto out;
	CHECK(spi.max_speed_hz == UNO_SPI_MAX_HZ, "SPI clock clamped to %u Hz, got %u", UNO_SPI_MAX_HZ, spi.max_speed_hz);
	CHECK(misc && !strcmp(misc->name, "uno_capture0"), "character device registered as uno_capture0");
	CHECK(gpio && gpio->ngpio == UNO_NUM_GPIO, "GPIO chip with %d lines", UNO_NUM_GPIO);
	CHECK(n_adapters == UNO_NUM_I2C, "%d I2C adapters, got %d", UNO_NUM_I2C, n_adapters);
	/* the EEPROM answers on camera bus 0 through the FPGA's bit-banged pins; nothing else does */
	CHECK(n_clients == 1 + 2, "one adapter-card device found by probing, two sensors created: %d", n_clients);
	CHECK(strstr(show("status"), "adapter_present 1"), "status reports the adapter card: %s", show("status"));

	printf("open, sysfs\n");
	file.private_data = misc;
	CHECK(misc->fops->open(NULL, &file) == 0, "open");
	{
		struct file second = { .private_data = misc };

		CHECK(misc->fops->open(NULL, &second) == -EBUSY, "a second open is refused: one reader");
	}
	CHECK(!strcmp(show("sensor_power"), "0\n"), "sensor power is off after probe");
	CHECK(!strcmp(show("card"), "gmsl12 rev 2 serial 00001234\n"),
	      "the card's identity block is read and checked");
	store("sensor_power", "1\n");
	CHECK(!strcmp(show("sensor_power"), "1\n"), "sensor power switches on");
	t0 = strtoull(show("time_ns"), NULL, 10);
	t1 = strtoull(show("time_ns"), NULL, 10);
	CHECK(t1 > t0 && (t1 - t0) % 40 == 0, "time counter advances in 40 ns steps: %llu then %llu",
	      (unsigned long long)t0, (unsigned long long)t1);
	CHECK(store("fsync_period_ns", "500\n") == -EINVAL, "a frame-sync period shorter than a clock is refused");
	CHECK(store("us_mask", "0x1000\n") == -EINVAL && store("can_mask", "0x400\n") == -EINVAL,
	      "masks beyond the channels that exist are refused");
	file.f_flags = O_NONBLOCK;
	CHECK(misc->fops->read(&file, (char *)rec, sizeof(rec[0]), NULL) == -EAGAIN, "empty queue: read would block");
	CHECK(misc->fops->read(&file, (char *)rec, 10, NULL) == -EINVAL, "a read smaller than a record is refused");
	memset(&ev, 0, sizeof(ev)); ev.source = UNO_SRC_CAN; ev.len = 1;
	CHECK(misc->fops->write(&file, (char *)&ev, sizeof(ev), NULL) == -ENETDOWN, "a CAN record to send is refused while CAN is off");
	ev.source = UNO_SRC_GPIO;
	CHECK(misc->fops->write(&file, (char *)&ev, sizeof(ev), NULL) == -EOPNOTSUPP, "a record of a source with no transmitter is refused");
	ev.source = UNO_SRC_UART; ev.channel = 8;
	CHECK(misc->fops->write(&file, (char *)&ev, sizeof(ev), NULL) == -EOPNOTSUPP, "so is a UART channel that does not exist");
	ev.channel = 1; ev.len = 0;
	CHECK(misc->fops->write(&file, (char *)&ev, sizeof(ev), NULL) == -EINVAL, "and an empty record");
	CHECK(misc->fops->poll(&file, NULL) == (EPOLLOUT | EPOLLWRNORM), "poll: nothing to read, writable");
	settle(300);
	drain();
	nrec = 0;				/* GPIO edges from power-up are not part of any test */

	printf("UART\n");
	c[0] = 'U'; c[1] = 2; c[2] = 0x5a; sim(c, 3);
	c[2] = 0xa5; sim(c, 3);
	c[1] = 7; c[2] = 0x3c; sim(c, 3);
	settle(200);
	CHECK(misc->fops->poll(&file, NULL) == (EPOLLIN | EPOLLRDNORM | EPOLLOUT | EPOLLWRNORM), "poll reports records to read");
	n0 = nrec; drain();
	CHECK(count(n0, UNO_SRC_UART, 2) == 2 && count(n0, UNO_SRC_UART, 7) == 1, "three UART bytes on two channels: %d records",
	      nrec - n0);
	e = find(n0, UNO_SRC_UART, 2);
	CHECK(e && e->len == 1 && e->data[0] == 0x5a && e[1].data[0] == 0xa5, "UART bytes arrive in order with their data");
	e = find(n0, UNO_SRC_UART, 7);
	CHECK(e && e->data[0] == 0x3c && e->timestamp_ns > rec[n0].timestamp_ns, "the later byte carries the later timestamp");

	printf("UART transmit\n");
	/* UART 1's TXD is looped back to its RXD in the testbench: what write() sends must come back */
	memset(&ev, 0, sizeof(ev)); ev.source = UNO_SRC_UART; ev.channel = 1; ev.len = 5;
	memcpy(ev.data, "UNO\r\n", 5);
	CHECK(misc->fops->write(&file, (char *)&ev, sizeof(ev), NULL) == sizeof(ev), "a UART record is sent, and write() returns when it is out");
	settle(300);
	n0 = nrec; drain();
	CHECK(count(n0, UNO_SRC_UART, 1) == 5, "its five bytes come back on the looped line: %d records", count(n0, UNO_SRC_UART, 1));
	e = find(n0, UNO_SRC_UART, 1);
	CHECK(e && e[0].data[0] == 'U' && e[1].data[0] == 'N' && e[2].data[0] == 'O' && e[3].data[0] == '\r' &&
	      e[4].data[0] == '\n' && !(e[0].flags | e[4].flags), "in order, with no framing error");

	/* another bit rate on the looped channel: both of its ends move together */
	CHECK(strstr(show("uart_baud"), "1 115200\n") && store("uart_baud", "1 460800\n") > 0 && strstr(show("uart_baud"), "1 460800\n"),
	      "UART 1 set to 460800 baud: %s", show("uart_baud"));
	CHECK(store("uart_baud", "1 5000000\n") == -EINVAL && store("uart_baud", "8 9600\n") == -EINVAL && store("uart_baud", "1 300\n") == -EINVAL,
	      "rates the 25 MHz clock cannot make, and channels that do not exist, are refused");
	ev.len = 3; memcpy(ev.data, "abc", 3);
	CHECK(misc->fops->write(&file, (char *)&ev, sizeof(ev), NULL) == sizeof(ev), "a record sent at the new rate");
	settle(200);
	n0 = nrec; drain();
	e = find(n0, UNO_SRC_UART, 1);
	CHECK(count(n0, UNO_SRC_UART, 1) == 3 && e && e[0].data[0] == 'a' && e[2].data[0] == 'c' && !e[1].flags,
	      "comes back whole at the new rate");
	store("uart_baud", "1 115200\n");

	printf("tty\n");
	{
		struct tty_struct t = { .index = 1 };
		struct tty_port *tp;

		CHECK(cosim_tty_driver != NULL, "uno_tty registered its tty driver");
		CHECK(cosim_tty_driver->ops->install(cosim_tty_driver, &t) == 0, "channel 1 installs");
		CHECK(cosim_tty_driver->ops->open(&t, &file) == 0, "and opens");
		tp = (struct tty_port *)t.driver_data;	/* tty_port is the first member of the port */
		CHECK(tp && cosim_tty_driver->ops->write(&t, (const u8 *)"tty!", 4) == 4,
		      "a tty write sends its bytes");
		settle(300);
		n0 = nrec; drain();
		CHECK(tp->rx_len == 4 && !memcmp(tp->rx, "tty!", 4),
		      "the looped bytes reach the tty of their channel: %u bytes", tp->rx_len);
		/* more than one record: a tty write of 130 bytes goes out as 64 + 64 + 2 */
		{
			u8 big[130];
			unsigned int i;

			for (i = 0; i < sizeof(big); i++)
				big[i] = (u8)('A' + i % 26);
			tp->rx_len = 0;
			CHECK(cosim_tty_driver->ops->write_room(&t) == UNO_DATA_MAX,
			      "a tty reports room for one record");
			CHECK(cosim_tty_driver->ops->write(&t, big, sizeof(big)) == (int)sizeof(big),
			      "a write larger than a record is sent whole");
			settle(600);
			n0 = nrec; drain();
			CHECK(tp->rx_len == sizeof(big) && !memcmp(tp->rx, big, sizeof(big)),
			      "and comes back in order, split into records: %u bytes", tp->rx_len);
		}
		/* an RS-485 channel has no looped receiver: the write still leaves the board */
		{
			struct tty_struct s = { .index = 4 };

			CHECK(cosim_tty_driver->ops->install(cosim_tty_driver, &s) == 0 &&
			      cosim_tty_driver->ops->open(&s, &file) == 0 &&
			      cosim_tty_driver->ops->write(&s, (const u8 *)"rs485", 5) == 5,
			      "an RS-485 channel takes its bytes with the driver enable");
			cosim_tty_driver->ops->close(&s, &file);
		}
		cosim_tty_driver->ops->close(&t, &file);
		/* closed: a record for that channel is dropped, not delivered */
		tp->rx_len = 0;
		c[0] = 'z'; sim(c, 1);
		settle(200);
		CHECK(tp->rx_len == 0, "a closed tty keeps nothing");
		(void)drain();
	}

	printf("blocking read\n");
	c[0] = 'U'; c[1] = 0; c[2] = 0x42; sim(c, 3);
	file.f_flags = 0;
	got = misc->fops->read(&file, (char *)&rec[nrec], sizeof(rec[0]), NULL);
	CHECK(got == sizeof(rec[0]) && rec[nrec].data[0] == 0x42, "a blocking read wakes on the interrupt and returns the record");
	nrec += got > 0;

	printf("GPIO\n");
	gpio->direction_output(gpio, 3, 1);
	CHECK(gpio->get_direction(gpio, 3) == GPIO_LINE_DIRECTION_OUT && gpio->get(gpio, 3) == 1,
	      "GPIO3 is an output and reads back high from the pad");
	gpio->set(gpio, 3, 0);
	CHECK(gpio->get(gpio, 3) == 0, "GPIO3 driven low");
	gpio->direction_input(gpio, 3);
	c[0] = 'G'; c[1] = 0x88; sim(c, 2);
	CHECK(gpio->get(gpio, 7) == 1 && gpio->get(gpio, 3) == 1 && gpio->get(gpio, 0) == 0, "inputs follow the pads");
	settle(100);
	n0 = nrec; drain();
	CHECK(count(n0, UNO_SRC_GPIO, 0) >= 1 && rec[nrec - 1].id == 0x88, "the edge is recorded with the pin levels");

	printf("ultrasonic\n");
	store("us_mask", "0x7\n");
	store("us_period_ns", "2000000\n");		/* 500 bursts a second, to keep the run short */
	settle(5000);
	store("us_period_ns", "0\n");
	settle(500);
	n0 = nrec; drain();
	fputc('T', cmd); fflush(cmd); reply(line, sizeof(line));
	CHECK(atoi(line) >= 2, "the FPGA triggered the sensors by itself: %d bursts", atoi(line));
	for (k = 0; k < 3; k++) {
		e = find(n0, UNO_SRC_ULTRASONIC, k);
		CHECK(e && e->id >= 58000u * (k + 1) - 80 && e->id <= 58000u * (k + 1) + 80,
		      "sensor %d: echo of %u ns for %d cm (58 us per cm)", k, e ? e->id : 0, k + 1);
	}
	CHECK(count(n0, UNO_SRC_ULTRASONIC, 3) == 0, "a masked sensor is not triggered and sends nothing");

	printf("CAN\n");
	store("can_bit_hz", "500000\n");
	CHECK(!strcmp(show("can_bit_hz"), "500000\n"), "CAN bit rate reads back");
	settle(300);					/* eleven recessive bits before the first frame */
	can_send(4, 0x123, 0, payload, 2);
	can_send(9, 0x1abcdef, 1, payload, 8);
	can_send(0, 0x7ff, 0, payload, 0);
	settle(200);
	n0 = nrec; drain();
	e = find(n0, UNO_SRC_CAN, 4);
	CHECK(e && e->id == 0x123 && e->len == 2 && e->flags == 0 && e->data[0] == 0x11 && e->data[1] == 0x22,
	      "standard frame: id %#x, %d bytes", e ? e->id : 0, e ? e->len : -1);
	e = find(n0, UNO_SRC_CAN, 9);
	CHECK(e && e->id == 0x1abcdef && e->len == 8 && e->flags == UNO_FLAG_CAN_EXT && !memcmp(e->data, payload, 8),
	      "extended frame: id %#x, %d bytes, flags %#x", e ? e->id : 0, e ? e->len : -1, e ? e->flags : 0);
	e = find(n0, UNO_SRC_CAN, 0);
	CHECK(e && e->id == 0x7ff && e->len == 0, "frame with no data");
	store("can_bit_hz", "0\n");
	can_send(4, 0x123, 0, payload, 2);
	settle(200);
	n0 = nrec; drain();
	CHECK(count(n0, UNO_SRC_CAN, -1) == 0, "no CAN records once reception is stopped");

	printf("SocketCAN\n");
	{
		struct net_device *n4 = netdevs[4], *n9 = netdevs[9], *n0dev = netdevs[0];
		struct can_priv *p4 = netdev_priv(n4), *p9 = netdev_priv(n9), *p0 = netdev_priv(n0dev);
		struct sk_buff *skb, *tx = calloc(1, sizeof(*tx));

		CHECK(can_bound && n_netdevs == 10, "uno_can bound to the child device: %d interfaces", n_netdevs);
		CHECK(!strcmp(n4->name, "unocan4") && n4->dev_port == 4 && !strcmp(n9->name, "unocan9"),
		      "interfaces named by channel: %s, %s", n4->name, n9->name);
		CHECK(p4->ctrlmode_supported == CAN_CTRLMODE_LISTENONLY && !p4->ctrlmode && p4->clock.freq == 25000000,
		      "listen-only can be chosen and is not the default; on the FPGA's 25 MHz");
		for (i = 0; i < (int)p4->bitrate_const_cnt; i++)
			CHECK(25000000 % p4->bitrate_const[i] == 0 && 25000000 / p4->bitrate_const[i] >= 8,
			      "%u bit/s is not a whole number of clocks", p4->bitrate_const[i]);
		CHECK(can_up(n4) == -EINVAL, "an interface with no bit rate came up");
		p4->bittiming.bitrate = p9->bittiming.bitrate = 500000;
		p0->bittiming.bitrate = 250000;
		CHECK(can_up(n4) == 0 && can_up(n9) == 0, "two interfaces up at 500 kbit/s");
		CHECK(!strcmp(show("can_bit_hz"), "500000\n") && !strcmp(show("can_mask"), "210\n"),
		      "the FPGA receives channels 4 and 9 at that rate: %s", show("can_mask"));
		CHECK(!strcmp(show("can_listen"), "1ef\n"), "and only those two may drive their bus: %s", show("can_listen"));
		CHECK(can_up(n0dev) == -EBUSY && !strcmp(show("can_mask"), "210\n") && !n0dev->running,
		      "a second bit rate must be refused: the channels share one divider");
		settle(300);
		n_rx = 0;
		can_send(4, 0x123, 0, payload, 2);
		can_send(9, 0x1abcdef, 1, payload, 8);
		can_send(0, 0x7ff, 0, payload, 0);		/* its interface is down */
		settle(200);
		n0 = nrec; drain();
		skb = rx_on(n4, 0);
		e = find(n0, UNO_SRC_CAN, 4);
		CHECK(skb && skb->cf.can_id == 0x123 && skb->cf.len == 2 && skb->cf.data[0] == 0x11 &&
		      skb->cf.data[1] == 0x22, "standard frame on unocan4: id %#x", skb ? skb->cf.can_id : 0);
		CHECK(skb && e && skb->hwts.hwtstamp == e->timestamp_ns && e->timestamp_ns,
		      "its hardware timestamp is the FPGA's time of the frame");
		CHECK(e, "the same frame still reaches the character device");
		skb = rx_on(n9, 0);
		CHECK(skb && skb->cf.can_id == (0x1abcdef | CAN_EFF_FLAG) && skb->cf.len == 8 &&
		      !memcmp(skb->cf.data, payload, 8), "extended frame on unocan9: id %#x", skb ? skb->cf.can_id : 0);
		CHECK(n_rx == 2 && !rx_on(n0dev, 0), "%d frames delivered; none for an interface that is down", n_rx);
		CHECK(n4->stats.rx_packets == 1 && n4->stats.rx_bytes == 2 && n9->stats.rx_bytes == 8 &&
		      !n4->stats.rx_errors, "receive statistics");
		/* nobody else is on channel 4's bus: the frame is tried, not acknowledged, and counted so */
		tx->data = (unsigned char *)&tx->cf; tx->cf.can_id = 0x321; tx->cf.len = 1; tx->cf.data[0] = 0x77;
		CHECK(n4->netdev_ops->ndo_start_xmit(tx, n4) == NETDEV_TX_OK && n4->stopped,
		      "a frame to send stops the queue until it is out");
		settle(200);
		CHECK(n4->stats.tx_errors == 1 && n4->stats.tx_aborted_errors == 1 && !n4->stats.tx_packets && !n4->stopped,
		      "alone on its bus the frame is not acknowledged: counted as an error, queue awake again");
		n0 = nrec; drain();
		CHECK(count(n0, UNO_SRC_CAN, 4) == 0, "and no record says it was sent");
		can_down(n4);
		CHECK(!strcmp(show("can_mask"), "200\n") && !strcmp(show("can_bit_hz"), "500000\n"),
		      "one interface down: the other keeps receiving");
		can_down(n9);
		CHECK(!strcmp(show("can_bit_hz"), "0\n"), "all down: reception off");
		CHECK(can_up(n0dev) == 0 && !strcmp(show("can_bit_hz"), "250000\n") && !strcmp(show("can_mask"), "001\n"),
		      "with all down, another rate is accepted");
		{	/* channels 2 and 3 share a bus in the testbench: one sends, the other acknowledges */
			struct net_device *n2 = netdevs[2], *n3 = netdevs[3];
			struct can_priv *p2 = netdev_priv(n2), *p3 = netdev_priv(n3);
			struct sk_buff *out = calloc(1, sizeof(*out));
			struct uno_event w = { 0 };

			can_down(n0dev);
			p2->bittiming.bitrate = p3->bittiming.bitrate = 500000;
			CHECK(can_up(n2) == 0 && can_up(n3) == 0 && !strcmp(show("can_listen"), "3f3\n"),
			      "two interfaces up as nodes: %s", show("can_listen"));
			settle(300);
			n_rx = 0; n0 = nrec; drain(); n0 = nrec;
			out->data = (unsigned char *)&out->cf;
			out->cf.can_id = 0x1234567 | CAN_EFF_FLAG; out->cf.len = 8; memcpy(out->cf.data, payload, 8);
			CHECK(n2->netdev_ops->ndo_start_xmit(out, n2) == NETDEV_TX_OK, "an extended frame handed to unocan2");
			settle(300);
			drain();
			skb = rx_on(n3, 0);
			CHECK(n2->stats.tx_packets == 1 && n2->stats.tx_bytes == 8 && !n2->stats.tx_errors && !n2->stopped,
			      "it is sent, acknowledged and counted");
			CHECK(skb && skb->cf.can_id == (0x1234567 | CAN_EFF_FLAG) && skb->cf.len == 8 && !memcmp(skb->cf.data, payload, 8),
			      "unocan3 receives it whole: id %#x", skb ? skb->cf.can_id : 0);
			CHECK(n_rx == 1 && !rx_on(n2, 0), "the sender does not receive its own frame as another node's");
			e = find(n0, UNO_SRC_CAN, 2);
			CHECK(e && (e->flags & UNO_FLAG_CAN_TX) && e->id == 0x1234567, "the character device shows the sent frame, marked as sent");
			/* the same through the character device: a CAN record written is a frame sent */
			w.source = UNO_SRC_CAN; w.channel = 3; w.id = 0x55; w.len = 2; w.data[0] = 0xab; w.data[1] = 0xcd;
			n_rx = 0;
			CHECK(misc->fops->write(&file, (char *)&w, sizeof(w), NULL) == sizeof(w), "write() of a CAN record sends it");
			settle(200);
			drain();
			skb = rx_on(n2, 0);
			CHECK(skb && skb->cf.can_id == 0x55 && skb->cf.len == 2 && skb->cf.data[1] == 0xcd, "and the other interface receives it");
			w.flags = UNO_FLAG_CAN_FD;
			CHECK(misc->fops->write(&file, (char *)&w, sizeof(w), NULL) == -EOPNOTSUPP, "a CAN FD record is refused");
			/* listen-only: the interface drives nothing, so its partner's frame goes unacknowledged */
			can_down(n3);
			p3->ctrlmode = CAN_CTRLMODE_LISTENONLY;
			CHECK(can_up(n3) == 0 && !strcmp(show("can_listen"), "3fb\n"), "unocan3 up again, listen-only: %s", show("can_listen"));
			settle(300);
			out = calloc(1, sizeof(*out)); out->data = (unsigned char *)&out->cf; out->cf.can_id = 0x10; out->cf.len = 0;
			n3->netdev_ops->ndo_start_xmit(out, n3);
			CHECK(n3->stats.tx_dropped == 1, "a listen-only interface drops what it is asked to send");
			out = calloc(1, sizeof(*out)); out->data = (unsigned char *)&out->cf; out->cf.can_id = 0x11; out->cf.len = 0;
			n2->netdev_ops->ndo_start_xmit(out, n2);
			settle(300);
			CHECK(n2->stats.tx_errors == 1 && n2->stats.tx_packets == 1, "and does not acknowledge its partner's frame");
			can_down(n2); can_down(n3);
			CHECK(can_up(n0dev) == 0, "the first interface up again");
		}
		CHECK(store("led", "1\n") > 0 && !strcmp(show("led"), "1\n") && store("led", "0\n") > 0, "the status LED switches");
		CHECK(strstr(show("sensor_int"), "baro 1") && strstr(show("sensor_int"), "imu0 0"), "sensor interrupt lines: %s", show("sensor_int"));
		/* left up on purpose: unbinding must bring it down */
	}

	printf("IMU\n");
	CHECK(store("sensor_spi", "0 0 6 0x80\n") > 0, "a six-byte read from the IMU port");
	CHECK(!strcmp(show("sensor_spi"), "c0c1c2c3c4c5\n"), "the bytes the sensor returned: %s", show("sensor_spi"));
	settle(100);
	n0 = nrec; drain();
	e = find(n0, UNO_SRC_IMU, 0);
	CHECK(e && e->len == 6 && e->data[0] == 0xc0 && e->data[5] == 0xc5, "and the same bytes as a record");
	store("imu_poll_ns", "1000000\n");
	settle(4000);
	store("imu_poll_ns", "0\n");
	settle(300);
	n0 = nrec; drain();
	CHECK(count(n0, UNO_SRC_IMU, 0) >= 3, "the FPGA repeats the read by itself: %d samples in 4 ms", count(n0, UNO_SRC_IMU, 0));
	e = find(n0, UNO_SRC_IMU, 0);
	CHECK(e && e[1].source == UNO_SRC_IMU && e[1].timestamp_ns - e->timestamp_ns >= 990000 &&
	      e[1].timestamp_ns - e->timestamp_ns <= 1010000, "samples are one period apart");
	CHECK(store("sensor_spi", "2 0 6 0x80\n") == -EINVAL && store("sensor_spi", "0 0 65 0x80\n") == -EINVAL,
	      "a port or a length that does not exist is refused");
	{
		int i, port = -1, first_tx_port = -1, words = 0;
		u32 w0 = 0, w1 = 0;

		n_wlog = 0;
		CHECK(store("sensor_spi", "1 1 5 0x10 a1 b2 c3 d4 e5\n") > 0, "a five-byte write on port 1");
		for (i = 0; i < n_wlog; i++) {
			if (wlog[i].reg == UNO_REG_IMU_CTRL)
				port = wlog[i].val >> 8 & 3;
			if (wlog[i].reg >= UNO_REG_IMU_TX && wlog[i].reg < UNO_REG_IMU_TX + 64) {
				if (!words++)
					first_tx_port = port;
				if (wlog[i].reg == UNO_REG_IMU_TX)
					w0 = wlog[i].val;
				if (wlog[i].reg == UNO_REG_IMU_TX + 4)
					w1 = wlog[i].val;
			}
		}
		/* the FPGA files TX words under the port of the last CTRL write */
		CHECK(first_tx_port == 1, "its payload goes to port 1's buffer, not port %d's", first_tx_port);
		CHECK(words == 2 && w0 == 0xd4c3b2a1 && w1 == 0xe5, "packed little end first: %08x %08x", w0, w1);
		CHECK(store("sensor_spi", "0 1 2 0x10 ab\n") == -EINVAL &&
		      store("sensor_spi", "0 1 1 0x10 ab cd\n") == -EINVAL &&
		      store("sensor_spi", "0 1 1 0x10 abc\n") == -EINVAL &&
		      store("sensor_spi", "0 1 1 0x10 zz\n") == -EINVAL,
		      "a payload with too few, too many or malformed bytes is refused");
		CHECK(store("sensor_spi", "0 1 2 0x10 a 0B\n") > 0, "one or two hex digits per byte, either case");
	}

	printf("frame sync and frame start\n");
	store("fsync_period_ns", "500000\n");
	settle(2200);
	store("fsync_period_ns", "0\n");
	c[0] = 'F'; c[1] = 11; sim(c, 2);
	settle(200);
	n0 = nrec; drain();
	e = find(n0, UNO_SRC_FRAME, UNO_FRAME_SYNC);
	CHECK(count(n0, UNO_SRC_FRAME, UNO_FRAME_SYNC) >= 4 && e && e[1].timestamp_ns - e->timestamp_ns == 500000 &&
	      e[1].id == e->id + 1, "frame-sync records exactly one period apart, numbered");
	CHECK(count(n0, UNO_SRC_FRAME, 11) == 1, "frame start of camera 11");

	printf("hot-plug\n");
	i = n_clients;
	c[0] = 'A'; c[1] = 1; sim(c, 2);
	settle(300);
	CHECK(n_clients == i - 1 && strstr(show("status"), "adapter_present 0"),
	      "pulling the card raises the fault interrupt and removes its device");
	c[1] = 0; sim(c, 2);
	settle(300);
	CHECK(n_clients == i, "plugging it back in finds it again");

	CHECK(strstr(show("status"), "dropped 0") && strstr(show("status"), "bad_records 0") &&
	      strstr(show("status"), "queue_overflow 0"), "nothing dropped, damaged or overflowed: %s", show("status"));
	CHECK(!irq_off, "the interrupt was never masked as spurious");

	printf("spurious interrupt\n");
	settle(200);			/* nothing pending: the status register reads zero */
	force_irq_low = 1;
	for (i = 0; i < 3; i++)		/* three empty entries in a row */
		cosim_irq_pump();
	CHECK(irq_off, "three interrupts with no status behind them mask the line");
	force_irq_low = 0;
	cosim_sleep_us(1000000);	/* HZ: the retry is due */
	while (cosim_irq_pump())
		;
	CHECK(!irq_off, "and the line is listened to again a second later, not left masked for good");
	n0 = nrec; drain();
	c[0] = 'U'; c[1] = 1; c[2] = 0x66; sim(c, 3);
	settle(300);
	n0 = nrec; drain();
	e = find(n0, UNO_SRC_UART, 1);
	CHECK(e && e->data[0] == 0x66, "records arrive on the interrupt again after the retry");

	if (argc > 1) {			/* the records, as read() delivered them, for the daemon */
		FILE *f = fopen(argv[1], "wb");

		fwrite(rec, sizeof(rec[0]), nrec < 64 ? nrec : 64, f);
		fclose(f);
	}

	printf("unbind\n");
	cosim_driver->remove(&spi);
	file.f_flags = 0;
	CHECK(misc->fops->read(&file, (char *)rec, sizeof(rec[0]), NULL) == -ENODEV, "read after unbind returns -ENODEV");
	CHECK(misc->fops->poll(&file, NULL) & EPOLLHUP, "poll after unbind reports hang-up");
	CHECK(n_adapters == 0 && n_clients == 0, "every I2C adapter and device is gone");
	CHECK(n_netdevs == 0 && !can_bound, "every CAN interface is gone: %d left", n_netdevs);
	{
		int frees = cosim_kfrees;

		cosim_devres_release();
		CHECK(cosim_kfrees == frees, "an open file keeps the driver's state after devres runs");
		CHECK(misc->fops->read(&file, (char *)rec, sizeof(rec[0]), NULL) == -ENODEV,
		      "read on that file still answers -ENODEV");
		misc->fops->release(NULL, &file);
		CHECK(cosim_kfrees == frees + 1, "the last close frees it");
	}
	{
		u8 rd[3] = { UNO_REG_CTRL >> 8, UNO_REG_CTRL & 0xff, 0 }, v[4];

		cosim_spi(rd, 3, v, 4);
		CHECK(v[3] == (UNO_CTRL_CAN_STB_A | UNO_CTRL_CAN_STB_B), "outputs left safe: sensors off, CAN in standby, cameras in reset");
	}
out:
	fputc('Z', cmd);
	fflush(cmd);
	printf("%d records, %d interrupts, %lu SPI transfers\n", nrec, irq_runs, spi_transfers);
	if (failures)
		printf("FAILED: %d of %d checks\n", failures, checks);
	else
		printf("PASS: %d checks\n", checks);
	return failures != 0;
}
