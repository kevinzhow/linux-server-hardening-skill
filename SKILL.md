---
name: linux-server-hardening
description: >-
  Diagnose and improve unattended Linux host reliability: crash evidence, panic recovery, watchdogs, boot stalls, optional automatic-sleep prevention, workload-aware zram and swap checks, unified-memory GPU TTM pool tuning, overlay VPN non-local bind fixes, and read-only Wi-Fi hardening checks. Use for a Linux host that goes offline or needs unattended recovery, not for general application debugging.
---

# Keep an unattended Linux host reachable

Start with read-only evidence from the named host. Select the relevant work:

- **Crash, freeze, boot or recovery:** read [the supplied recovery guide](references/unattended-recovery-source.md), applying the qualifications below.
- **Disable automatic sleep:** use the optional [sleep policy procedure](references/automatic-sleep.md). Report both desktop-session and system-layer results.
- **Memory pressure, swap, or cgroup v2 limits:** run `python3 scripts/check_zram_swap.py`. It reads swap, zram, zswap, VM sysctl, TTM pool, and non-local bind state without changing the host. Interpret and apply authorized workload-aware zram policy (including zram-disabled inference hosts and `systemd-zram-generator` masking), backing disk swapfile sizing, and cgroup v2 file-page-cache memory limits using [the zram swap guide](references/zram-swap.md).
- **Unified-memory GPU pools, transient scratch, or overlay VPN bind races:** read [the unified-memory GPU guide](references/unified-gpu-memory.md) for Intel `xe` and `ttm` pool tuning (`ttm.pages_limit` and `ttm.page_pool_size`), RAM `tmpfs` scratch guidance, and `ip_nonlocal_bind` fixes for container boot races.
- **Wi-Fi or unexplained disconnections:** run `python3 scripts/check_wifi_environment.py`. It reads current and cached radio frequencies, live `iw` power save state, active NetworkManager Wi-Fi policy (`band`, `bssid` pin, `powersave`, `autoconnect`, `autoconnect-retries`), same-band AP signal gaps, and recent `wpa_supplicant` journal health (stuck-scan lockups, WNM steering, and non-local disassociations) without rescanning or changing connections. When 6 GHz is detected without a 5 GHz band lock or any hardening warning fires, ask the user to confirm applying the profile updates per [the Wi-Fi procedure](references/wifi-6ghz.md). Never modify connections silently.

A request to create, inspect or copy this skill does not authorize changing this machine. During host work, apply only the changes the user has authorized; existing authorization remains valid. Before any intentional panic, reboot or disconnecting change, the scope must include that named host and interruption. Preserve its current access path, configuration backups and rollback steps. Do not disable services or a working recovery mechanism merely because an example does so.

## Recovery guide: evidence and limits

The attached source is preserved verbatim for traceability. It contains observations from specific mini PCs, not guarantees for every Linux host. Use these qualifications when following it:

- A journal gap or truncated log alone does **not** prove a shutdown, power loss or kernel hang. Check boot identity, persistent logging, suspend/resume records and independent observations; distinguish an inaccessible network from a stopped machine. Do not infer current state from an old investigation.
- Read `/sys/fs/pstore` **and** the effective `systemd-pstore` storage directory, commonly `/var/lib/systemd/pstore`. Files may be flat, compressed or kernel-named; do not require the source's `*/dmesg.txt` layout. Firmware/kernel support decides whether a backend exists; an empty directory does not prove there was no crash.
- Check the host's actual panic/kexec path and `crash_kexec_post_notifiers` setting. Do not assume one fixed ordering, or disable a tested kdump setup by default. Mark an untested capture kernel as unverified; a successful service start is not dump evidence.
- Inventory `/dev/watchdog*` and `/sys/class/watchdog/*/identity`. A loaded module or systemd timeout alone does not prove a bound, functioning hardware watchdog. A software watchdog has different failure coverage.
- Apply only supported sysctl keys. Panic-on-oops/lockup choices trade availability for integrity and can cause reboot loops; leave healthy-machine stalls and optional storage unmodified unless the evidence and authorized policy justify a change.
- Treat NVMe/APST and firmware observations as hypotheses until the affected host provides evidence. Preserve existing boot arguments and service-critical mount dependencies. Do not call a mitigation a proven root cause.

For risky recovery verification, agree on the expected reboot/dump, preserve the pre-test boot ID, and record the observed new boot ID and crash artifact. Ping, a configuration file or a service status alone is insufficient. Never deliberately suspend or panic a remote host merely to test the skill.

## Finish with a small receipt

Report what was observed, what changed, what was actually verified, what remains unknown, and how to roll back. Separate confirmed values from hypotheses. Keep credentials, session material, network names and unrelated host paths out of shared reports.

Recovery references: [kernel kdump documentation](https://docs.kernel.org/admin-guide/kdump/kdump.html), [kernel command-line parameters](https://docs.kernel.org/admin-guide/kernel-parameters.html), [systemd-pstore](https://www.freedesktop.org/software/systemd/man/latest/systemd-pstore.service.html).
