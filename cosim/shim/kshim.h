/* SPDX-License-Identifier: GPL-2.0 */
/*
 * A user-space stand-in for the kernel interfaces src/kernel/uno_capture.c uses, so the driver
 * source compiles UNMODIFIED and runs against the FPGA logic in a simulator (cosim/harness.c).
 *
 * It is deliberately thin. SPI transfers go to the simulated pins; the interrupt is the simulated
 * HOST_IRQ_N line; sleeping advances simulated time. Locks are no-ops because the harness is one
 * thread, which means this run says nothing about races: those are the code review's job.
 */
#ifndef KSHIM_H
#define KSHIM_H

#include <ctype.h>
#include <errno.h>
#include <limits.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>

#ifndef EOPNOTSUPP
#define EOPNOTSUPP 95
#endif
#define ERESTARTSYS 512

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef uint8_t __u8;
typedef uint32_t __u32;
typedef uint64_t __u64;
typedef u32 __be32;
typedef u32 __le32;
typedef u64 __le64;
typedef unsigned int __poll_t;
typedef int irqreturn_t;
typedef struct { int counter; } atomic_t;
#define __user
#define __force
#define GFP_KERNEL 0
#define HZ 1000
#define PAGE_SIZE 4096
#define KBUILD_MODNAME "uno_capture"
#define THIS_MODULE NULL
#define LINUX_VERSION_CODE 0x050f00
#define KERNEL_VERSION(a, b, c) (((a) << 16) + ((b) << 8) + (c))

#define BIT(n) (1UL << (n))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define min_t(t, a, b) ((t)(a) < (t)(b) ? (t)(a) : (t)(b))
#define container_of(p, type, member) ((type *)((char *)(p) - offsetof(type, member)))
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, v) ((x) = (v))
#define IS_ERR(p) ((unsigned long)(p) >= (unsigned long)-4095)
#define ERR_PTR(e) ((void *)(long)(e))
#define PTR_ERR(p) ((long)(p))

/* the simulated host is little endian, like the processor on the compute board */
static inline u32 be32_to_cpu(u32 v) { return __builtin_bswap32(v); }
#define le32_to_cpu(v) ((u32)(v))
#define le64_to_cpu(v) ((u64)(v))

/* ---- what the harness provides (cosim/harness.c) ---- */
int cosim_spi(const u8 *tx, unsigned int ntx, u8 *rx, unsigned int nrx);
void cosim_sleep_us(unsigned long us);
int cosim_irq_pump(void);              /* run the handler if the line is low; 1 if it ran */
extern unsigned long jiffies;
void cosim_log(const char *level, const char *fmt, ...);

