/* Smoke test for the C API image: link against libunomsg_capi.so and ask it what it is. Run at
 * boot by the QEMU validation image (S99unotest), and by src/os/unomsg/build.sh after staging.
 * Exit status 0 means the library resolved and reports a version. */
#include <stdio.h>

#include "unomsg.h"

int main(void)
{
	const char *version = unomsg_version();

	if (!version || !*version)
		return 1;
	printf("unomsg %s, protocol %u\n", version, unomsg_protocol_version());
	return 0;
}
