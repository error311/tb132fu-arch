/* Explicit administrator return from the early/exit ramdisk to original LK.
 * Call only after the owned filesystem/loop transaction has retired. No worker,
 * deadline, diagnostic-error path, watchdog or direct register access.
 */
#include <linux/reboot.h>
#include <stdio.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>

int main(int argc, char **argv)
{
    if (argc == 2 && !strcmp(argv[1], "--help")) {
        puts("bootloader-restart --bootloader (after checked filesystem retirement)");
        return 0;
    }
    if (argc != 2 || strcmp(argv[1], "--bootloader")) {
        fputs("Explicit --bootloader argument required\n", stderr);
        return 2;
    }
    sync();
    syscall(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
            LINUX_REBOOT_CMD_RESTART2, "bootloader");
    perror("normal reboot-to-bootloader request failed");
    return 1;
}
