#!/usr/bin/env python3
"""Read current/cached Wi-Fi frequencies without scanning or changing links."""
import json
import os
import re
import shutil
import subprocess


def is_6ghz(mhz):
    return 5925 <= mhz <= 7125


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
        scan = query(["iw", "dev", interface, "scan", "dump"], "cached-access-points")
        if scan is not None:
            cached.update(map(int, re.findall(r"^\s*freq:\s*(\d+)\s*$", scan, re.M)))
            cache_known = True
    phy = query(["iw", "phy"], "adapter-frequency-capabilities")
    if phy is not None:
        hardware.update(int(float(value)) for value in re.findall(
            r"^\s*\*\s+(\d+(?:\.\d+)?)\s+MHz\b", phy, re.M))
        hardware_known = bool(hardware)

    # Only these fields: neither SSIDs, BSSIDs nor saved secrets are requested.
    nm = query(["nmcli", "--terse", "--fields", "IN-USE,FREQ", "device", "wifi",
                "list", "--rescan", "no"], "networkmanager-cached-frequencies")
    if nm is not None:
        parsed = re.findall(r"^([* ]*):(\d+)\s+MHz\s*$", nm, re.M)
        cache_known = True
        for active, mhz in parsed:
            cached.add(int(mhz))
            if "*" in active:
                current.add(int(mhz))
                link_known = True

    band_locks, powersaves = [], []
    # Query only TYPE,UUID and band/powersave; never print SSIDs, BSSIDs, names, UUIDs, or secrets.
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
                    "802-11-wireless.band,802-11-wireless.powersave",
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
                elif key == "802-11-wireless.powersave":
                    powersaves.append(parse_powersave(value))

    current_six = any(map(is_6ghz, current))
    cached_six = any(map(is_6ghz, cached))
    observed = current_six or cached_six
    band_lock = aggregate_band_locks(band_locks)
    powersave = aggregate_powersaves(powersaves)
    confirm_band_lock = bool(observed and band_lock != "a")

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
        "activeWifiProfilePowersave": powersave,
        "confirmBandLockRecommended": confirm_band_lock,
        "recommendation": recommendation,
        "limitations": ["Cached AP data can be stale or incomplete.",
                        "Disabled PHY channels show capability, not usable spectrum.",
                        "Missing tools or permissions leave evidence unknown."],
        "checks": evidence,
    }


if __name__ == "__main__":
    print(json.dumps(collect(), ensure_ascii=False, indent=2))
