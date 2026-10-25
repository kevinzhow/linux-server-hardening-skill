#!/usr/bin/env python3
"""Read current/cached Wi-Fi frequencies without scanning or changing links."""
import json
import os
import re
import shutil
import subprocess


def is_6ghz(mhz):
    return 5925 <= mhz <= 7125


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

    current_six = any(map(is_6ghz, current))
    cached_six = any(map(is_6ghz, cached))
    observed = current_six or cached_six
    return {
        "readOnly": True,
        "activeScanRequested": False,
        "currentFrequenciesMHz": sorted(current),
        "cachedAccessPointFrequenciesMHz": sorted(cached),
        "currentConnection6GHz": current_six if link_known else None,
        "cached6GHzObserved": cached_six if cache_known else None,
        "adapter6GHzListed": any(map(is_6ghz, hardware)) if hardware_known else None,
        "environment6GHzObserved": observed,
        "recommendation": (
            "检测到 6 GHz Wi-Fi 环境，建议暂时关闭 6 GHz、改用 5 GHz 做稳定性对照，排除网络不稳定因素。"
            "这只是诊断建议；脚本未修改连接，也未证明故障由 6 GHz 引起。"
            if observed else
            "未观察到 6 GHz 连接或缓存接入点；这不能证明附近不存在 6 GHz，网卡能力也不代表实际环境。"
        ),
        "limitations": ["Cached AP data can be stale or incomplete.",
                        "Disabled PHY channels show capability, not usable spectrum.",
                        "Missing tools or permissions leave evidence unknown."],
        "checks": evidence,
    }


if __name__ == "__main__":
    print(json.dumps(collect(), ensure_ascii=False, indent=2))