/* ---- devices and logging ---- */
struct attribute { const char *name; };
struct attribute_group { struct attribute **attrs; };
struct device { void *drvdata; const char *name; struct device *parent; };
struct device_attribute {
	struct attribute attr;
	long (*show)(struct device *, struct device_attribute *, char *);
	long (*store)(struct device *, struct device_attribute *, const char *, size_t);
};
#define DEVICE_ATTR_RW(n) struct device_attribute dev_attr_##n = \
	{ { #n }, n##_show, n##_store }
#define DEVICE_ATTR_RO(n) struct device_attribute dev_attr_##n = { { #n }, n##_show, NULL }
#define ATTRIBUTE_GROUPS(n) \
	static const struct attribute_group n##_group = { .attrs = n##_attrs }; \
	static const struct attribute_group *n##_groups[] = { &n##_group, NULL }

static inline void *dev_get_drvdata(struct device *d) { return d->drvdata; }
static inline const char *dev_name(struct device *d) { return d->name; }
#define dev_err_ratelimited(d, ...) cosim_log("err", __VA_ARGS__)
#define dev_warn_ratelimited(d, ...) cosim_log("warn", __VA_ARGS__)
#define dev_warn(d, ...) cosim_log("warn", __VA_ARGS__)
#define dev_info(d, ...) cosim_log("info", __VA_ARGS__)
#define dev_err_probe(d, e, ...) (cosim_log("probe", __VA_ARGS__), (e))
static inline void *devm_kzalloc(struct device *d, size_t n, int f) { return calloc(1, n); }
static inline void *devm_kcalloc(struct device *d, size_t n, size_t s, int f) { return calloc(n, s); }
char *devm_kasprintf(struct device *d, int f, const char *fmt, ...);
/* kzalloc/kfree are counted so the harness can see when the driver's structure is freed */
extern int cosim_kfrees;
static inline void *kzalloc(size_t n, int f) { return calloc(1, n); }
static inline void kfree(const void *p) { if (p) cosim_kfrees++; free((void *)p); }
int devm_add_action_or_reset(struct device *d, void (*fn)(void *), void *data);
void cosim_devres_release(void);	/* what the driver core does after remove() */
static inline const char *skip_spaces(const char *s) { while (isspace((unsigned char)*s)) s++; return s; }
static inline int hex_to_bin(unsigned char c)
{
	if (c >= '0' && c <= '9') return c - '0';
	c = tolower(c);
	return c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
}
int sysfs_emit(char *buf, const char *fmt, ...);
#define sysfs_emit_at(buf, at, ...) sysfs_emit((buf) + (at), __VA_ARGS__)
int scnprintf(char *buf, size_t size, const char *fmt, ...);
int kstrtou32(const char *s, unsigned int base, u32 *res);
int kstrtobool(const char *s, bool *res);

/* ---- locks, atomics, bits: one thread, so these only keep the bookkeeping ---- */
struct mutex { int held; };
static inline void mutex_init(struct mutex *m) { m->held = 0; }
static inline void mutex_lock(struct mutex *m) { m->held++; }
static inline void mutex_unlock(struct mutex *m) { m->held--; }
static inline int mutex_lock_interruptible(struct mutex *m) { m->held++; return 0; }
/* A spinlock is only bookkeeping here: one thread, so it cannot deadlock, and the checks stay
 * about the code's shape rather than about real concurrency. */
struct spinlock { int held; };
typedef struct spinlock spinlock_t;
static inline void spin_lock_init(spinlock_t *l) { l->held = 0; }
static inline void spin_lock(spinlock_t *l) { l->held++; }
static inline void spin_unlock(spinlock_t *l) { l->held--; }
static inline unsigned long spin_lock_irqsave(spinlock_t *l, unsigned long f) { l->held++; return f; }
static inline void spin_unlock_irqrestore(spinlock_t *l, unsigned long f) { (void)f; l->held--; }
static inline void atomic_set(atomic_t *a, int v) { a->counter = v; }
static inline int atomic_read(atomic_t *a) { return a->counter; }
static inline void atomic_inc(atomic_t *a) { a->counter++; }
static inline int atomic_inc_return(atomic_t *a) { return ++a->counter; }
static inline int atomic_dec_and_test(atomic_t *a) { return --a->counter == 0; }
struct kref { atomic_t refcount; };
static inline void kref_init(struct kref *k) { atomic_set(&k->refcount, 1); }
static inline void kref_get(struct kref *k) { atomic_inc(&k->refcount); }
static inline int kref_put(struct kref *k, void (*release)(struct kref *))
{
	if (!atomic_dec_and_test(&k->refcount)) return 0;
	release(k);
	return 1;
}
/* ida: the lowest free id, up to 64 of them */
struct ida { unsigned long long used; };
#define DEFINE_IDA(n) struct ida n = { 0 }
static inline int ida_alloc(struct ida *ida, int f)
{
	int i;

	for (i = 0; i < 64; i++)
		if (!(ida->used & (1ULL << i))) { ida->used |= 1ULL << i; return i; }
	return -ENOSPC;
}
static inline void ida_free(struct ida *ida, int id) { ida->used &= ~(1ULL << id); }
static inline int test_and_set_bit(int n, unsigned long *w)
{
	int old = !!(*w & BIT(n));

	*w |= BIT(n);
	return old;
}
static inline void clear_bit(int n, unsigned long *w) { *w &= ~BIT(n); }

/* ---- time ---- */
static inline void msleep(unsigned int ms) { cosim_sleep_us(1000UL * ms); }
static inline void usleep_range(unsigned long lo, unsigned long hi) { cosim_sleep_us(lo); }
static inline unsigned long msecs_to_jiffies(unsigned int ms) { return ms; }
#define time_before(a, b) ((long)((a) - (b)) < 0)

/* ---- wait queues: waiting means letting the simulated interrupt run ---- */
typedef struct { int unused; } wait_queue_head_t;
static inline void init_waitqueue_head(wait_queue_head_t *w) { }
static inline void wake_up_interruptible(wait_queue_head_t *w) { }
static inline void wake_up_interruptible_all(wait_queue_head_t *w) { }
#define wait_event_interruptible(wq, cond) ({				\
	int __ret = 0, __idle = 0;					\
	while (!(cond)) {						\
		if (cosim_irq_pump()) { __idle = 0; continue; }		\
		if (++__idle > 400) { __ret = -ERESTARTSYS; break; }	\
		cosim_sleep_us(50);					\
	}								\
	__ret; })
