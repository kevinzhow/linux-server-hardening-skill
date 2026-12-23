# Unattended recovery and NVMe stability

Distro defaults assume a human watches the console. On a headless Linux host, those defaults turn a brief kernel fault into a multi-day outage.

This guide sets the mandatory NVMe stability and unattended crash recovery baseline for headless Linux servers. It builds on prior field investigations of mini PCs and unattended nodes.

Start with read-only inspection. Reading this guide does not authorize host changes, service restarts, reboots, or intentional panics. Back up every file before you edit it, record rollback steps, and apply only changes the user has authorized for the named host.

## Run the read-only check first

Run the bundled checker without sudo:

```bash
python3 scripts/check_nvme_health.py
```

The checker is read-only and safe for public logs. It inspects the active kernel command line, NVMe and PCIe module parameters, NVMe PCI vendor and device IDs, panic sysctls, `/etc/default/grub.d/` drop-ins, `pstore` directories, and recent kernel log patterns. It does not modify the host or print drive serial numbers, hostnames, IP addresses, raw journal lines, or credentials.

If you need to inspect the same state manually, run these commands on the target host:

```bash
cat /proc/cmdline
cat /sys/module/nvme_core/parameters/default_ps_max_latency_us
cat /sys/module/nvme/parameters/max_host_mem_size_mb
lspci -nn | grep -i nvme
sysctl kernel.panic kernel.panic_on_oops
grep -rn "GRUB_CMDLINE_LINUX_DEFAULT\|GRUB_RECORDFAIL_TIMEOUT" /etc/default/grub /etc/default/grub.d/
ls -la /sys/fs/pstore /var/lib/systemd/pstore 2>/dev/null
```

### Interpret the checker findings

Review each finding code before changing host configuration:

| Finding code | Severity | Meaning | Action |
| --- | --- | --- | --- |
| `nvme_core_hmb_typo` | `fail` | Kernel command line uses `nvme_core.max_host_mem_size_mb=0`, which the kernel silently ignores | Replace it with `nvme.max_host_mem_size_mb=0` in the GRUB source file or drop-in, regenerate GRUB, and reboot when authorized. |
| `nvme_apst_not_disabled` | `fail` | `nvme_core.default_ps_max_latency_us=0` is missing or not active | Add `nvme_core.default_ps_max_latency_us=0` in `/etc/default/grub.d/99-nvme-stability.cfg` using the append rule. |
| `nvme_hmb_not_disabled` | `fail` | `nvme.max_host_mem_size_mb=0` is missing or not active | Add `nvme.max_host_mem_size_mb=0` in `/etc/default/grub.d/99-nvme-stability.cfg` using the append rule. |
| `pcie_aspm_not_disabled` | `fail` | `pcie_aspm=off` is missing or not active | Add `pcie_aspm=off` in `/etc/default/grub.d/99-nvme-stability.cfg` using the append rule. |
| `pcie_port_pm_not_disabled` | `fail` | `pcie_port_pm=off` is missing or not active | Add `pcie_port_pm=off` in `/etc/default/grub.d/99-nvme-stability.cfg` using the append rule. |
| `known_dramless_nvme_controller` | `warning` or `info` | Detected a known DRAM-less controller (`fe19:0001` or `1987:5027`) | Confirm all four NVMe and PCIe stability parameters are active after reboot, and monitor link and timeout logs. |
| `kernel_panic_not_configured` | `fail` | `kernel.panic` is `0` or unset, so the host halts on panic | Set `kernel.panic = 10` in `/etc/sysctl.d/99-hang-recovery.conf` and reload sysctl. |
| `kernel_panic_on_oops_disabled` | `fail` | `kernel.panic_on_oops` is `0`, so the host continues in a corrupt state | Set `kernel.panic_on_oops = 1` in `/etc/sysctl.d/99-hang-recovery.conf` and reload sysctl. |
| `grub_recordfail_timeout_missing` | `fail` | `GRUB_RECORDFAIL_TIMEOUT` is missing or too high for unattended recovery | Set `GRUB_RECORDFAIL_TIMEOUT=5` (or `0`) in `/etc/default/grub.d/99-unattended.cfg`, regenerate GRUB, and verify `/boot/grub/grub.cfg`. |
| `grub_cmdline_dropin_overwrite` | `fail` | A drop-in under `/etc/default/grub.d/` assigns `GRUB_CMDLINE_LINUX_DEFAULT` without preserving `${GRUB_CMDLINE_LINUX_DEFAULT}` | Change the assignment to `${GRUB_CMDLINE_LINUX_DEFAULT} ...` so earlier drop-ins are kept. |
| `pstore_crash_artifacts_present` | `warning` or `fail` | Crash files exist in `/sys/fs/pstore` or `/var/lib/systemd/pstore` | Inspect and archive the crash artifacts before clearing them, and correlate timestamps with `journalctl --list-boots`. |
| `pcie_aer_rxerr_detected` | `fail` or `warning` | Kernel logs contain PCIe AER correctable `RxErr` events | Verify all four stability parameters are active after reboot. If `RxErr` continues, replace the SSD or test another M.2 slot. |
| `pcie_aer_uncorrectable_detected` | `fail` or `warning` | Kernel logs contain PCIe AER uncorrectable errors | Treat as a severe link or device fault. Verify stability parameters, inspect `smartctl` and `lspci`, and plan hardware replacement. |
| `nvme_timeout_or_reset_detected` | `fail` or `warning` | Kernel logs contain NVMe command timeouts or controller resets | Verify all four stability parameters are active after reboot. If timeouts or resets continue, replace the SSD or test another M.2 slot. |
| `nvme_genctr_mismatch_detected` | `fail` or `warning` | Kernel logs report an NVMe generation counter (`genctr`) mismatch | Check for stale completion handling or unexpected resets. Verify stability parameters and check SSD firmware updates. |
| `dmar_fault_detected` | `fail` or `warning` | Kernel logs report IOMMU or `DMAR` DMA remapping faults | Correlate the faulting PCI address (for example `0000:81:00.0`) with `lspci -nn`, confirm HMB is disabled, and check BIOS and firmware updates. |
| `ok` | `ok` | All checked NVMe, PCIe, panic, GRUB, and log health checks passed | Record the baseline. Make no change unless requested. |

