// SPDX-License-Identifier: GPL-2.0
/* Print event records from the capture board:  uno_dump [/dev/uno_capture0] */
#include <fcntl.h>
#include <stdio.h>
#include <unistd.h>

#include "uno_capture.h"

int main(int argc, char **argv)
{
	static const char *const name[] = {
		"?", "uart", "can", "ultrasonic", "imu", "gpio", "frame"
	};
	const char *path = argc > 1 ? argv[1] : "/dev/uno_capture0";
	struct uno_event ev[64];
	int fd = open(path, O_RDONLY);
	ssize_t got;

	if (fd < 0) {
		perror(path);
		return 1;
	}
	while ((got = read(fd, ev, sizeof(ev))) > 0) {
		if (got % (ssize_t)sizeof(ev[0])) {
			fprintf(stderr, "%s: a partial record (%zd bytes)\n", path, got);
			return 1;
		}
		for (unsigned int i = 0; i < got / sizeof(ev[0]); i++) {
			const struct uno_event *e = &ev[i];

			printf("%llu.%09llu %s%u id %#x flags %#x:",
			       (unsigned long long)(e->timestamp_ns / 1000000000),
			       (unsigned long long)(e->timestamp_ns % 1000000000),
			       name[e->source <= UNO_SRC_FRAME ? e->source : 0],
			       e->channel, e->id, e->flags);
			for (unsigned int k = 0; k < e->len && k < UNO_DATA_MAX; k++)
				printf(" %02x", e->data[k]);
			putchar('\n');
		}
	}
	if (got < 0)
		perror("read");
	return got < 0;
}