struct completion { int done; };
static inline void init_completion(struct completion *c) { c->done = 0; }
static inline void complete(struct completion *c) { c->done = 1; }
static inline unsigned long wait_for_completion_timeout(struct completion *c, unsigned long t)
{
	return c->done ? 1 : 0;
}

/* ---- kfifo: a typed ring, the three operations the driver uses ---- */
#define DECLARE_KFIFO_PTR(name, type) \
	struct { type *buf; unsigned int in, out, size; } name
#define kfifo_alloc(f, n, gfp) ({ (f)->size = (n); (f)->in = (f)->out = 0;	\
	(f)->buf = calloc((n), sizeof(*(f)->buf)); (f)->buf ? 0 : -ENOMEM; })
#define kfifo_free(f) do { free((f)->buf); (f)->buf = NULL; } while (0)
#define kfifo_is_empty(f) ((f)->in == (f)->out)
#define kfifo_put(f, v) ({ int __ok = (f)->in - (f)->out < (f)->size;		\
	if (__ok)								\
		(f)->buf[(f)->in++ % (f)->size] = (v);				\
	__ok; })
#define kfifo_to_user(f, to, len, copied) ({ unsigned int __n = 0;		\
	size_t __sz = sizeof(*(f)->buf);					\
	while ((f)->in != (f)->out && (__n + 1) * __sz <= (len)) {		\
		memcpy((char *)(to) + __n * __sz, &(f)->buf[(f)->out++ % (f)->size], __sz); \
		__n++; }							\
	*(copied) = __n * __sz; 0; })

/* ---- files ---- */
struct inode { int unused; };
struct file { void *private_data; unsigned int f_flags; };
struct poll_table_struct { int unused; };
typedef struct poll_table_struct poll_table;
static inline void poll_wait(struct file *f, wait_queue_head_t *w, poll_table *p) { }
static inline int stream_open(struct inode *i, struct file *f) { return 0; }
static inline unsigned long copy_from_user(void *to, const void *from, unsigned long n)
{
	memcpy(to, from, n);
	return 0;
}
#ifndef O_NONBLOCK
#define O_NONBLOCK 04000
#endif
#define EPOLLIN 0x001
#define EPOLLOUT 0x004
#define EPOLLWRNORM 0x100
#define EPOLLERR 0x008
#define EPOLLHUP 0x010
#define EPOLLRDNORM 0x040
struct file_operations {
	void *owner;
	int (*open)(struct inode *, struct file *);
	int (*release)(struct inode *, struct file *);
	long (*read)(struct file *, char *, size_t, loff_t *);
	long (*write)(struct file *, const char *, size_t, loff_t *);
	__poll_t (*poll)(struct file *, poll_table *);
};
#define MISC_DYNAMIC_MINOR 255
struct miscdevice { int minor; const char *name; const struct file_operations *fops; struct device *parent; };
int misc_register(struct miscdevice *m);
void misc_deregister(struct miscdevice *m);

/* ---- interrupts and work ---- */
#define IRQ_HANDLED 1
#define IRQF_ONESHOT 0
int devm_request_threaded_irq(struct device *d, int irq, void *hard, irqreturn_t (*thread)(int, void *),
			      unsigned long flags, const char *name, void *data);
void devm_free_irq(struct device *d, int irq, void *data);
void disable_irq(int irq);
void disable_irq_nosync(int irq);
void enable_irq(int irq);
struct work_struct { void (*fn)(struct work_struct *); int pending; };
#define INIT_WORK(w, f) do { (w)->fn = (f); (w)->pending = 0; } while (0)
void schedule_work(struct work_struct *w);
void cancel_work_sync(struct work_struct *w);
/* delayed work: the pump runs it once `due` jiffies have passed (sleeping advances jiffies) */
struct delayed_work { struct work_struct work; unsigned long due; int queued; };
#define INIT_DELAYED_WORK(w, f) do { INIT_WORK(&(w)->work, f); (w)->due = 0; (w)->queued = 0; } while (0)
bool schedule_delayed_work(struct delayed_work *w, unsigned long delay);
bool cancel_delayed_work_sync(struct delayed_work *w);