## Mandatory NVMe and PCIe stability baseline

Disable NVMe and PCIe power transitions on every headless Linux host. Do not wait for a crash to apply these four parameters:

| Parameter | Purpose |
| --- | --- |
| `nvme_core.default_ps_max_latency_us=0` | Disables NVMe Autonomous Power State Transitions (APST). |
| `nvme.max_host_mem_size_mb=0` | Disables Host Memory Buffer (HMB) allocation from system RAM. |
| `pcie_aspm=off` | Disables PCIe Active State Power Management (ASPM). |
| `pcie_port_pm=off` | Disables PCIe port runtime power management. |

Disabling APST, ASPM, and port PM can increase idle power draw. Check rated power states with `smartctl -c /dev/nvme0` and check firmware updates with `fwupdmgr get-releases` when available.

### Avoid the `nvme_core` host memory buffer trap

The `nvme_core` module owns `default_ps_max_latency_us`. The `nvme` PCI driver module owns `max_host_mem_size_mb`.

Do not write `nvme_core.max_host_mem_size_mb=0`. The kernel accepts unknown module parameters silently with no boot error and no log warning. If you use `nvme_core.max_host_mem_size_mb=0`, HMB stays enabled at the default size.

Always verify the live parameter files after reboot:

- `/sys/module/nvme_core/parameters/default_ps_max_latency_us` must read `0`.
- `/sys/module/nvme/parameters/max_host_mem_size_mb` must read `0`.

### Known DRAM-less controller risks

DRAM-less NVMe drives depend on HMB and aggressive power-state transitions. Two controller IDs carry elevated risk on headless Linux systems:

- `fe19:0001`: TenaFe TC2200 or TC2201
- `1987:5027`: Phison PS5027-E27T

On affected hosts, crashes often strike while the system is idle, showing a stack trace similar to this:

