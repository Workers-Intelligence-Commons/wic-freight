"""The calls of the kernel a program in the sandbox may not make: a filter
bwrap loads right before the program starts, which it and its children keep.
A call refused gives an error, as on a kernel without it, and ends nothing.

Refused are the calls that make or enter a namespace, mount, load code into
the kernel, reach its keys (a session's keys are of no namespace) or watch
it, the interfaces no program of the freight needs and through which
kernels were often broken (io_uring, userfaultfd), and every kind of socket
but those of the program's own machine and network: AF_VSOCK reaches the
host of a virtual machine whatever the network namespace.

    program(machine)    the filter as the kernel reads it, None for a machine whose numbers are not known here
"""

import errno
import struct

LOAD, EQUAL, AT_LEAST, ANY_BIT, RETURN = 0x20, 0x15, 0x35, 0x45, 0x06  # the instructions used
ALLOW, REFUSE = 0x7FFF0000, 0x00050000  # what a filter answers; REFUSE | an errno
NUMBER, MACHINE, FIRST = 0, 4, 16  # where the kernel puts the call's number, the machine's and the first argument
SOCKETS = (1, 2, 10, 16)  # AF_UNIX, AF_INET, AF_INET6, AF_NETLINK
# the flags of clone that make a namespace: mount, cgroup, host name, IPC, user, process, network
NAMESPACES = 0x00020000 | 0x02000000 | 0x04000000 | 0x08000000 | 0x10000000 | 0x20000000 | 0x40000000
X32 = 0x40000000  # from which x86-64 numbers the calls of another table

# {name: (its number on x86-64, on aarch64)}
REFUSED = {
    "unshare": (272, 97), "setns": (308, 268), "mount": (165, 40), "umount2": (166, 39), "pivot_root": (155, 41),
    "open_tree": (428, 428), "move_mount": (429, 429), "fsopen": (430, 430), "fsconfig": (431, 431),
    "fsmount": (432, 432), "fspick": (433, 433), "mount_setattr": (442, 442), "open_tree_attr": (467, 467),
    "keyctl": (250, 219), "add_key": (248, 217), "request_key": (249, 218),
    "bpf": (321, 280), "perf_event_open": (298, 241), "userfaultfd": (323, 282),
    "io_uring_setup": (425, 425), "io_uring_enter": (426, 426), "io_uring_register": (427, 427),
    "kexec_load": (246, 104), "kexec_file_load": (320, 294), "init_module": (175, 105), "finit_module": (313, 273),
    "delete_module": (176, 106), "reboot": (169, 142), "swapon": (167, 224), "swapoff": (168, 225),
    "acct": (163, 89), "syslog": (103, 116), "quotactl": (179, 60), "quotactl_fd": (443, 443),
    "name_to_handle_at": (303, 264), "open_by_handle_at": (304, 265), "fanotify_init": (300, 262),
}
CLONE, CLONE3, SOCKET = (56, 220), (435, 435), (41, 198)
KEYCTL = REFUSED["keyctl"]
MACHINES = {"x86_64": (0xC000003E, 0), "aarch64": (0xC00000B7, 1), "arm64": (0xC00000B7, 1)}  # AUDIT_ARCH, column


def _one(code: int, value: int, then: int = 0, other: int = 0) -> bytes:
    """An instruction; then and other are how many instructions to skip when it holds, and when it does not."""
    return struct.pack("<HBBI", code, then, other, value)


def _refuse(error: int) -> bytes:
    return _one(RETURN, REFUSE | error)


def program(machine: str) -> bytes | None:
    if machine not in MACHINES:
        return None
    known, column = MACHINES[machine]
    made = [_one(LOAD, MACHINE), _one(EQUAL, known, 1, 0), _refuse(errno.ENOSYS), _one(LOAD, NUMBER)]
    if column == 0:
        made += [_one(AT_LEAST, X32, 0, 1), _refuse(errno.ENOSYS)]
    for numbers in REFUSED.values():
        made += [_one(EQUAL, numbers[column], 0, 1), _refuse(errno.EPERM)]
    # clone3 takes its flags in memory, which a filter cannot read: C libraries then use clone
    made += [_one(EQUAL, CLONE3[column], 0, 1), _refuse(errno.ENOSYS)]
    made += [_one(EQUAL, CLONE[column], 0, 4), _one(LOAD, FIRST), _one(ANY_BIT, NAMESPACES, 0, 1),
             _refuse(errno.EPERM), _one(RETURN, ALLOW)]
    made += [_one(EQUAL, SOCKET[column], 0, 3 + len(SOCKETS)), _one(LOAD, FIRST)]
    made += [_one(EQUAL, one, len(SOCKETS) - at, 0) for at, one in enumerate(SOCKETS)]
    made += [_refuse(errno.EAFNOSUPPORT), _one(RETURN, ALLOW)]
    return b"".join([*made, _one(RETURN, ALLOW)])