/* ---- GPIO lines the device tree names: the harness owns them and models what they are wired to ---- */
enum gpiod_flags { GPIOD_IN, GPIOD_OUT_LOW, GPIOD_OUT_HIGH };
struct gpio_desc { const char *name; int value; };
struct gpio_desc *devm_gpiod_get_optional(struct device *d, const char *name, enum gpiod_flags flags);
void gpiod_set_value_cansleep(struct gpio_desc *g, int value);
int gpiod_get_value_cansleep(const struct gpio_desc *g);

/* ---- SPI ---- */
#define SPI_MODE_0 0
struct spi_device { struct device dev; int mode, bits_per_word, irq; u32 max_speed_hz; };
static inline int spi_setup(struct spi_device *s) { return 0; }
static inline void spi_set_drvdata(struct spi_device *s, void *d) { s->dev.drvdata = d; }
static inline void *spi_get_drvdata(struct spi_device *s) { return s->dev.drvdata; }
static inline int spi_write_then_read(struct spi_device *s, const void *tx, unsigned int ntx,
				      void *rx, unsigned int nrx)
{
	return cosim_spi(tx, ntx, rx, nrx);
}
struct of_device_id { const char *compatible; };
struct spi_device_id { const char *name; };
struct device_driver { const char *name; const struct of_device_id *of_match_table;
	const struct attribute_group **dev_groups; };
struct spi_driver {
	struct device_driver driver;
	const struct spi_device_id *id_table;
	int (*probe)(struct spi_device *);
	int (*remove)(struct spi_device *);
	void (*shutdown)(struct spi_device *);
};
#define MODULE_DEVICE_TABLE(a, b)
#define MODULE_DESCRIPTION(s)
#define MODULE_LICENSE(s)
#define module_spi_driver(d) struct spi_driver *cosim_driver = &d

/* ---- GPIO ---- */
#define GPIO_LINE_DIRECTION_OUT 0
#define GPIO_LINE_DIRECTION_IN 1
struct gpio_chip {
	const char *label; struct device *parent; void *owner; int base, ngpio; bool can_sleep;
	int (*get)(struct gpio_chip *, unsigned int);
	void (*set)(struct gpio_chip *, unsigned int, int);
	int (*get_direction)(struct gpio_chip *, unsigned int);
	int (*direction_input)(struct gpio_chip *, unsigned int);
	int (*direction_output)(struct gpio_chip *, unsigned int, int);
	void *data;
};
int devm_gpiochip_add_data(struct device *d, struct gpio_chip *gc, void *data);
static inline void *gpiochip_get_data(struct gpio_chip *gc) { return gc->data; }

/* ---- I2C: the bit-banging algorithm is implemented in the harness on the driver's callbacks ---- */
struct i2c_algo_bit_data {
	void *data;
	void (*setsda)(void *, int);
	void (*setscl)(void *, int);
	int (*getsda)(void *);
	int (*getscl)(void *);
	int udelay;
	unsigned long timeout;
};
struct i2c_adapter { void *owner; void *algo_data; struct device dev; char name[48]; };
struct i2c_board_info { char type[20]; u16 addr; };
#define I2C_BOARD_INFO(t, a) .type = t, .addr = (a)
struct i2c_client { char type[20]; u16 addr; struct i2c_adapter *adapter; };
union i2c_smbus_data { u8 byte; };
#define I2C_SMBUS_READ 1
#define I2C_SMBUS_BYTE 1
#define I2C_SMBUS_BYTE_DATA 2
int i2c_bit_add_bus(struct i2c_adapter *a);
void i2c_del_adapter(struct i2c_adapter *a);
struct i2c_client *i2c_new_client_device(struct i2c_adapter *a, const struct i2c_board_info *info);
void i2c_unregister_device(struct i2c_client *c);
int i2c_smbus_xfer(struct i2c_adapter *a, u16 addr, unsigned short flags, char rw, u8 cmd, int size,
		   union i2c_smbus_data *data);

/* ---- a second driver in the build (uno_can.c): exports, and the platform device it binds to ---- */
#define EXPORT_SYMBOL_GPL(s)
#define MODULE_ALIAS(s)
#define PLATFORM_DEVID_AUTO (-2)
struct platform_driver;
struct platform_device {
	struct device dev;
	const char *name;
	struct platform_driver *driver;	/* the driver the device bound to, for remove */
};
struct platform_driver {
	struct device_driver driver;
	int (*probe)(struct platform_device *);
	int (*remove)(struct platform_device *);
};
struct platform_device *platform_device_register_data(struct device *parent, const char *name, int id,
						       const void *data, size_t size);