```text
BUG: kernel NULL pointer dereference
Comm: swapper/N
RIP: blk_mq_complete_request_remote
 <IRQ>  nvme_poll_cq
        nvme_irq
 <TASK> cpuidle_enter_state
        do_idle
Kernel panic - not syncing: Fatal exception in interrupt
```

Healthy SMART counters do not rule out controller firmware defects or PCIe link errors. Check wear, spare capacity, and media error counts, and also inspect kernel logs for timeouts, resets, `genctr` mismatches, AER errors, and DMAR faults.

### Distinguish benign AER boot messages from real errors

At boot, the kernel logs an initialization message such as:

```text
pcieport 0000:81:00.0: AER: enabled with IRQ 122
```

That message means PCIe Advanced Error Reporting is active. It is benign and does not indicate a fault.

Treat these log signatures as real errors:

- `AER: Correctable error message received` paired with `RxErr` (receiver signal error on the PCIe link).
- `AER: Uncorrectable` (non-fatal or fatal PCIe error).
- NVMe command timeouts or controller resets (`nvme0`).
- NVMe generation counter (`genctr`) mismatches.
- `DMAR:` DMA remapping faults tied to a PCI address such as `0000:81:00.0`.

### Hardware-replacement reversal criteria

Software tuning does not fix a bad SSD controller, marginal M.2 socket, or degraded PCIe lane. Stop retrying kernel parameter tweaks if either condition persists after booting with `nvme_core.default_ps_max_latency_us=0`, `nvme.max_host_mem_size_mb=0`, `pcie_aspm=off`, and `pcie_port_pm=off` confirmed active:

- `AER: Correctable` errors with `RxErr` continue to appear.
- `nvme` timeouts or controller resets continue to appear.

When that happens, replace the SSD (prefer a DRAM-equipped drive or a controller not listed above) or move the SSD to an alternate M.2 slot to isolate the slot from the drive.

## Configure GRUB drop-ins safely

`grub-mkconfig` (called by `update-grub`) loads `/etc/default/grub` first, then sources `/etc/default/grub.d/*.cfg` in lexicographical order. For example, `50-cloudimg-settings.cfg` runs before `99-nvme-stability.cfg`.

If a drop-in writes `GRUB_CMDLINE_LINUX_DEFAULT="quiet splash ..."`, it overwrites every flag set in `/etc/default/grub` and in earlier drop-ins. Always expand `${GRUB_CMDLINE_LINUX_DEFAULT}` so earlier arguments stay intact.

If an earlier file contains the `nvme_core.max_host_mem_size_mb=0` typo, remove the typo from that file before regenerating GRUB.

Back up existing files first, then write the two drop-ins below on an authorized host.

### NVMe and PCIe stability drop-in

Create `/etc/default/grub.d/99-nvme-stability.cfg`:

```sh
GRUB_CMDLINE_LINUX_DEFAULT="${GRUB_CMDLINE_LINUX_DEFAULT} nvme_core.default_ps_max_latency_us=0 nvme.max_host_mem_size_mb=0 pcie_aspm=off pcie_port_pm=off"
```

### Unattended boot timeout drop-in

After an unclean shutdown, GRUB sets `recordfail=1` and pauses (30 seconds on current Ubuntu releases, or indefinitely on older versions). Set `GRUB_RECORDFAIL_TIMEOUT=5` to leave a short local console window without stalling unattended recovery. Use `GRUB_RECORDFAIL_TIMEOUT=0` if you want zero delay.

Create `/etc/default/grub.d/99-unattended.cfg`:

```sh
GRUB_RECORDFAIL_TIMEOUT=5
```

### Regenerate and verify GRUB

Regenerate the boot configuration and check the generated file, not just the drop-in source:

```bash
sudo update-grub
sudo grep -n 'linux.*vmlinuz' /boot/grub/grub.cfg | head -n 5
sudo grep -A2 'if \[ "${recordfail}" = 1 \]' /boot/grub/grub.cfg
```

