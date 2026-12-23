#!/usr/bin/env python3
"""Read current/cached Wi-Fi frequencies and hardening policy without scanning or changing links."""
import json
import os
import re
import shutil
import subprocess


def freq_band(mhz):
    if 2400 <= mhz <= 2500:
        return "2.4ghz"
    if 5000 <= mhz <= 5924:
        return "5ghz"
    if 5925 <= mhz <= 7125:
        return "6ghz"
    return "unknown"


def is_6ghz(mhz):
    return freq_band(mhz) == "6ghz"


def parse_band_lock(value):
    normalized = (value or "").strip().lower()
    if normalized in ("a", "bg"):
        return normalized
    if normalized in ("", "--"):
        return "unset"
    return "unknown"


def parse_powersave(value):
    normalized = (value or "").strip().lower()
    mapping = {
        "0": "default",
        "default": "default",
        "0 (default)": "default",
        "1": "ignore",
        "ignore": "ignore",
        "1 (ignore)": "ignore",
        "2": "disable",
        "disable": "disable",
        "2 (disable)": "disable",
        "3": "enable",
        "enable": "enable",
        "3 (enable)": "enable",
    }
    return mapping.get(normalized, "unknown")


def parse_power_save(text):
    match = re.search(r"^\s*Power\s+save:\s*(on|off)\b", text or "", re.I | re.M)
    if match:
        return match.group(1).lower()
    return "unknown"


def parse_bssid_pinned(value):
    normalized = (value or "").strip()
    return normalized not in ("", "--")


def parse_autoconnect(value):
    normalized = (value or "").strip().lower()
    if normalized in ("yes", "true", "1"):
        return "yes"
    if normalized in ("no", "false", "0"):
        return "no"
    return "unknown"


def parse_autoconnect_retries(value):
    normalized = (value or "").strip()
    if normalized in ("", "--"):
        return None
    match = re.match(r"^(-?\d+)(?:\s*\([^)]*\))?$", normalized)
    if match:
        return int(match.group(1))
    return None


def split_nmcli_terse(line):
    fields = []
    current = []
    escaped = False
    for ch in line:
        if escaped:
            current.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == ":":
            fields.append("".join(current))
            current = []
        else:
            current.append(ch)
    if escaped:
        current.append("\\")
    fields.append("".join(current))
    return fields


def parse_nmcli_wifi_list(text):
    entries = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        parts = split_nmcli_terse(line)
        if len(parts) < 2:
            continue
        in_use = parts[0]
        freq_match = re.match(r"^\s*(\d+)\s+MHz\s*$", parts[1])
        if not freq_match:
            continue
        mhz = int(freq_match.group(1))
        signal = None
        ssid = ""
        if len(parts) >= 3:
            signal_str = parts[2].strip()
            if signal_str.isdigit():
                signal = int(signal_str)
        if len(parts) >= 4:
            ssid = ":".join(parts[3:]).strip()
        entries.append({
            "active": "*" in in_use,
            "mhz": mhz,
            "band": freq_band(mhz),
            "signal": signal,
            "ssid": ssid,
        })
    return entries


def parse_wpa_supplicant_journal(text):
    lines = (text or "").splitlines()
    last_connect_index = -1
    for idx, line in enumerate(lines):
        if "CTRL-EVENT-CONNECTED" in line:
            last_connect_index = idx

    stuck_total = 0
    stuck_since_connect = 0
    wnm_count = 0
    disassociated_count = 0

    for idx, line in enumerate(lines):
        if "Reject scan trigger since one is already pending" in line:
            stuck_total += 1
            if last_connect_index < 0 or idx > last_connect_index:
                stuck_since_connect += 1
        if "WNM: Preferred List Available" in line:
            wnm_count += 1
        lower = line.lower()
        if ("ctrl-event-disconnected" in lower or "disassociated" in lower) and (
            "locally_generated=1" not in lower
        ):
            disassociated_count += 1

    return {
        "stuckScanPendingCount": stuck_total,
        "stuckScanSinceLastConnectCount": stuck_since_connect,
        "wnmPreferredListCount": wnm_count,
        "disassociatedCount": disassociated_count,
    }


def aggregate_band_locks(values):
    if not values:
        return "unknown"
    unique = set(values)
    if len(unique) == 1:
        return next(iter(unique))
    if "unset" in unique:
        return "unset"
    return "unknown"


