# Linux Server Hardening

A skill for keeping unattended Linux servers reachable: diagnose outages, verify crash recovery, prevent boot stalls, optionally disable automatic sleep, configure workload-aware zram and disk swap, tune unified-memory GPU TTM pools and overlay VPN IP binding, and audit Wi-Fi hardening state.

Start with [SKILL.md](SKILL.md). Add this repository through your skill manager, or copy `SKILL.md`, `references/`, and `scripts/` into a `linux-server-hardening` skill directory.

Run the read-only checks independently:

```bash
python3 scripts/check_nvme_health.py
python3 scripts/check_wifi_environment.py
python3 scripts/check_zram_swap.py
```

The NVMe and recovery checker (`scripts/check_nvme_health.py`) runs without sudo and inspects active kernel parameters for APST, HMB (including the silent-ignore `nvme_core.max_host_mem_size_mb=0` typo), PCIe ASPM, and PCIe port PM. It also checks known DRAM-less controller PCI IDs, `kernel.panic` and `kernel.panic_on_oops`, GRUB drop-in overwrites, `GRUB_RECORDFAIL_TIMEOUT`, `pstore` crash artifacts, and recent kernel log entries for AER `RxErr`, uncorrectable AER errors, NVMe timeouts or resets, `genctr` mismatches, and DMAR faults. It does not modify the host, and it does not print drive serial numbers, hostnames, IP addresses, raw journal lines, or credentials. See [references/unattended-recovery-source.md](references/unattended-recovery-source.md) for the mandatory baseline, finding codes, remediation drop-ins, verification commands, and hardware-replacement criteria.

The Wi-Fi checker (`scripts/check_wifi_environment.py`) inspects active connections, cached access points, adapter capabilities, live `iw` power save state, active NetworkManager policy (`band`, `bssid` pin, `powersave`, `autoconnect`, `autoconnect-retries`), same-band AP signal gaps, and recent `wpa_supplicant` journal health (stuck-scan lockups, WNM roaming steering, and non-local disassociations). It emits structured `findings` and `warningCount`, and prompts for user confirmation before applying profile updates per [references/wifi-6ghz.md](references/wifi-6ghz.md). It does not scan, change connections, or print network names, BSSIDs, UUIDs, hostnames, raw journal lines, or credentials.

The zram checker (`scripts/check_zram_swap.py`) reads `/proc/meminfo`, `/proc/swaps`, zram sysfs, `zswap` state, VM sysctls, memory pressure, zram config and mask state, `ttm` GPU pool parameters, and `ip_nonlocal_bind` sysctls without modifying the host. See [references/zram-swap.md](references/zram-swap.md) for workload-aware zram policy, `systemd-zram-generator` masking, backing disk swapfile sizing (`>= 1x` RAM at `pri=-1`), cgroup v2 file-page-cache memory limits, tuning, and rollback guidance. See [references/unified-gpu-memory.md](references/unified-gpu-memory.md) for Intel `xe` and `ttm` unified-memory GPU pool tuning, bounded `tmpfs` scratch guidance, and overlay VPN IP binding boot-race fixes. Host configuration changes require the user's authorization.

Tests (`tests/test_nvme_health.py`, `tests/test_wifi_environment.py`, and `tests/test_zram_swap.py`): `python3 -m unittest discover -v -s tests`.