On distributions without `update-grub`, run `sudo grub-mkconfig -o /boot/grub/grub.cfg` (or the distribution's UEFI path). Confirm all four stability parameters appear on the kernel command line, `nvme_core.max_host_mem_size_mb` is absent, and the `recordfail` block uses your configured timeout.

## Mandatory panic recovery and pstore verification

The upstream default `kernel.panic = 0` halts the machine forever so a person at a screen can read the trace. A headless server must reboot automatically and save the trace to persistent storage.

Check which keys exist under `/proc/sys/kernel/` before writing the drop-in, because `kernel.hardlockup_panic` requires a kernel built with `CONFIG_HARDLOCKUP_DETECTOR`.

Create `/etc/sysctl.d/99-hang-recovery.conf`:

```ini
kernel.panic = 10
kernel.panic_on_oops = 1
kernel.hardlockup_panic = 1
kernel.panic_on_rcu_stall = 1
```

Leave `kernel.softlockup_panic` and `kernel.hung_task_panic` off (`0`). They can trigger false reboots on healthy hosts under heavy disk I/O or slow network mounts. Also note that `kernel.panic_on_oops = 1` trades availability for state integrity and can cause a reboot loop if a driver oopses early in boot.

Apply and verify the sysctl settings:

```bash
sudo sysctl --system
sysctl kernel.panic kernel.panic_on_oops kernel.hardlockup_panic kernel.panic_on_rcu_stall
```

Confirm `kernel.panic` is greater than `0` and `kernel.panic_on_oops` is `1`.

### Verify `efi_pstore` and inspect crash artifacts

On UEFI hosts, `efi_pstore` writes the kernel panic trace into NVRAM. At boot, `systemd-pstore.service` commonly moves those records into `/var/lib/systemd/pstore` and clears `/sys/fs/pstore`.

Check both directories. Files may be flat, compressed, or kernel-named. Do not assume a `*/dmesg.txt` directory layout:

```bash
lsmod | grep efi_pstore
cat /sys/module/pstore/parameters/backend
sudo ls -la /sys/fs/pstore /var/lib/systemd/pstore
systemctl status systemd-pstore.service --no-pager
```

An empty `pstore` directory does not prove there was no crash. Firmware limits, backend support, or a hang that never reached `panic()` can leave both directories empty.

### Evaluate `kdump` before trusting it

Inside `panic()`, Linux usually runs `__crash_kexec()` before `kmsg_dump()` and `panic_timeout` (subject to `crash_kexec_post_notifiers`). If a capture kernel hangs mid-DMA, the host loses both the `pstore` record and the automatic reboot.

Check whether `kdump` is armed:

```bash
cat /sys/kernel/kexec_crash_loaded
cat /proc/sys/kernel/crash_kexec_post_notifiers
```

Do not disable a tested `kdump` setup that has already written a real dump under `/var/crash`. Mark an untested capture kernel as unverified. On an authorized host with an unverified or broken `kdump`, disarm it so `efi_pstore` and `kernel.panic = 10` handle recovery:

```bash
sudo systemctl stop kdump-tools
sudo systemctl disable kdump-tools
sudo systemctl mask kdump-tools
```

## Check for a real hardware watchdog

systemd's `RuntimeWatchdogSec` and `RebootWatchdogSec` do nothing unless a bound hardware watchdog device exists. Check the device nodes and driver state, not only systemd settings:

```bash
ls -la /dev/watchdog* /sys/class/watchdog/*/identity 2>/dev/null
lsmod | grep -i wdt
ls /sys/firmware/acpi/tables/WDAT 2>/dev/null
```

Consumer boards often omit an ACPI `WDAT` table or use a newer chipset unsupported by `lpc_ich`, leaving `iTCO_wdt` loaded with no bound device. When no hardware watchdog exists, `kernel.panic` is the only automatic recovery mechanism. Plan out-of-band power control (a smart plug or IP-KVM) for hangs that never reach `panic()`.

## Diagnose whether the machine stopped or the network stopped

Before changing configuration after an outage, separate a stopped host from an unreachable network:

```bash
journalctl --list-boots
journalctl -b 0 -k | grep -i 'orphan cleanup\|recovery'
sudo smartctl -a /dev/nvme0 | grep -i 'Unsafe Shutdowns'
```

A truncated journal, orphan cleanup, or increased `Unsafe Shutdowns` count points to an abrupt stop, not a dropped network link. However, a journal gap alone does not prove a hang or power loss. Check persistent logging, suspend and resume logs, and physical observations. A power cut and a kernel hang produce identical disk evidence. Ask whether the host was powered off or powered on and frozen.

## Prevent other boot and shutdown stalls

In `/etc/fstab`, consider `nofail` only for optional mounts whose absence is safe. Do not put `nofail` on service-critical data mounts, because services can write into the empty mount point on the root filesystem. Always validate edits before rebooting:

```bash
sudo findmnt --verify --tab-file /etc/fstab
sudo systemctl daemon-reload
```

Consider setting `DefaultTimeoutStopSec=30s` in `/etc/systemd/system.conf.d/` so a stuck unit waits 30 seconds instead of 90 seconds during shutdown. It does not recover a hung kernel.

## Post-reboot verification and fault-injection proof

After an authorized reboot, confirm the live runtime state matches the configuration:

```bash
cat /proc/cmdline
cat /sys/module/nvme_core/parameters/default_ps_max_latency_us
cat /sys/module/nvme/parameters/max_host_mem_size_mb
sysctl kernel.panic kernel.panic_on_oops
sudo grep -A2 'if \[ "${recordfail}" = 1 \]' /boot/grub/grub.cfg
lsmod | grep efi_pstore
python3 scripts/check_nvme_health.py
```

Verify that:

1. `/proc/cmdline` contains `nvme_core.default_ps_max_latency_us=0`, `nvme.max_host_mem_size_mb=0`, `pcie_aspm=off`, and `pcie_port_pm=off`, with no `nvme_core.max_host_mem_size_mb` typo.
2. Both sysfs parameter files return `0`.
3. `kernel.panic` is greater than `0` (for example `10`) and `kernel.panic_on_oops` is `1`.
4. `check_nvme_health.py` reports no `fail` findings for parameters, sysctls, or GRUB drop-ins.

### Optional real fault-injection test

Configuration review does not prove end-to-end crash recovery. Run a real panic test only with explicit authorization for the named host and service interruption, and only when out-of-band power or physical access is available.

Record the current boot ID from another machine before triggering the test:

```bash
ssh example-host 'cat /proc/sys/kernel/random/boot_id'
ssh example-host 'sync; sudo sh -c "echo c > /proc/sysrq-trigger"'
```

Judge success by two facts: `boot_id` changed, and the crash artifact appeared in `/var/lib/systemd/pstore` (or `/var/crash` for `kdump`). Never judge by ping alone, because a manual power cycle looks identical to self-recovery in a ping loop.

## Roll back changes

To revert the GRUB and sysctl drop-ins on an authorized host, remove the files added by this guide (or restore your backups), regenerate GRUB, and reload sysctl:

```bash
sudo rm -f /etc/default/grub.d/99-nvme-stability.cfg /etc/default/grub.d/99-unattended.cfg
sudo rm -f /etc/sysctl.d/99-hang-recovery.conf
sudo update-grub
sudo sysctl --system
```

Plan an authorized reboot so the reverted kernel command line takes effect, then verify `/proc/cmdline` and `sysctl kernel.panic kernel.panic_on_oops`. If you masked `kdump-tools`, unmask and re-enable it only after you plan to test it: `sudo systemctl unmask kdump-tools && sudo systemctl enable --now kdump-tools`.

## Avoid SSH stdin collisions

When applying files over SSH, `sudo -S` reads the password from stdin and steals any heredoc or input redirect on the same command. Write the file as an unprivileged user first, then copy it into place:

```bash
T=$(mktemp)
cat > "$T" <<'EOF'
kernel.panic = 10
kernel.panic_on_oops = 1
EOF
printf '%s\n' "$PW" | sudo -S cp "$T" /etc/sysctl.d/99-hang-recovery.conf && rm -f "$T"
```

When a command requires stdin itself, prime the sudo credential first and then run `sudo -n`.

References: [kernel kdump documentation](https://docs.kernel.org/admin-guide/kdump/kdump.html), [kernel command-line parameters](https://docs.kernel.org/admin-guide/kernel-parameters.html), [systemd-pstore](https://www.freedesktop.org/software/systemd/man/latest/systemd-pstore.service.html).
