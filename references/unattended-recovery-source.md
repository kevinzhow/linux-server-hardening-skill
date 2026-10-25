---
name: linux-server-hardening
description: Make a Linux box survive unattended — panic auto-recovery, crash forensics that actually work, boot paths that cannot stall, and how to prove each recovery path with a real fault injection. Use this whenever a machine "went offline", "hung", "froze", "died overnight", needed a manual power cycle, or whenever setting up a mini PC, NUC, homelab node, or any host nobody is sitting in front of. Also use it before enabling kdump, before trusting a watchdog, or when someone asks why a server did not reboot itself after crashing.
---

# Keeping an unattended Linux box alive

A server that nobody watches fails differently from a desktop. The distro
defaults are tuned for a human at the console, and several of them turn a
30-second incident into a multi-day outage. This skill is the checklist, the
reasoning behind each item, and — most importantly — how to verify the recovery
path really works instead of assuming it does.

The source notes came from investigations of Intel Lunar Lake mini PCs. Treat
hardware-specific observations as case evidence, not guarantees for other hosts.

## Scope and authorization

Start with read-only diagnosis. Loading this skill does not authorize host
configuration changes, service shutdowns, reboots, or intentional crashes. Follow
the user's authorized scope. A requested copy or review of this skill does not
include applying its settings. Before an intentional panic test, obtain explicit
authorization for the named machine and service interruption, and establish a
recovery path. Preserve configuration backups and record rollback steps.

This Runsee copy was adapted from `swiftwire/skills/linux-server-hardening`.
It guides host operations; its presence does not mean Runsee Probe implements
these checks or has applied the settings to any machine.

## Start by finding out what actually happened

Before changing anything, establish whether the machine *stopped* or the
*network* stopped. They look identical from outside and have nothing in common.

```bash
journalctl --list-boots        # a hard gap between one boot's last entry and
                               # the next boot's first = the machine stopped
```

If the previous boot's log just truncates mid-line with no shutdown sequence —
no `Starting Power-Off`, no unmounts, no `Reached target shutdown` — the box
died where it stood. Network problems never stop journald from writing.

Corroborate with two independent tells:

```bash
journalctl -b 0 -k | grep -i 'orphan cleanup\|recovery'   # unclean unmount
sudo smartctl -a /dev/nvme0 | grep -i 'Unsafe Shutdowns'  # counts abrupt stops
```

**What logs cannot tell you:** a power cut and a kernel hang leave *exactly* the
same evidence — truncated journal, orphan cleanup, unsafe-shutdown increment. The
only thing that separates them is what the machine looked like on site: dark, or
powered-on-but-frozen. Ask. Guessing here sends you down the wrong road entirely
(chasing wall sockets when the real bug is in a driver).

## Where crash evidence actually lives

`/sys/fs/pstore` is usually **empty and that means nothing** —
`systemd-pstore.service` moves its contents at boot and clears it. Look here:

```bash
sudo ls -la /var/lib/systemd/pstore/*/            # one dir per crash
sudo cat /var/lib/systemd/pstore/*/*/dmesg.txt    # reassembled dmesg tail
```

On UEFI systems `efi_pstore` registers automatically and captures the panic
message plus stack trace into NVRAM. It is small (a few KB, sometimes truncated
mid-trace) but it survives, needs no configuration, and in practice it is the
thing that solves the case. Check it before building anything fancier.

## Do not run kdump unless you have proven it works

kdump is the textbook answer for kernel forensics, and on the wrong hardware it
is a liability rather than an upgrade. The reason is the order inside `panic()`:

```
panic()
  ├─ __crash_kexec()   ← jumps into the capture kernel; never returns
  ├─ kmsg_dump()       ← pstore capture: now unreachable
  └─ panic_timeout     ← auto-reboot: now unreachable
```

