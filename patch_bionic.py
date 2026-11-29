#!/usr/bin/env python3
"""Let bionic's arc4random work on a kernel without MADV_WIPEONFORK (Linux < 4.14).

usage: patch_bionic.py <lineage source tree>

Android's C library asks the kernel to zero its random number state in forked
children, and aborts if refused. On the phone's 3.18 kernel that crashed init.
With this patch, only when the kernel answers EINVAL, the library checks the
process ID before using the state and zeroes it itself after a fork, which is
what the kernel would have done. Any other error still aborts.

Limit: a descendant that was given the same process ID as the ancestor whose
state it still holds (with no random numbers used in between) is not detected.
"""
import sys

path = sys.argv[1] + "/bionic/libc/upstream-openbsd/android/include/arc4random.h"
text = open(path).read()

def replace(old, new):
    global text
    if text.count(old) != 1:
        sys.exit("BUILD FAILED: arc4random.h has changed; bionic was not patched.")
    text = text.replace(old, new)

replace("""#include <pthread.h>
""", """#include <errno.h>
#include <pthread.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>
""")

replace("""static inline void _rs_forkdetect(void) {
  // Not needed thanks to the MADV_WIPEONFORK below.
}
""", """// Zero unless the kernel lacks MADV_WIPEONFORK. Then it holds the ID of the
// process that owns the random number state.
static long g_arc4random_owner_pid;

// Called with the lock held, before the state is used.
static inline void _rs_forkdetect(void) {
  // With MADV_WIPEONFORK the kernel does this.
  if (g_arc4random_owner_pid == 0) return;
  // Ask the kernel directly so that no cached process ID can be used.
  long pid = syscall(__NR_getpid);
  if (pid != g_arc4random_owner_pid) {
    memset(rs, 0, sizeof(*rs));
    memset(rsx, 0, sizeof(*rsx));
    g_arc4random_owner_pid = pid;
  }
}
""")

replace("""  if (madvise(p, size, MADV_WIPEONFORK) == -1) {
    async_safe_fatal("arc4random data MADV_WIPEONFORK failed: %m");
  }
""", """  if (madvise(p, size, MADV_WIPEONFORK) == -1) {
    if (errno != EINVAL) {
      async_safe_fatal("arc4random data MADV_WIPEONFORK failed: %m");
    }
    // Old kernel: _rs_forkdetect() does the wiping instead.
    g_arc4random_owner_pid = syscall(__NR_getpid);
  }
""")

open(path, "w").write(text)
print("patched bionic arc4random for kernels without MADV_WIPEONFORK")
