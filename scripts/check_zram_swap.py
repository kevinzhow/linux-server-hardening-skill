#!/usr/bin/env python3
"""Read Linux zram, swap, zswap, and VM sysctl state without modifying the host."""
import argparse
import json
import os
import re
import shutil
import subprocess


ZRAM_DEVICE_RE = re.compile(r"^/dev/zram\d+$")
ZRAM_BLOCK_RE = re.compile(r"^zram\d+$")
ZRAM_SECTION_RE = re.compile(r"^\[(zram\d+)\]$")
TTM_PAGE_SIZE_BYTES = 4096


def read_file(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return None


def list_entries(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return None


def read_symlink(path):
    try:
        if not os.path.islink(path):
            return None
        return os.path.realpath(path)
    except OSError:
        return None


def run_command(args):
    if shutil.which(args[0]) is None:
        return {"status": "tool-unavailable", "output": ""}
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=5,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return {"status": "unavailable", "output": ""}
    return {
        "status": "ok" if result.returncode == 0 else "command-failed",
        "output": result.stdout if result.returncode == 0 else "",
    }


def _parse_int(value):
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def parse_meminfo(text):
    fields = {
        "MemTotal": None,
        "MemAvailable": None,
        "SwapTotal": None,
        "SwapFree": None,
    }
    if text:
        for line in text.splitlines():
            match = re.match(r"^(\w+):\s+(\d+)(?:\s+kB)?\s*$", line)
            if match and match.group(1) in fields:
                fields[match.group(1)] = int(match.group(2)) * 1024
    return {
        "memTotalBytes": fields["MemTotal"],
        "memAvailableBytes": fields["MemAvailable"],
        "swapTotalBytes": fields["SwapTotal"],
        "swapFreeBytes": fields["SwapFree"],
    }


def parse_proc_swaps(text):
    swaps = []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 5:
            continue
        size_kb = _parse_int(parts[2])
        used_kb = _parse_int(parts[3])
        priority = _parse_int(parts[4])
        if size_kb is None or used_kb is None or priority is None:
            continue
        name = parts[0]
        swaps.append({
            "name": name,
            "type": parts[1],
            "sizeBytes": size_kb * 1024,
            "usedBytes": used_kb * 1024,
            "priority": priority,
            "isZram": bool(ZRAM_DEVICE_RE.match(name)),
        })
    return swaps


def parse_swapon_bytes(text):
    swaps = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0] == "NAME":
            continue
        size_bytes = _parse_int(parts[2])
        used_bytes = _parse_int(parts[3])
        priority = _parse_int(parts[4])
        if size_bytes is None or used_bytes is None or priority is None:
            continue
        name = parts[0]
        swaps.append({
            "name": name,
            "type": parts[1],
            "sizeBytes": size_bytes,
            "usedBytes": used_bytes,
            "priority": priority,
            "isZram": bool(ZRAM_DEVICE_RE.match(name)),
        })
    return swaps


def parse_comp_algorithm(text):
    if not text:
        return None, []
    active = None
    available = []
    for token in text.split():
        if token.startswith("[") and token.endswith("]") and len(token) > 2:
            algo = token[1:-1]
            active = algo
            available.append(algo)
        else:
            available.append(token)
    return active, available


def _compression_ratio(orig_bytes, compr_bytes):
    if orig_bytes is not None and compr_bytes is not None and compr_bytes > 0:
        return round(orig_bytes / compr_bytes, 2)
    return None


def parse_mm_stat(text):
    if not text:
        return None, None, None, None, None
    parts = text.split()
    values = [_parse_int(parts[i]) if i < len(parts) else None for i in range(5)]
    return tuple(values)


def parse_zramctl_json(text):
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        return []
    devices = []
    for item in payload.get("zramdevices", []):
        name = item.get("name")
        if not name:
            continue
        orig = _parse_int(item.get("data"))
        compr = _parse_int(item.get("compr"))
        algo = item.get("algorithm")
        devices.append({
            "name": name,
            "diskSizeBytes": _parse_int(item.get("disksize")),
            "algorithm": algo or None,
            "availableAlgorithms": [algo] if algo else [],
            "origDataBytes": orig,
            "comprDataBytes": compr,
            "memUsedTotalBytes": _parse_int(item.get("total")),
            "memLimitBytes": _parse_int(item.get("mem-limit")),
            "memUsedMaxBytes": _parse_int(item.get("mem-used-max")),
            "compressionRatio": _compression_ratio(orig, compr),
        })
    return devices


def parse_zramctl_table(text):
    devices = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 8 or parts[0] == "NAME":
            continue
        orig = _parse_int(parts[2])
        compr = _parse_int(parts[3])
        algo = parts[4]
        devices.append({
            "name": parts[0],
            "diskSizeBytes": _parse_int(parts[1]),
            "algorithm": algo or None,
            "availableAlgorithms": [algo] if algo else [],
            "origDataBytes": orig,
            "comprDataBytes": compr,
            "memUsedTotalBytes": _parse_int(parts[5]),
            "memLimitBytes": _parse_int(parts[6]),
            "memUsedMaxBytes": _parse_int(parts[7]),
            "compressionRatio": _compression_ratio(orig, compr),
        })
    return devices


def parse_zswap_enabled(text):
    if text is None:
        return None
    normalized = text.strip().upper()
    if normalized in ("Y", "1"):
        return True
    if normalized in ("N", "0"):
        return False
    return None


def parse_memory_pressure(text):
    if not text:
        return None
    pressure = {}
    pattern = re.compile(
        r"^(some|full)\s+avg10=([\d.]+)\s+avg60=([\d.]+)\s+avg300=([\d.]+)\s+total=(\d+)\s*$"
    )
    for line in text.splitlines():
        match = pattern.match(line.strip())
        if match:
            pressure[match.group(1)] = {
                "avg10": float(match.group(2)),
                "avg60": float(match.group(3)),
                "avg300": float(match.group(4)),
                "total": int(match.group(5)),
            }
    return pressure or None


def parse_zram_generator_devices(text):
    devices = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        match = ZRAM_SECTION_RE.match(line)
        if match and match.group(1) not in devices:
            devices.append(match.group(1))
    return devices


def parse_zramswap_enabled(text):
    enabled = True
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() != "ENABLED":
            continue
        cleaned = value.strip().strip("\"'").strip().lower()
        enabled = cleaned not in ("false", "0", "no")
    return enabled


def _parse_sysctl_bool(text):
    if text is None:
        return None
    normalized = text.strip()
    if normalized == "1":
        return True
    if normalized == "0":
        return False
    return None


def evaluate_findings(swaps, swaps_known, zswap_enabled, vm, config, mem_total_bytes=None, ttm=None):
    zram_swaps = [swap for swap in swaps if swap["isZram"]]
    disk_swaps = [swap for swap in swaps if not swap["isZram"]]
    disk_swap_bytes = sum(swap["sizeBytes"] for swap in disk_swaps)
    has_active_zram = bool(zram_swaps)
    has_generator = bool(config["zramGeneratorDevices"])
    has_zramswap = bool(config["zramswapDefaultEnabled"])
    has_any_config = has_generator or has_zramswap
    is_masked = bool(config.get("zramGeneratorMasked"))

    findings = []

    if not has_active_zram and is_masked and not has_any_config:
        if swaps_known and not disk_swaps:
            findings.append({
                "code": "no_swap",
                "severity": "warning",
                "message": "zram-generator is masked and no backing disk swap is active; configure a disk swapfile of at least 1x RAM.",
            })
        else:
            findings.append({
                "code": "zram_intentionally_masked",
                "severity": "info",
                "message": "zram-generator is intentionally masked to /dev/null; relying on backing disk swap.",
            })
    elif not has_active_zram and not has_any_config:
        findings.append({
            "code": "no_zram_configured",
            "severity": "warning",
            "message": "No active zram swap device and no zram-generator or zramswap configuration found.",
        })

    if has_any_config and swaps_known and not has_active_zram:
        findings.append({
            "code": "zram_configured_but_inactive",
            "severity": "warning",
            "message": "zram configuration files exist, but no zram device is active in swap.",
        })

    if zswap_enabled is True and has_active_zram:
        findings.append({
            "code": "zswap_and_zram_both_active",
            "severity": "warning",
            "message": "Both zswap and zram are active, which can cause double compression and wasted RAM.",
        })

    if has_active_zram and disk_swaps:
        max_disk_priority = max(swap["priority"] for swap in disk_swaps)
        if any(swap["priority"] <= max_disk_priority for swap in zram_swaps):
            findings.append({
                "code": "zram_priority_not_above_disk_swap",
                "severity": "warning",
                "message": "Active zram swap priority is not strictly higher than disk swap priority.",
            })

    if has_active_zram and vm["pageCluster"] is not None and vm["pageCluster"] > 0:
        findings.append({
            "code": "page_cluster_nonzero_with_zram",
            "severity": "warning",
            "message": "vm.page-cluster is greater than 0 while zram is active; set it to 0 to disable swap readahead.",
        })

    if has_generator and has_zramswap:
        findings.append({
            "code": "dual_zram_managers_detected",
            "severity": "warning",
            "message": "Both systemd-zram-generator and /etc/default/zramswap appear enabled; use only one manager.",
        })

    if swaps_known and disk_swaps and mem_total_bytes is not None and disk_swap_bytes < mem_total_bytes:
        findings.append({
            "code": "disk_swap_below_ram",
            "severity": "warning",
            "message": "Active disk swap is smaller than physical RAM; size backing disk swap to at least 1x RAM for a safety valve when zram fills.",
        })

    if ttm and ttm.get("present"):
        pages_limit = ttm.get("pagesLimit")
        pct = ttm.get("pagesLimitPctOfMemTotal")
        if pages_limit == 0 or (pct is not None and pct <= 55.0):
            findings.append({
                "code": "ttm_pages_limit_default",
                "severity": "info",
                "message": (
                    "TTM pages_limit is at or near the kernel default (50% of MemTotal). "
                    "On unified-memory GPU inference hosts, raise ttm.pages_limit and "
                    "ttm.page_pool_size to avoid starving GPU memory allocations."
                ),
            })

    has_warning = any(item["severity"] == "warning" for item in findings)
    has_masked_info = any(item["code"] == "zram_intentionally_masked" for item in findings)
    if not has_warning and not has_masked_info:
        findings.append({
            "code": "ok",
            "severity": "ok",
            "message": "Active zram swap configuration passes all read-only checks.",
        })

    return findings


def _collect_zram_devices(read_text, list_dir, run, checks):
    block_entries = list_dir("/sys/block")
    if block_entries is not None:
        checks.append({"check": "sysfs-zram", "status": "ok"})
        zram_names = sorted(
            (name for name in block_entries if ZRAM_BLOCK_RE.match(name)),
            key=lambda name: int(name[4:]),
        )
        devices = []
        for name in zram_names:
            base = f"/sys/block/{name}"
            disk_size = _parse_int(read_text(f"{base}/disksize"))
            algorithm, available = parse_comp_algorithm(read_text(f"{base}/comp_algorithm"))
            orig, compr, total, limit, max_used = parse_mm_stat(read_text(f"{base}/mm_stat"))
            devices.append({
                "name": f"/dev/{name}",
                "diskSizeBytes": disk_size,
                "algorithm": algorithm,
                "availableAlgorithms": available,
                "origDataBytes": orig,
                "comprDataBytes": compr,
                "memUsedTotalBytes": total,
                "memLimitBytes": limit,
                "memUsedMaxBytes": max_used,
                "compressionRatio": _compression_ratio(orig, compr),
            })
        return devices

    checks.append({"check": "sysfs-zram", "status": "unavailable"})
    zramctl_json = run(["zramctl", "--output-all", "--bytes", "--json"])
    checks.append({"check": "zramctl-json", "status": zramctl_json["status"]})
    if zramctl_json["status"] == "ok":
        return parse_zramctl_json(zramctl_json["output"])
    if zramctl_json["status"] == "command-failed":
        zramctl_table = run([
            "zramctl",
            "--bytes",
            "--noheadings",
            "--output",
            "NAME,DISKSIZE,DATA,COMPR,ALGORITHM,TOTAL,MEM-LIMIT,MEM-USED",
        ])
        checks.append({"check": "zramctl-table", "status": zramctl_table["status"]})
        if zramctl_table["status"] == "ok":
            return parse_zramctl_table(zramctl_table["output"])
    return []


def _collect_config(read_text, list_dir, read_link, checks):
    generator_files = []
    generator_devices = []

    etc_path = "/etc/systemd/zram-generator.conf"
    vendor_path = "/usr/lib/systemd/zram-generator.conf"
    zram_generator_masked = read_link(etc_path) == "/dev/null"
    vendor_text = read_text(vendor_path)
    vendor_present = vendor_text is not None

    candidate_entries = []
    if not zram_generator_masked:
        etc_text = read_text(etc_path)
        if etc_text is not None:
            candidate_entries.append((etc_path, etc_text))
        elif vendor_present:
            candidate_entries.append((vendor_path, vendor_text))

    dropin_dir = "/etc/systemd/zram-generator.conf.d"
    dropin_entries = list_dir(dropin_dir)
    if dropin_entries is not None:
        for entry in dropin_entries:
            if entry.endswith(".conf"):
                path = f"{dropin_dir}/{entry}"
                content = read_text(path)
                if content is not None:
                    candidate_entries.append((path, content))

    for path, content in candidate_entries:
        generator_files.append(path)
        for device in parse_zram_generator_devices(content):
            if device not in generator_devices:
                generator_devices.append(device)

    zramswap_text = read_text("/etc/default/zramswap")
    zramswap_present = zramswap_text is not None
    zramswap_enabled = parse_zramswap_enabled(zramswap_text) if zramswap_present else False

    checks.append({"check": "zram-config", "status": "ok"})
    return {
        "zramGeneratorFiles": generator_files,
        "zramGeneratorDevices": generator_devices,
        "zramGeneratorMasked": zram_generator_masked,
        "vendorZramGeneratorPresent": vendor_present,
        "zramswapDefaultPresent": zramswap_present,
        "zramswapDefaultEnabled": zramswap_enabled,
    }


def _collect_ttm(read_text, list_dir, mem_total_bytes, checks):
    pages_limit_text = read_text("/sys/module/ttm/parameters/pages_limit")
    page_pool_size_text = read_text("/sys/module/ttm/parameters/page_pool_size")
    present = (
        pages_limit_text is not None
        or page_pool_size_text is not None
        or list_dir("/sys/module/ttm") is not None
    )
    if not present:
        checks.append({"check": "ttm-parameters", "status": "unavailable"})
        return {
            "present": False,
            "pagesLimit": None,
            "pagesLimitBytes": None,
            "pagePoolSize": None,
            "pagePoolSizeBytes": None,
            "pagesLimitPctOfMemTotal": None,
        }

    checks.append({"check": "ttm-parameters", "status": "ok"})
    pages_limit = _parse_int(pages_limit_text)
    page_pool_size = _parse_int(page_pool_size_text)

    if pages_limit is not None and pages_limit > 0:
        pages_limit_bytes = pages_limit * TTM_PAGE_SIZE_BYTES
        pages_limit_pct = (
            round((pages_limit_bytes / mem_total_bytes) * 100, 1)
            if mem_total_bytes
            else None
        )
    else:
        pages_limit_bytes = None
        pages_limit_pct = None

    if page_pool_size is not None and page_pool_size > 0:
        page_pool_size_bytes = page_pool_size * TTM_PAGE_SIZE_BYTES
    else:
        page_pool_size_bytes = None

    return {
        "present": True,
        "pagesLimit": pages_limit,
        "pagesLimitBytes": pages_limit_bytes,
        "pagePoolSize": page_pool_size,
        "pagePoolSizeBytes": page_pool_size_bytes,
        "pagesLimitPctOfMemTotal": pages_limit_pct,
    }


def _collect_ip_nonlocal_bind(read_text, checks):
    ipv4 = _parse_sysctl_bool(read_text("/proc/sys/net/ipv4/ip_nonlocal_bind"))
    ipv6 = _parse_sysctl_bool(read_text("/proc/sys/net/ipv6/ip_nonlocal_bind"))
    readable = sum(1 for value in (ipv4, ipv6) if value is not None)
    status = "ok" if readable == 2 else ("partial" if readable == 1 else "unavailable")
    checks.append({"check": "ip-nonlocal-bind", "status": status})
    return {
        "ipv4": ipv4,
        "ipv6": ipv6,
    }


def collect(read_text=read_file, list_dir=list_entries, run=run_command, read_link=None):
    if read_link is None:
        read_link = read_symlink if read_text is read_file else (lambda _path: None)
    checks = []

    meminfo_text = read_text("/proc/meminfo")
    checks.append({"check": "meminfo", "status": "ok" if meminfo_text is not None else "unavailable"})
    memory = parse_meminfo(meminfo_text)

    swaps = []
    swaps_known = False
    proc_swaps_text = read_text("/proc/swaps")
    if proc_swaps_text is not None:
        checks.append({"check": "proc-swaps", "status": "ok"})
        swaps = parse_proc_swaps(proc_swaps_text)
        swaps_known = True
    else:
        checks.append({"check": "proc-swaps", "status": "unavailable"})
        swapon_result = run(["swapon", "--show", "--bytes"])
        checks.append({"check": "swapon", "status": swapon_result["status"]})
        if swapon_result["status"] == "ok":
            swaps = parse_swapon_bytes(swapon_result["output"])
            swaps_known = True

    zram_devices = _collect_zram_devices(read_text, list_dir, run, checks)

    zswap_text = read_text("/sys/module/zswap/parameters/enabled")
    checks.append({"check": "zswap-enabled", "status": "ok" if zswap_text is not None else "unavailable"})
    zswap_enabled = parse_zswap_enabled(zswap_text)

    vm_paths = {
        "swappiness": "/proc/sys/vm/swappiness",
        "pageCluster": "/proc/sys/vm/page-cluster",
        "watermarkBoostFactor": "/proc/sys/vm/watermark_boost_factor",
        "watermarkScaleFactor": "/proc/sys/vm/watermark_scale_factor",
    }
    vm = {key: _parse_int(read_text(path)) for key, path in vm_paths.items()}
    readable_vm = sum(1 for value in vm.values() if value is not None)
    vm_status = "ok" if readable_vm == len(vm_paths) else ("partial" if readable_vm > 0 else "unavailable")
    checks.append({"check": "vm-sysctl", "status": vm_status})

    psi_text = read_text("/proc/pressure/memory")
    checks.append({"check": "memory-pressure", "status": "ok" if psi_text is not None else "unavailable"})
    memory_pressure = parse_memory_pressure(psi_text)

    if swaps_known:
        zram_swap_bytes = sum(swap["sizeBytes"] for swap in swaps if swap["isZram"])
        disk_swap_bytes = sum(swap["sizeBytes"] for swap in swaps if not swap["isZram"])
        total_swap_bytes = zram_swap_bytes + disk_swap_bytes
    else:
        zram_swap_bytes = None
        disk_swap_bytes = None
        total_swap_bytes = None

    config = _collect_config(read_text, list_dir, read_link, checks)
    ttm = _collect_ttm(read_text, list_dir, memory["memTotalBytes"], checks)
    ip_nonlocal_bind = _collect_ip_nonlocal_bind(read_text, checks)
    findings = evaluate_findings(
        swaps,
        swaps_known,
        zswap_enabled,
        vm,
        config,
        mem_total_bytes=memory["memTotalBytes"],
        ttm=ttm,
    )
    status = "warning" if any(item["severity"] == "warning" for item in findings) else "ok"

    return {
        "readOnly": True,
        "memory": memory,
        "swapSummary": {
            "memTotalBytes": memory["memTotalBytes"],
            "diskSwapBytes": disk_swap_bytes,
            "zramSwapBytes": zram_swap_bytes,
            "totalSwapBytes": total_swap_bytes,
        },
        "swaps": swaps,
        "zramDevices": zram_devices,
        "zswapEnabled": zswap_enabled,
        "vm": vm,
        "memoryPressure": memory_pressure,
        "config": config,
        "ttm": ttm,
        "ipNonlocalBind": ip_nonlocal_bind,
        "status": status,
        "findings": findings,
        "limitations": [
            "Sysfs and procfs snapshots reflect state at inspection time only.",
            "Missing files, kernel modules, or tools leave those fields null.",
            "Active swap inspection does not verify boot-time persistence until config is checked.",
        ],
        "checks": checks,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Read Linux zram, swap, zswap, and VM sysctl state without modifying the host."
    )
    parser.add_argument("--json", action="store_true", help="Print JSON output (default).")
    parser.parse_args(argv)
    print(json.dumps(collect(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