kexec runs **first**. If the jump succeeds but the capture kernel then hangs —
which is common, because it inherits every device mid-DMA with no firmware reset,
which is exactly what `reset_devices nr_cpus=1 irqpoll usbcore.nousb` on its
command line is patching around — control never comes back. You lose the
automatic reboot *and* the pstore record you would otherwise have had.

So a broken kdump does not degrade gracefully. It degrades catastrophically, and
it does so silently, on a code path that runs approximately never.

```bash
cat /sys/kernel/kexec_crash_loaded    # 1 = armed. Have you tested it?
```

Disarm live, no reboot required:

```bash
sudo systemctl stop kdump-tools       # runs kexec -p -u
sudo systemctl disable kdump-tools
sudo systemctl mask kdump-tools       # stop alone is undone by the next boot
```

Only trust kdump on a given machine after a real panic produced a real dump
directory under `/var/crash`. If it produced nothing, remove it and rely on
`panic_timeout` + `efi_pstore`, which are simpler and verifiable.

## The recovery settings

```ini
# /etc/sysctl.d/99-hang-recovery.conf
kernel.panic = 10             # default 0 = halt forever, keeping the oops on a
                              # screen nobody is looking at
kernel.hardlockup_panic = 1   # a CPU spinning with interrupts off is not coming back
kernel.panic_on_oops = 1      # do not limp along in a known-corrupt state
kernel.panic_on_rcu_stall = 1
```

`kernel.panic = 0` is the upstream default for real reasons — it preserves the
panic screen for a human, and it avoids an infinite fast reboot loop if the crash
happens early in boot. Both reasons evaporate when nobody is in the room. Cloud
images generally override it; self-installed machines usually do not, which is
why this bites homelab and edge deployments specifically.

**Deliberately leave off:** `softlockup_panic` and `hung_task_panic`. They fire
on healthy machines under heavy IO or a slow NFS/USB mount, and rebooting a
working server is worse than the problem they solve.

## Do not configure a watchdog you do not have

systemd's `RuntimeWatchdogSec` and `RebootWatchdogSec` drive `/dev/watchdog`.
With no such device they are inert — configured, reported back by
`systemctl show`, and doing absolutely nothing. Check for the device, not the
setting:

```bash
ls /sys/class/watchdog/ /dev/watchdog    # empty + missing = no hardware watchdog
```

Two things commonly deny you one on recent consumer boards: `lpc_ich` has no PCI
ID for a new PCH (so it never creates the platform device `iTCO_wdt` binds to),
and the firmware ships no ACPI `WDAT` table (so `wdat_wdt` has nothing either).
Both are silent — the module loads with refcount 0 and no dmesg output.

```bash
lsmod | grep -c iTCO_wdt                       # loaded but bound to nothing?
ls /sys/firmware/acpi/tables/WDAT 2>/dev/null  # absent on many consumer boards
```

When there is no hardware watchdog, `kernel.panic` is your only automatic
recovery, which raises the stakes on the kdump point above. A hang that never
reaches `panic()` is unrecoverable without out-of-band power — plan for a smart
plug or an IP-KVM on anything you cannot physically reach.

## Boot paths that can stall forever

Auto-reboot is worthless if the machine then waits for a keypress.

```ini
# /etc/default/grub
GRUB_RECORDFAIL_TIMEOUT=0   # after an unclean shutdown GRUB otherwise pauses
                            # (30s on current Ubuntu; historically indefinitely)
```

```bash
# verify what was actually generated, not what you configured
sudo grep -A2 'if \[ "${recordfail}" = 1 \]' /boot/grub/grub.cfg
```

In `/etc/fstab`, consider `nofail` for optional mounts whose absence is safe.
Do not apply it indiscriminately to service-critical data mounts: a service could
start against the underlying directory on the root filesystem. Define dependency
and mount checks for those services before changing boot behavior.

```
UUID=…  /boot/efi  vfat  defaults,nofail  0 2
/swapfile  swap  swap  defaults,nofail  0 0
```

