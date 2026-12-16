# Linux Server Hardening

A skill for keeping unattended Linux servers reachable: diagnose outages, verify crash recovery, prevent boot stalls, optionally disable automatic sleep, configure compressed zram swap, and check for 6 GHz Wi-Fi environments.

Start with [SKILL.md](SKILL.md). Add this repository through your skill manager, or copy `SKILL.md`, `references/`, and `scripts/` into a `linux-server-hardening` skill directory.

Run the read-only checks independently:

```bash
python3 scripts/check_wifi_environment.py
python3 scripts/check_zram_swap.py
```

The Wi-Fi checker distinguishes active connections, cached access points, and adapter capabilities. It suggests a 5 GHz stability trial when 6 GHz is observed. It does not scan, change connections, or print network names or credentials.

The zram checker (`scripts/check_zram_swap.py`) reads `/proc/meminfo`, `/proc/swaps`, zram sysfs, `zswap` state, VM sysctls, memory pressure, and zram config files without modifying the host. See [references/zram-swap.md](references/zram-swap.md) for zram setup, backing disk swapfile sizing (`>= 1x` RAM at `pri=-1`), systemd cgroup v2 memory/swap policy, tuning, and rollback guidance. Host configuration changes require the user's authorization.

Tests (`tests/test_wifi_environment.py` and `tests/test_zram_swap.py`): `python3 -m unittest discover -v -s tests`.
