# Linux Server Hardening

A skill for keeping unattended Linux servers reachable: diagnose outages, verify crash recovery, prevent boot stalls, optionally disable automatic sleep, configure workload-aware zram and disk swap, tune unified-memory GPU TTM pools and overlay VPN IP binding, and check for 6 GHz Wi-Fi environments.

Start with [SKILL.md](SKILL.md). Add this repository through your skill manager, or copy `SKILL.md`, `references/`, and `scripts/` into a `linux-server-hardening` skill directory.

Run the read-only checks independently:

```bash
python3 scripts/check_wifi_environment.py
python3 scripts/check_zram_swap.py
```

The Wi-Fi checker (`scripts/check_wifi_environment.py`) distinguishes active connections, cached access points, adapter capabilities, and active NetworkManager `band` and `powersave` policy. When 6 GHz is observed and the active Wi-Fi profile is not locked to 5 GHz, the skill asks the user to confirm applying a 5 GHz band lock (`802-11-wireless.band a`). It does not scan, change connections, or print network names, BSSIDs, UUIDs, or credentials.

The zram checker (`scripts/check_zram_swap.py`) reads `/proc/meminfo`, `/proc/swaps`, zram sysfs, `zswap` state, VM sysctls, memory pressure, zram config and mask state, `ttm` GPU pool parameters, and `ip_nonlocal_bind` sysctls without modifying the host. See [references/zram-swap.md](references/zram-swap.md) for workload-aware zram policy, `systemd-zram-generator` masking, backing disk swapfile sizing (`>= 1x` RAM at `pri=-1`), cgroup v2 file-page-cache memory limits, tuning, and rollback guidance. See [references/unified-gpu-memory.md](references/unified-gpu-memory.md) for Intel `xe` and `ttm` unified-memory GPU pool tuning, bounded `tmpfs` scratch guidance, and overlay VPN IP binding boot-race fixes. Host configuration changes require the user's authorization.

Tests (`tests/test_wifi_environment.py` and `tests/test_zram_swap.py`): `python3 -m unittest discover -v -s tests`.