Also consider `DefaultTimeoutStopSec=30s` in
`/etc/systemd/system.conf.d/`. It will not save a truly hung shutdown — only a
hardware watchdog does that — but it stops one stuck unit from holding the
machine in a half-dead state for 90 seconds per unit.

## Storage firmware: the idle-panic pattern

DRAM-less SSDs built on reference designs (Phison and friends), especially the
unbranded ones bundled with mini PCs, are a recurring source of kernel panics
that strike an *idle* machine:

```
BUG: kernel NULL pointer dereference
Comm: swapper/N              ← the idle task
RIP: blk_mq_complete_request_remote
 <IRQ>  nvme_poll_cq ← nvme_irq
 <TASK> cpuidle_enter_state ← do_idle
Kernel panic - not syncing: Fatal exception in interrupt
```

This stack is consistent with an NVMe completion-path failure, but alone does
not prove a firmware defect or an APST cause. Compare previous-boot evidence,
controller/firmware versions, and known kernel issues. For a suspected APST
interaction, disabling autonomous power-state transitions is a mitigation to
trial on the affected host, with a saved boot configuration and rollback path:

```
nvme_core.default_ps_max_latency_us=0   # add to GRUB_CMDLINE_LINUX_DEFAULT
```

Cost: disabling APST can increase idle power consumption. The power-state table
from `smartctl -c /dev/nvme0` describes rated states; measure before/after power
and stability rather than treating that table as measured savings. Preserve other
boot arguments and verify the effective setting after the authorized reboot.

Check wear, spare capacity, and media/data-integrity counters, but do not treat
healthy SMART counters as proof of healthy NAND or a firmware root cause. Check
`fwupdmgr get-releases` and vendor firmware channels where available. Compare
controller and firmware identities when considering a replacement drive.

## Prove it, with a real fault

Configuration review is not verification. Both kdump failures described above
looked perfect on paper — service enabled and active, `kexec_crash_loaded=1`,
hundreds of gigabytes free — and captured nothing.

```bash
# from another machine, record the boot id first
ssh host 'cat /proc/sys/kernel/random/boot_id'
ssh host 'sync; sudo sh -c "echo c > /proc/sysrq-trigger"'
```

Judge the result by **`boot_id` having changed** and by whether the expected
artifact appeared (`/var/crash` for kdump, `/var/lib/systemd/pstore` otherwise).

Never judge by ping. A human power-cycling the box is indistinguishable from
self-recovery to a ping loop, and if anyone else is touching the machine you will
record a success that never happened. This is an easy and embarrassing mistake to
make repeatedly.

Run the test on a machine with out-of-band power control, or one you can walk to.
A correctly configured box recovers in well under a minute: panic → 10 s timeout →
reboot → sshd.

## Scripting these changes over SSH

Two traps will silently corrupt the work if you drive this from a script.

`sudo -S` reads the password from stdin, so any redirect on the same command
wins and the password pipe loses:

```bash
echo "$PW" | sudo -S tee /etc/sysctl.d/99.conf <<EOF   # BROKEN: sudo eats the
...                                                     # heredoc as the password
EOF
```

Write the file as the unprivileged user first, then move it:

```bash
T=$(mktemp); cat > "$T" <<'EOF'
...
EOF
echo "$PW" | sudo -S cp "$T" /etc/sysctl.d/99.conf && rm -f "$T"
```

The same collision breaks `sudo cmd < file` and any tool that wants stdin. When
a command genuinely needs stdin — `agent join --stdin`, for instance — prime the
sudo credential first with a throwaway call, then use `sudo -n` so nothing reads
the password pipe.

Second: after editing `/etc/fstab` run `findmnt --verify` and
`systemctl daemon-reload`, and confirm the machine actually boots before walking
away. An fstab mistake on a remote unattended host is the one change here that
can cost you a site visit.