---
name: linux-server-hardening
description: >-
  Diagnose and improve unattended Linux host reliability with mandatory NVMe stability and pstore crash recovery checks (check_nvme_health.py), panic recovery, watchdogs, boot stalls, optional automatic-sleep prevention, workload-aware zram and swap checks, unified-memory GPU TTM pool tuning, overlay VPN non-local bind fixes, and read-only Wi-Fi hardening checks. Use for a Linux host that goes offline or needs unattended recovery, not for general application debugging.
---

# Keep an unattended Linux host reachable

Start with read-only evidence from the named host. Select the relevant work:

- **Crash, freeze, boot, NVMe stability, or recovery:** run `python3 scripts/check_nvme_health.py` first. It checks NVMe and PCIe stability boot parameters, the `nvme_core` host memory buffer typo, known DRAM-less NVMe controller IDs, panic sysctls, GRUB drop-ins and `GRUB_RECORDFAIL_TIMEOUT`, `pstore` crash artifacts, and recent AER, NVMe, and DMAR journal errors without changing the host. Then follow [the unattended recovery and NVMe stability guide](references/unattended-recovery-source.md).
- **Disable automatic sleep:** use the optional [sleep policy procedure](references/automatic-sleep.md). Report both desktop-session and system-layer results.
- **Memory pressure, swap, or cgroup v2 limits:** run `python3 scripts/check_zram_swap.py`. It reads swap, zram, zswap, VM sysctl, TTM pool, and non-local bind state without changing the host. Interpret and apply authorized workload-aware zram policy (including zram-disabled inference hosts and `systemd-zram-generator` masking), backing disk swapfile sizing, and cgroup v2 file-page-cache memory limits using [the zram swap guide](references/zram-swap.md).
- **Unified-memory GPU pools, transient scratch, or overlay VPN bind races:** read [the unified-memory GPU guide](references/unified-gpu-memory.md) for Intel `xe` and `ttm` pool tuning (`ttm.pages_limit` and `ttm.page_pool_size`), RAM `tmpfs` scratch guidance, and `ip_nonlocal_bind` fixes for container boot races.
- **Wi-Fi or unexplained disconnections:** run `python3 scripts/check_wifi_environment.py`. It reads current and cached radio frequencies, live `iw` power save state, active NetworkManager Wi-Fi policy (`band`, `bssid` pin, `powersave`, `autoconnect`, `autoconnect-retries`), same-band AP signal gaps, and recent `wpa_supplicant` journal health (stuck-scan lockups, WNM steering, and non-local disassociations) without rescanning or changing connections. When 6 GHz is detected without a 5 GHz band lock or any hardening warning fires, ask the user to confirm applying the profile updates per [the Wi-Fi procedure](references/wifi-6ghz.md). Never modify connections silently.

A request to create, inspect or copy this skill does not authorize changing this machine. During host work, apply only the changes the user has authorized; existing authorization remains valid. Before any intentional panic, reboot or disconnecting change, the scope must include that named host and interruption. Preserve its current access path, configuration backups and rollback steps. Do not disable services or a working recovery mechanism merely because an example does so.

## Mandatory headless NVMe and recovery baseline

Every headless Linux host requires the read-only check (`python3 scripts/check_nvme_health.py`) and the baseline below. Keep configuration backups and rollback steps before applying authorized changes:

- **NVMe and PCIe kernel command line:** set `nvme_core.default_ps_max_latency_us=0` (disables APST), `nvme.max_host_mem_size_mb=0` (disables HMB), `pcie_aspm=off` (disables PCIe ASPM), and `pcie_port_pm=off` (disables PCIe port runtime PM).
- **Avoid the silent-ignore HMB typo:** pass `nvme.max_host_mem_size_mb=0`, not `nvme_core.max_host_mem_size_mb=0`. The kernel ignores the `nvme_core.` spelling with no boot error, so HMB remains enabled.
- **GRUB drop-in append rule:** in `/etc/default/grub.d/*.cfg`, always append with `GRUB_CMDLINE_LINUX_DEFAULT="${GRUB_CMDLINE_LINUX_DEFAULT} ..."` so earlier drop-ins are preserved. Never overwrite `GRUB_CMDLINE_LINUX_DEFAULT` with a bare string.
- **Panic recovery, boot timeout, and `efi_pstore`:** set `kernel.panic = 10` (must be greater than `0`), `kernel.panic_on_oops = 1`, and `GRUB_RECORDFAIL_TIMEOUT=5` (or `0`) in drop-in files. Verify `efi_pstore` is active, and inspect both `/sys/fs/pstore` and `/var/lib/systemd/pstore`. Files may be flat, compressed, or kernel-named. An empty directory does not prove there was no crash.
- **Known DRAM-less controller risks:** flag PCI IDs `fe19:0001` (TenaFe TC2200 or TC2201) and `1987:5027` (Phison PS5027-E27T) as elevated risk for idle hangs, link errors, and timeouts unless APST, HMB, ASPM, and port PM are all disabled.
- **Hardware-replacement reversal criteria:** if `AER: Correctable` errors with `RxErr` or `nvme` timeouts or resets persist after booting with APST, HMB, PCIe ASPM, and PCIe port PM confirmed disabled, replace the SSD or test it in an alternate M.2 slot.

Apply these additional evidence limits during diagnosis:

- A journal gap or truncated log alone does **not** prove a shutdown, power loss, or kernel hang. Check boot identity, persistent logging, suspend and resume records, and independent observations. Distinguish an unreachable network from a stopped machine.
- Check the host's actual panic and `kexec` path and `crash_kexec_post_notifiers` setting. Do not disable a tested `kdump` setup by default. Mark an untested capture kernel as unverified. A running service is not dump evidence.
- Inventory `/dev/watchdog*` and `/sys/class/watchdog/*/identity`. A loaded module or systemd timeout alone does not prove a bound hardware watchdog.
- Apply only supported sysctl keys. Panic-on-oops and lockup settings trade availability for integrity and can cause reboot loops. Leave `softlockup_panic` and `hung_task_panic` off unless evidence and policy justify enabling them.
- Preserve service-critical mount dependencies in `/etc/fstab`, and do not label a mitigation as a proven root cause without supporting evidence.

For risky recovery verification, agree on the expected reboot/dump, preserve the pre-test boot ID, and record the observed new boot ID and crash artifact. Ping, a configuration file or a service status alone is insufficient. Never deliberately suspend or panic a remote host merely to test the skill.

## Finish with a small receipt

Report what was observed, what changed, what was actually verified, what remains unknown, and how to roll back. Separate confirmed values from hypotheses. Keep credentials, session material, network names and unrelated host paths out of shared reports.

Recovery references: [kernel kdump documentation](https://docs.kernel.org/admin-guide/kdump/kdump.html), [kernel command-line parameters](https://docs.kernel.org/admin-guide/kernel-parameters.html), [systemd-pstore](https://www.freedesktop.org/software/systemd/man/latest/systemd-pstore.service.html).
