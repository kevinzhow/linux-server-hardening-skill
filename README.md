# Linux Server Hardening

A skill for keeping unattended Linux servers reachable: diagnose outages, verify crash recovery, prevent boot stalls, optionally disable automatic sleep, and check for 6 GHz Wi-Fi environments.

Start with [SKILL.md](SKILL.md). Add this repository through your skill manager, or copy `SKILL.md`, `references/`, and `scripts/` into a `linux-server-hardening` skill directory.

Run the Wi-Fi check independently:

```bash
python3 scripts/check_wifi_environment.py
```

The checker distinguishes active connections, cached access points, and adapter capabilities. It suggests a 5 GHz stability trial when 6 GHz is observed. It does not scan, change connections, or print network names or credentials. Host configuration changes require the user's authorization.

Tests: `python3 -m unittest discover -v -s tests`.