void platform_device_unregister(struct platform_device *pdev);	/* runs the driver's remove */
static inline void platform_set_drvdata(struct platform_device *p, void *d) { p->dev.drvdata = d; }
static inline void *platform_get_drvdata(struct platform_device *p) { return p->dev.drvdata; }
/* More than one platform driver links into this build (uno_can, uno_tty): each registers itself
 * with a constructor, and the harness matches a new device to it by name. */
int cosim_platform_register(struct platform_driver *d);
#define module_platform_driver(d) \
	static void __attribute__((constructor)) cosim_register_ ## d(void) { cosim_platform_register(&d); }

/* ---- tty: the UART driver's side (uno_tty.c). A port's received bytes land in rx[], which the
 * harness reads; no terminal is modelled beyond that. ---- */
struct tty_struct;
struct tty_port;
struct tty_driver;
#define B115200 0010002
#define CS8 0000060
#define CREAD 0000200
#define CLOCAL 0004000
struct ktermios { unsigned long c_cflag; };
extern struct ktermios tty_std_termios;
struct tty_operations {
	int (*install)(struct tty_driver *, struct tty_struct *);
	int (*open)(struct tty_struct *, struct file *);
	void (*close)(struct tty_struct *, struct file *);
	void (*hangup)(struct tty_struct *);
	int (*write)(struct tty_struct *, const u8 *, int);
	unsigned int (*write_room)(struct tty_struct *);
};
struct tty_driver {
	void *owner;
	const char *driver_name, *name;
	int major, type, subtype;
	struct ktermios init_termios;
	void *driver_state;
	const struct tty_operations *ops;
};
struct tty_port {
	struct tty_struct *tty;
	spinlock_t lock;
	u8 rx[4096];
	unsigned int rx_len;
};
struct tty_struct { int index; void *driver_data; struct tty_port *port; };
#define TTY_DRIVER_TYPE_SERIAL 0x0002
#define TTY_DRIVER_REAL_RAW 0x0002
#define TTY_DRIVER_DYNAMIC_DEV 0x0008
#define SERIAL_TYPE_NORMAL 1
static inline struct tty_driver *tty_alloc_driver(unsigned int lines, unsigned long flags)
{ return calloc(1, sizeof(struct tty_driver)); }
static inline void tty_driver_kref_put(struct tty_driver *d) { free(d); }
static inline void tty_set_operations(struct tty_driver *d, const struct tty_operations *o) { d->ops = o; }
extern struct tty_driver *cosim_tty_driver;	/* the registered tty driver, for the harness */
static inline int tty_register_driver(struct tty_driver *d) { cosim_tty_driver = d; return 0; }
static inline void tty_unregister_driver(struct tty_driver *d) { }
static inline struct device *tty_register_device(struct tty_driver *d, unsigned int idx, struct device *dev) { return dev; }
static inline void tty_unregister_device(struct tty_driver *d, unsigned int idx) { }
static inline void tty_port_init(struct tty_port *p) { memset(p, 0, sizeof(*p)); spin_lock_init(&p->lock); }
static inline void tty_port_set_active(struct tty_port *p, bool a) { if (!a) p->tty = NULL; }
static inline void tty_port_tty_hangup(struct tty_port *p, bool check_clocal) { (void)check_clocal; p->tty = NULL; }
static inline void tty_port_destroy(struct tty_port *p) { }
static inline int tty_port_install(struct tty_port *p, struct tty_driver *d, struct tty_struct *t)
{ t->port = p; return 0; }
static inline int tty_port_open(struct tty_port *p, struct tty_struct *t, struct file *f)
{ p->tty = t; return 0; }
static inline void tty_port_close(struct tty_port *p, struct tty_struct *t, struct file *f) { p->tty = NULL; }
static inline void tty_port_hangup(struct tty_port *p) { p->tty = NULL; }
static inline int tty_insert_flip_string(struct tty_port *p, const u8 *s, size_t n)
{
	if (n > sizeof(p->rx) - p->rx_len)
		n = sizeof(p->rx) - p->rx_len;
	memcpy(p->rx + p->rx_len, s, n);
	p->rx_len += n;
	return n;
}
static inline void tty_flip_buffer_push(struct tty_port *p) { }