def aggregate_powersaves(values):
    if not values:
        return "unknown"
    unique = set(values)
    if len(unique) == 1:
        return next(iter(unique))
    return "unknown"


def aggregate_live_power_save(values):
    if "on" in values:
        return "on"
    if "off" in values:
        return "off"
    return "unknown"


def aggregate_bssid_pinned(values):
    if not values:
        return None
    return any(values)


def aggregate_autoconnect(values):
    if "no" in values:
        return "no"
    if values and all(value == "yes" for value in values):
        return "yes"
    return "unknown"


def aggregate_autoconnect_retries(values):
    valid = [value for value in values if value is not None]
    if not valid:
        return None
    if all(value == 0 for value in valid):
        return 0
    for value in valid:
        if value != 0:
            return value
    return None


def evaluate_findings(
    *,
    environment_6ghz_observed,
    band_lock,
    bssid_pinned,
    same_ssid_same_band_ap_count,
    signal_gap_pct,
    powersave,
    live_power_save,
    autoconnect,
    autoconnect_retries,
    journal_health,
):
    findings = []

    if environment_6ghz_observed and band_lock != "a":
        findings.append({
            "code": "6ghz_without_band_lock",
            "severity": "warning",
            "message": (
                "6 GHz Wi-Fi environment observed, but active Wi-Fi profile is not "
                "locked to 5 GHz (802-11-wireless.band=a)."
            ),
        })

    if bssid_pinned is True:
        if signal_gap_pct is not None and signal_gap_pct >= 15:
            findings.append({
                "code": "bssid_pinned_to_weaker_ap",
                "severity": "warning",
                "message": (
                    "Active Wi-Fi profile pins a BSSID while a stronger same-SSID "
                    "access point is cached on the same band."
                ),
            })
        elif same_ssid_same_band_ap_count is not None and same_ssid_same_band_ap_count >= 2:
            findings.append({
                "code": "bssid_pinned_on_multi_ap_network",
                "severity": "warning",
                "message": (
                    "Active Wi-Fi profile pins a BSSID on a multi-AP network, "
                    "preventing failover and roaming within the band."
                ),
            })
        else:
            findings.append({
                "code": "bssid_pinned",
                "severity": "info",
                "message": "Active Wi-Fi profile pins a specific BSSID.",
            })

    if powersave not in ("disable", "unknown") or live_power_save == "on":
        findings.append({
            "code": "powersave_not_disabled",
            "severity": "warning",
            "message": (
                "Wi-Fi power save is not disabled in both the active profile "
                "(802-11-wireless.powersave=2) and live interface state."
            ),
        })

    if autoconnect == "no":
        findings.append({
            "code": "autoconnect_disabled",
            "severity": "warning",
            "message": "Active Wi-Fi profile has connection.autoconnect disabled.",
        })

    if autoconnect_retries is not None and autoconnect_retries != 0:
        findings.append({
            "code": "autoconnect_retries_finite",
            "severity": "warning",
            "message": (
                "Active Wi-Fi profile has finite connection.autoconnect-retries; "
                "set 0 for unlimited retries on unattended hosts."
            ),
        })

    if journal_health is not None:
        if (
            journal_health["stuckScanSinceLastConnectCount"] >= 1
            or journal_health["stuckScanPendingCount"] >= 3
        ):
            findings.append({
                "code": "wpa_supplicant_stuck_scan",
                "severity": "warning",
                "message": "Recent wpa_supplicant journal indicates a pending-scan lockup.",
            })
        if journal_health["wnmPreferredListCount"] >= 3:
            findings.append({
                "code": "frequent_wnm_roaming_steering",
                "severity": "warning",
                "message": "Recent wpa_supplicant journal shows repeated 802.11v WNM roaming steering events.",
            })
        if journal_health["disassociatedCount"] >= 3:
            findings.append({
                "code": "frequent_wifi_disassociations",
                "severity": "warning",
                "message": "Recent wpa_supplicant journal shows repeated non-local Wi-Fi disassociations.",
            })

    warning_count = sum(1 for item in findings if item["severity"] == "warning")
    if warning_count == 0:
        findings.append({
            "code": "ok",
            "severity": "ok",
            "message": "Active Wi-Fi configuration passes all read-only hardening checks.",
        })

    return findings, warning_count