/* ---- SocketCAN: an interface is a structure the harness looks into; a received frame goes to
 * the harness instead of the network stack ---- */
struct can_frame { u32 can_id; u8 len; u8 pad[3]; u8 data[8]; };
#define CAN_EFF_FLAG 0x80000000U
#define CAN_EFF_MASK 0x1fffffffU
#define CAN_SFF_MASK 0x7ffU
#define CAN_MAX_DLEN 8
#define CAN_RTR_FLAG 0x40000000U
#define CAN_CTRLMODE_LISTENONLY 0x02
enum can_state { CAN_STATE_ERROR_ACTIVE, CAN_STATE_STOPPED = 4 };
struct can_priv {
	struct { u32 freq; } clock;
	struct { u32 bitrate; } bittiming;
	const u32 *bitrate_const;
	unsigned int bitrate_const_cnt;
	enum can_state state;
	u32 ctrlmode, ctrlmode_supported;
};
struct net_device;
struct sk_buff { struct net_device *dev; struct can_frame cf; struct { u64 hwtstamp; } hwts; unsigned char *data; };
typedef int netdev_tx_t;
#define NETDEV_TX_OK 0
struct net_device_ops {
	int (*ndo_open)(struct net_device *);
	int (*ndo_stop)(struct net_device *);
	netdev_tx_t (*ndo_start_xmit)(struct sk_buff *, struct net_device *);
	int (*ndo_change_mtu)(struct net_device *, int);
};
struct net_device {
	char name[16];
	struct { unsigned long rx_packets, rx_bytes, rx_errors, rx_dropped, tx_dropped, tx_packets, tx_bytes,
			 tx_errors, tx_aborted_errors; } stats;
	int stopped;			/* the transmit queue: netif_stop_queue() and netif_wake_queue() */
	const struct net_device_ops *netdev_ops;
	int dev_port, running;		/* running: what netif_running() reports; the harness sets it */
	void *priv;
	struct device *parent;
};
static inline void *netdev_priv(struct net_device *n) { return n->priv; }
static inline struct net_device *alloc_candev(size_t priv, unsigned int echo)
{
	struct net_device *n = calloc(1, sizeof(*n));

	n->priv = calloc(1, priv);
	return n;
}
static inline void free_candev(struct net_device *n) { free(n->priv); free(n); }
int register_candev(struct net_device *n);
void unregister_candev(struct net_device *n);	/* brings the interface down first, as the kernel does */
/* the kernel refuses to open a CAN interface that has no bit rate */
static inline int open_candev(struct net_device *n)
{
	return ((struct can_priv *)n->priv)->bittiming.bitrate ? 0 : -EINVAL;
}
static inline void close_candev(struct net_device *n) { }
static inline int can_set_static_ctrlmode(struct net_device *n, u32 mode)
{
	((struct can_priv *)n->priv)->ctrlmode = mode;
	return 0;
}
int can_change_mtu(struct net_device *n, int mtu);
static inline void netif_start_queue(struct net_device *n) { n->stopped = 0; }
static inline void netif_stop_queue(struct net_device *n) { n->stopped = 1; }
static inline void netif_wake_queue(struct net_device *n) { n->stopped = 0; }
static inline int can_dropped_invalid_skb(struct net_device *n, struct sk_buff *skb) { return 0; }
static inline int netif_running(struct net_device *n) { return n->running; }
#define netdev_err(n, ...) cosim_log("err", __VA_ARGS__)
#define SET_NETDEV_DEV(n, d) ((n)->parent = (d))
#define strscpy(d, s, n) snprintf(d, n, "%s", s)
static inline struct sk_buff *alloc_can_skb(struct net_device *n, struct can_frame **cf)
{
	struct sk_buff *skb = calloc(1, sizeof(*skb));

	skb->dev = n;
	skb->data = (unsigned char *)&skb->cf;
	*cf = &skb->cf;
	return skb;
}
static inline void kfree_skb(struct sk_buff *skb) { free(skb); }
static inline void consume_skb(struct sk_buff *skb) { free(skb); }
#define skb_hwtstamps(skb) (&(skb)->hwts)
#define ns_to_ktime(ns) (ns)
int netif_rx(struct sk_buff *skb);
#define netif_rx_ni netif_rx

#endif