def run_command(args):
    if shutil.which(args[0]) is None:
        return {"status": "tool-unavailable", "output": ""}
    try:
        result = subprocess.run(args, capture_output=True, text=True,
                                timeout=5, env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        return {"status": "unavailable", "output": ""}
    return {"status": "ok" if result.returncode == 0 else "command-failed",
            "output": result.stdout if result.returncode == 0 else ""}


def collect(run=run_command):
    evidence = []
    current, cached, hardware = set(), set(), set()
    live_power_saves = []
    link_known = hardware_known = cache_known = False

    def query(args, label):
        result = run(args)
        evidence.append({"check": label, "status": result["status"]})
        return result["output"] if result["status"] == "ok" else None

    devices = query(["iw", "dev"], "wireless-interfaces")
    interfaces = re.findall(r"^\s*Interface\s+(\S+)\s*$", devices or "", re.M)
    for interface in interfaces[:16]:
        link = query(["iw", "dev", interface, "link"], "current-link")
        if link is not None:
            frequencies = re.findall(r"^\s*freq:\s*(\d+)\s*$", link, re.M)
            current.update(map(int, frequencies))
            link_known |= bool(frequencies) or "Not connected" in link
        ps = query(["iw", "dev", interface, "get", "power_save"], "live-power-save")
        if ps is not None:
            live_power_saves.append(parse_power_save(ps))
        scan = query(["iw", "dev", interface, "scan", "dump"], "cached-access-points")
        if scan is not None:
            cached.update(map(int, re.findall(r"^\s*freq:\s*(\d+)\s*$", scan, re.M)))
            cache_known = True
    phy = query(["iw", "phy"], "adapter-frequency-capabilities")
    if phy is not None:
        hardware.update(int(float(value)) for value in re.findall(
            r"^\s*\*\s+(\d+(?:\.\d+)?)\s+MHz\b", phy, re.M))
        hardware_known = bool(hardware)

    same_ssid_same_band_ap_count = None
    active_signal_pct = None
    strongest_same_band_signal_pct = None
    signal_gap_pct = None

    # SSID is compared in memory only and never emitted in output.
    nm = query(
        ["nmcli", "--terse", "--fields", "IN-USE,FREQ,SIGNAL,SSID", "device", "wifi",
         "list", "--rescan", "no"],
        "networkmanager-cached-frequencies",
    )
    if nm is not None:
        cache_known = True
        wifi_entries = parse_nmcli_wifi_list(nm)
        for entry in wifi_entries:
            cached.add(entry["mhz"])
            if entry["active"]:
                current.add(entry["mhz"])
                link_known = True

        active_entries = [
            entry for entry in wifi_entries
            if entry["active"] and entry["ssid"] and entry["band"] != "unknown"
        ]
        if active_entries:
            active_ap = active_entries[0]
            same_band_aps = [
                entry for entry in wifi_entries
                if entry["ssid"] == active_ap["ssid"] and entry["band"] == active_ap["band"]
            ]
            same_ssid_same_band_ap_count = len(same_band_aps)
            active_signal_pct = active_ap["signal"]
            signals = [entry["signal"] for entry in same_band_aps if entry["signal"] is not None]
            if signals:
                strongest_same_band_signal_pct = max(signals)
                if active_signal_pct is not None:
                    signal_gap_pct = max(0, strongest_same_band_signal_pct - active_signal_pct)

    band_locks, bssid_pins, powersaves, autoconnects, autoconnect_retries_list = [], [], [], [], []
    # Query only policy fields; never print SSIDs, BSSIDs, names, UUIDs, or secrets.
    active_conns = query(
        ["nmcli", "--terse", "--fields", "TYPE,UUID", "connection", "show", "--active"],
        "networkmanager-active-wifi-connections",
    )
    if active_conns is not None:
        wifi_uuids = []
        for line in active_conns.splitlines():
            if ":" not in line:
                continue
            conn_type, conn_uuid = line.split(":", 1)
            conn_type = conn_type.strip()
            conn_uuid = conn_uuid.strip()
            if conn_type in ("802-11-wireless", "wifi") and conn_uuid:
                wifi_uuids.append(conn_uuid)
        for conn_uuid in wifi_uuids[:16]:
            policy = query(
                [
                    "nmcli", "--terse", "--fields",
                    "802-11-wireless.band,802-11-wireless.bssid,802-11-wireless.powersave,"
                    "connection.autoconnect,connection.autoconnect-retries",
                    "connection", "show", "uuid", conn_uuid,
                ],
                "networkmanager-active-wifi-policy",
            )
            if policy is None:
                continue
            for line in policy.splitlines():
                if ":" not in line:
                    continue
                key, value = line.split(":", 1)
                if key == "802-11-wireless.band":
                    band_locks.append(parse_band_lock(value))
                elif key == "802-11-wireless.bssid":
                    bssid_pins.append(parse_bssid_pinned(value))
                elif key == "802-11-wireless.powersave":
                    powersaves.append(parse_powersave(value))
                elif key == "connection.autoconnect":
                    autoconnects.append(parse_autoconnect(value))
                elif key == "connection.autoconnect-retries":
                    autoconnect_retries_list.append(parse_autoconnect_retries(value))

    journal_text = query(
        ["journalctl", "-u", "wpa_supplicant", "--since", "-1 hour", "--no-pager", "-n", "200"],
        "wpa-supplicant-journal",
    )
    journal_health = (
        parse_wpa_supplicant_journal(journal_text) if journal_text is not None else None
    )

    current_six = any(map(is_6ghz, current))
    cached_six = any(map(is_6ghz, cached))
    observed = current_six or cached_six
    band_lock = aggregate_band_locks(band_locks)
    bssid_pinned = aggregate_bssid_pinned(bssid_pins)
    powersave = aggregate_powersaves(powersaves)
    live_power_save = aggregate_live_power_save(live_power_saves)
    autoconnect = aggregate_autoconnect(autoconnects)
    autoconnect_retries = aggregate_autoconnect_retries(autoconnect_retries_list)
    confirm_band_lock = bool(observed and band_lock != "a")

    findings, warning_count = evaluate_findings(
        environment_6ghz_observed=observed,
        band_lock=band_lock,
        bssid_pinned=bssid_pinned,
        same_ssid_same_band_ap_count=same_ssid_same_band_ap_count,
        signal_gap_pct=signal_gap_pct,
        powersave=powersave,
        live_power_save=live_power_save,
        autoconnect=autoconnect,
        autoconnect_retries=autoconnect_retries,
        journal_health=journal_health,
    )

    if observed and band_lock == "a":
        recommendation = (
            "检测到 6 GHz Wi-Fi 环境，但当前活动 Wi-Fi 配置已绑定 5 GHz（802-11-wireless.band=a），"
            "无需重复绑定。脚本未修改连接。"
        )
    elif observed:
        recommendation = (
            "检测到 6 GHz Wi-Fi 环境，且当前活动 Wi-Fi 配置尚未绑定 5 GHz，"
            "请向用户确认是否执行 5 GHz band 绑定（802-11-wireless.band a）"
            "以防止 6 GHz 802.11v WNM 漫游诱导断连。脚本未修改连接，也未证明故障由 6 GHz 引起。"
        )
    else:
        recommendation = (
            "未观察到 6 GHz 连接或缓存接入点；这不能证明附近不存在 6 GHz，网卡能力也不代表实际环境。"
        )

    return {
        "readOnly": True,
        "activeScanRequested": False,
        "currentFrequenciesMHz": sorted(current),
        "cachedAccessPointFrequenciesMHz": sorted(cached),
        "currentConnection6GHz": current_six if link_known else None,
        "cached6GHzObserved": cached_six if cache_known else None,
        "adapter6GHzListed": any(map(is_6ghz, hardware)) if hardware_known else None,
        "environment6GHzObserved": observed,
        "activeWifiProfileBandLock": band_lock,
        "activeWifiProfileBssidPinned": bssid_pinned,
        "activeWifiProfilePowersave": powersave,
        "livePowerSave": live_power_save,
        "activeWifiProfileAutoconnect": autoconnect,
        "activeWifiProfileAutoconnectRetries": autoconnect_retries,
        "sameSsidSameBandApCount": same_ssid_same_band_ap_count,
        "activeSignalPct": active_signal_pct,
        "strongestSameSsidSameBandSignalPct": strongest_same_band_signal_pct,
        "signalGapToStrongestSameBandPct": signal_gap_pct,
        "journalHealth": journal_health,
        "confirmBandLockRecommended": confirm_band_lock,
        "warningCount": warning_count,
        "findings": findings,
        "recommendation": recommendation,
        "limitations": [
            "Cached AP data can be stale or incomplete.",
            "Disabled PHY channels show capability, not usable spectrum.",
            "Missing tools or permissions leave evidence unknown.",
        ],
        "checks": evidence,
    }


if __name__ == "__main__":
    print(json.dumps(collect(), ensure_ascii=False, indent=2))
