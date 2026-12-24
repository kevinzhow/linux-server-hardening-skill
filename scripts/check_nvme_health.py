#!/usr/bin/env python3
import argparse
import json
import os
import re
import shlex
import shutil
import subprocess

KNOWN_DRAM_LESS_CONTROLLERS = {
    "fe19:0001": {
        "family": "TenaFe TC2200/TC2201",
        "dramLess": True,
        "risk": "high",
    },
    "1987:5027": {
        "family": "Phison PS5027-E27T",
        "dramLess": True,
        "risk": "elevated",
    },
}

PCIE_LINK_ASPM_FILES = (
    "l0s_aspm",
    "l1_aspm",
    "l1_1_aspm",
    "l1_2_aspm",
    "l1_1_pcipm",
    "l1_2_pcipm",
)

JOURNAL_FINDING_RULES = (
    (
        "aerCorrectableRxErrCount",
        "pcie_aer_rxerr_detected",
        "PCIe AER correctable RxErr events",
    ),
    (
        "aerUncorrectableCount",
        "pcie_aer_uncorrectable_detected",
        "PCIe AER uncorrectable errors",
    ),
    (
        "nvmeTimeoutOrResetCount",
        "nvme_timeout_or_reset_detected",
        "NVMe timeout or controller reset events",
    ),
    (
        "nvmeGenctrMismatchCount",
        "nvme_genctr_mismatch_detected",
        "NVMe command generation counter (genctr) mismatches",
    ),
    (
        "dmarFaultCount",
        "dmar_fault_detected",
        "IOMMU DMAR fault events",
    ),
)

REMEDIATION_SNIPPETS = {
    "grubNvmeStabilityDropin": (
        "# /etc/default/grub.d/99-nvme-stability.cfg\n"
        'GRUB_CMDLINE_LINUX_DEFAULT="${GRUB_CMDLINE_LINUX_DEFAULT} '
        'nvme_core.default_ps_max_latency_us=0 nvme.max_host_mem_size_mb=0 '
        'pcie_aspm=off pcie_port_pm=off"'
    ),
    "grubUnattendedDropin": (
        "# /etc/default/grub.d/99-unattended.cfg\n"
        "GRUB_RECORDFAIL_TIMEOUT=5"
    ),
    "sysctlRecoveryDropin": (
        "# /etc/sysctl.d/99-hang-recovery.conf\n"
        "kernel.panic = 10\n"
        "kernel.panic_on_oops = 1"
    ),
}

NVME_CONTROLLER_RE = re.compile(r"^nvme\d+$")
PCI_ID_RE = re.compile(r"^(?:0x|0X)?([0-9a-fA-F]{1,4})$")
GRUB_ASSIGN_RE = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)(\+?=)(.*)$")
GRUB_CMDLINE_REF_RE = re.compile(
    r"\$\{GRUB_CMDLINE_LINUX_DEFAULT\}|\$GRUB_CMDLINE_LINUX_DEFAULT\b"
)
GRUB_HMB_TYPO_RE = re.compile(r"\bnvme_core\.max_host_mem_size_mb\b")

AER_RXERR_RE = re.compile(r"(?:\bAER:.*Correct(?:able|ed).*\bRxErr\b|\[\s*0\]\s+RxErr\b)")
AER_UNCORRECTABLE_RE = re.compile(r"\bAER:\s+Uncorrectable\b")
NVME_TIMEOUT_RESET_RE = re.compile(
    r"\bnvme\d+\b.*(?:timeout|aborting reset|Disabling device after reset failure)",
    re.IGNORECASE,
)
NVME_GENCTR_RE = re.compile(r"\bnvme\d+\b.*genctr mismatch", re.IGNORECASE)
DMAR_FAULT_RE = re.compile(r"\bDMAR:.*fault reason\b", re.IGNORECASE)
HMB_ALLOCATED_RE = re.compile(
    r"allocated\s+(\d+)\s+MiB\s+host\s+memory\s+buffer", re.IGNORECASE
)
HMB_ABOVE_LIMIT_RE = re.compile(
    r"min\s+host\s+memory.*above\s+limit", re.IGNORECASE
)


def read_file(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return None


def list_entries_with_status(path):
    try:
        return {"status": "ok", "entries": sorted(os.listdir(path))}
    except PermissionError:
        return {"status": "permission-denied", "entries": []}
    except OSError:
        return {"status": "unavailable", "entries": []}


def run_command(args):
    if shutil.which(args[0]) is None:
        return {"status": "tool-unavailable", "output": ""}
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=10,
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


def _clean_text(text):
    if text is None:
        return None
    cleaned = text.strip()
    return cleaned if cleaned else None


def parse_pci_id(text):
    if text is None:
        return None
    match = PCI_ID_RE.match(text.strip())
    if not match:
        return None
    return match.group(1).lower().zfill(4)


def parse_cmdline(text):
    result = {
        "nvmeCoreDefaultPsMaxLatencyUs": None,
        "nvmeMaxHostMemSizeMb": None,
        "nvmeCoreMaxHostMemSizeMbTypo": False,
        "nvmeCoreMaxHostMemSizeMbTypoValue": None,
        "pcieAspm": None,
        "pciePortPm": None,
        "nvmeQuirks": None,
        "iommu": None,
    }
    if not text:
        return result
    try:
        tokens = shlex.split(text)
    except ValueError:
        tokens = text.split()

    for token in tokens:
        if "=" not in token:
            continue
        key, raw_value = token.split("=", 1)
        value = raw_value.strip()
        if key == "nvme_core.default_ps_max_latency_us":
            result["nvmeCoreDefaultPsMaxLatencyUs"] = _parse_int(value)
        elif key == "nvme.max_host_mem_size_mb":
            result["nvmeMaxHostMemSizeMb"] = _parse_int(value)
        elif key == "nvme_core.max_host_mem_size_mb":
            result["nvmeCoreMaxHostMemSizeMbTypo"] = True
            result["nvmeCoreMaxHostMemSizeMbTypoValue"] = value if value else None
        elif key == "pcie_aspm":
            result["pcieAspm"] = value if value else None
        elif key == "pcie_port_pm":
            result["pciePortPm"] = value if value else None
        elif key == "nvme.quirks":
            result["nvmeQuirks"] = value if value else None
        elif key == "iommu":
            result["iommu"] = value if value else None
    return result


def _strip_shell_comment(line):
    in_single = False
    in_double = False
    escaped = False
    for index, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and not in_single:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            continue
        if ch == "#" and not in_single and not in_double:
            if index == 0 or line[index - 1].isspace():
                return line[:index]
    return line


def _unquote_shell_value(value):
    cleaned = value.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"'):
        return cleaned[1:-1].strip()
    return cleaned


def parse_grub_configs(main_text, dropins):
    files_read = []
    recordfail_timeout = None
    cmdline_overwrite_dropins = []
    grub_has_hmb_typo = False

    entries = []
    if main_text is not None:
        files_read.append("/etc/default/grub")
        entries.append((None, main_text))

    for filename, text in sorted(dropins or [], key=lambda item: item[0]):
        if text is None:
            continue
        full_path = filename if filename.startswith("/") else f"/etc/default/grub.d/{filename}"
        files_read.append(full_path)
        entries.append((filename, text))

    for dropin_name, text in entries:
        for raw_line in text.splitlines():
            active = _strip_shell_comment(raw_line).strip()
            if not active:
                continue
            if GRUB_HMB_TYPO_RE.search(active):
                grub_has_hmb_typo = True
            match = GRUB_ASSIGN_RE.match(active)
            if not match:
                continue
            key, operator, rhs = match.group(1), match.group(2), match.group(3)
            if key == "GRUB_RECORDFAIL_TIMEOUT" and operator == "=":
                val = _unquote_shell_value(rhs)
                if not val:
                    recordfail_timeout = None
                else:
                    parsed_int = _parse_int(val)
                    recordfail_timeout = parsed_int if parsed_int is not None else val
            elif (
                dropin_name is not None
                and key == "GRUB_CMDLINE_LINUX_DEFAULT"
                and operator == "="
                and not GRUB_CMDLINE_REF_RE.search(rhs)
            ):
                if dropin_name not in cmdline_overwrite_dropins:
                    cmdline_overwrite_dropins.append(dropin_name)

    return {
        "present": bool(files_read),
        "filesRead": files_read,
        "recordfailTimeout": recordfail_timeout,
        "cmdlineOverwriteDropins": cmdline_overwrite_dropins,
        "grubHasHmbTypo": grub_has_hmb_typo,
    }


def parse_kernel_journal(text):
    counts = {
        "aerCorrectableRxErrCount": 0,
        "aerUncorrectableCount": 0,
        "nvmeTimeoutOrResetCount": 0,
        "nvmeGenctrMismatchCount": 0,
        "dmarFaultCount": 0,
        "hmbAllocatedMiB": None,
        "hmbAboveLimitCount": 0,
    }
    if not text:
        return counts

    for line in text.splitlines():
        if AER_RXERR_RE.search(line):
            counts["aerCorrectableRxErrCount"] += 1
        if AER_UNCORRECTABLE_RE.search(line):
            counts["aerUncorrectableCount"] += 1
        if NVME_TIMEOUT_RESET_RE.search(line):
            counts["nvmeTimeoutOrResetCount"] += 1
        if NVME_GENCTR_RE.search(line):
            counts["nvmeGenctrMismatchCount"] += 1
        if DMAR_FAULT_RE.search(line):
            counts["dmarFaultCount"] += 1
        hmb_match = HMB_ALLOCATED_RE.search(line)
        if hmb_match:
            counts["hmbAllocatedMiB"] = int(hmb_match.group(1))
        if HMB_ABOVE_LIMIT_RE.search(line):
            counts["hmbAboveLimitCount"] += 1
    return counts


def evaluate_findings(controllers, kernel_params, recovery, journal):
    findings = []
    has_nvme = bool(controllers)
    dramless_controllers = [c for c in controllers if c.get("knownDramLess")]

    cmdline = kernel_params["cmdline"]
    effective = kernel_params["effective"]
    grub = recovery["grub"]
    pstore = recovery["pstore"]
    current_boot = journal["currentBoot"]
    previous_boot = journal["previousBoot"]

    if cmdline.get("nvmeCoreMaxHostMemSizeMbTypo") or grub.get("grubHasHmbTypo"):
        findings.append({
            "code": "nvme_core_hmb_typo",
            "severity": "fail",
            "message": (
                "Found invalid kernel parameter nvme_core.max_host_mem_size_mb, which Linux "
                "silently ignores; replace it with nvme.max_host_mem_size_mb=0."
            ),
        })

    apst_missing = False
    hmb_missing = False
    aspm_missing = False
    port_pm_missing = False

    if has_nvme:
        if effective.get("nvmeCoreDefaultPsMaxLatencyUs") != 0:
            apst_missing = True
            findings.append({
                "code": "nvme_apst_not_disabled",
                "severity": "fail",
                "message": (
                    "NVMe APST is not disabled (effective nvme_core.default_ps_max_latency_us != 0); "
                    "set nvme_core.default_ps_max_latency_us=0."
                ),
            })

        hmb_allocated_mib = current_boot.get("hmbAllocatedMiB")
        sysfs_hmb_active = any((c.get("hmbSysfs") or 0) > 0 for c in controllers)
        if (
            effective.get("nvmeMaxHostMemSizeMb") != 0
            or (hmb_allocated_mib is not None and hmb_allocated_mib > 0)
            or sysfs_hmb_active
        ):
            hmb_missing = True
            risk_note = (
                " Known DRAM-less NVMe controller present, increasing controller reset and hang risk."
                if dramless_controllers
                else ""
            )
            findings.append({
                "code": "nvme_hmb_not_disabled",
                "severity": "fail",
                "message": (
                    "NVMe Host Memory Buffer (HMB) is not disabled; set nvme.max_host_mem_size_mb=0."
                    f"{risk_note}"
                ),
            })

        active_aspm_states = [
            f"{c['name']}:{state}"
            for c in controllers
            for state in c.get("activeLinkAspmStates", [])
        ]
        if effective.get("pcieAspm") != "off" or active_aspm_states:
            aspm_missing = True
            state_note = (
                f" Active PCIe link ASPM substates: {', '.join(active_aspm_states)}."
                if active_aspm_states
                else ""
            )
            findings.append({
                "code": "pcie_aspm_not_disabled",
                "severity": "fail",
                "message": f"PCIe ASPM is not disabled; set pcie_aspm=off.{state_note}",
            })

        if effective.get("pciePortPm") != "off":
            port_pm_missing = True
            findings.append({
                "code": "pcie_port_pm_not_disabled",
                "severity": "fail",
                "message": "PCIe port power management is not disabled; set pcie_port_pm=off.",
            })

        if dramless_controllers:
            families = ", ".join(
                sorted({c["controllerFamily"] for c in dramless_controllers if c.get("controllerFamily")})
            )
            all_four_active = not (apst_missing or hmb_missing or aspm_missing or port_pm_missing)
            findings.append({
                "code": "known_dramless_nvme_controller",
                "severity": "info" if all_four_active else "warning",
                "message": (
                    f"Detected known DRAM-less NVMe controller ({families}) with all mandatory "
                    "NVMe/PCIe stability parameters active."
                    if all_four_active
                    else f"Detected known DRAM-less NVMe controller ({families}) without all mandatory "
                    "NVMe/PCIe stability parameters active."
                ),
            })

    kernel_panic = recovery.get("kernelPanic")
    if kernel_panic is None:
        findings.append({
            "code": "kernel_panic_not_configured",
            "severity": "warning",
            "message": "Unable to read /proc/sys/kernel/panic; verify kernel.panic is set to a positive value (e.g. 10).",
        })
    elif kernel_panic <= 0:
        findings.append({
            "code": "kernel_panic_not_configured",
            "severity": "fail",
            "message": f"kernel.panic is {kernel_panic}; set kernel.panic = 10 so unattended hosts auto-reboot on panic.",
        })

    panic_on_oops = recovery.get("kernelPanicOnOops")
    if panic_on_oops is None:
        findings.append({
            "code": "kernel_panic_on_oops_disabled",
            "severity": "warning",
            "message": "Unable to read /proc/sys/kernel/panic_on_oops; verify kernel.panic_on_oops = 1.",
        })
    elif panic_on_oops != 1:
        findings.append({
            "code": "kernel_panic_on_oops_disabled",
            "severity": "fail",
            "message": f"kernel.panic_on_oops is {panic_on_oops}; set kernel.panic_on_oops = 1 to escalate oops to panic reboot.",
        })

    recordfail_timeout = grub.get("recordfailTimeout")
    if grub.get("present") and (
        recordfail_timeout is None
        or (isinstance(recordfail_timeout, int) and recordfail_timeout < 0)
    ):
        findings.append({
            "code": "grub_recordfail_timeout_missing",
            "severity": "fail",
            "message": "GRUB_RECORDFAIL_TIMEOUT is missing or negative; set GRUB_RECORDFAIL_TIMEOUT=5 so an unclean reboot cannot stall indefinitely at the GRUB menu.",
        })

    overwrite_dropins = grub.get("cmdlineOverwriteDropins") or []
    if overwrite_dropins:
        findings.append({
            "code": "grub_cmdline_dropin_overwrite",
            "severity": "fail",
            "message": (
                "GRUB drop-in(s) overwrite GRUB_CMDLINE_LINUX_DEFAULT without preserving "
                f"${{GRUB_CMDLINE_LINUX_DEFAULT}}: {', '.join(overwrite_dropins)}."
            ),
        })

    sysfs_pstore_count = pstore["sysfs"].get("artifactCount") or 0
    systemd_pstore_count = pstore["systemd"].get("artifactCount") or 0
    if sysfs_pstore_count > 0:
        findings.append({
            "code": "pstore_crash_artifacts_present",
            "severity": "fail",
            "message": (
                f"Found {sysfs_pstore_count} active crash artifact(s) in /sys/fs/pstore"
                + (
                    f" and {systemd_pstore_count} archived artifact(s) in /var/lib/systemd/pstore"
                    if systemd_pstore_count > 0
                    else ""
                )
                + "."
            ),
        })
    elif systemd_pstore_count > 0:
        findings.append({
            "code": "pstore_crash_artifacts_present",
            "severity": "warning",
            "message": f"Found {systemd_pstore_count} archived crash artifact(s) in /var/lib/systemd/pstore.",
        })

    for field, code, label in JOURNAL_FINDING_RULES:
        cur_count = current_boot.get(field, 0)
        prev_count = previous_boot.get(field, 0)
        if cur_count > 0:
            prev_note = f" ({prev_count} in previous boot)" if prev_count > 0 else ""
            findings.append({
                "code": code,
                "severity": "fail",
                "message": f"Detected {cur_count} {label} in current boot kernel journal{prev_note}.",
            })
        elif prev_count > 0:
            findings.append({
                "code": code,
                "severity": "warning",
                "message": f"Detected {prev_count} {label} in previous boot kernel journal.",
            })

    fail_count = sum(1 for item in findings if item["severity"] == "fail")
    warning_count = sum(1 for item in findings if item["severity"] == "warning")
    if fail_count == 0 and warning_count == 0:
        findings.append({
            "code": "ok",
            "severity": "ok",
            "message": "NVMe stability, PCIe power management, and unattended crash recovery checks pass.",
        })

    return findings


def _collect_controllers(read_text, list_dir, checks):
    nvme_dir = list_dir("/sys/class/nvme")
    checks.append({"check": "sysfs-nvme", "status": nvme_dir["status"]})
    if nvme_dir["status"] != "ok":
        return []

    names = sorted(
        (entry for entry in nvme_dir["entries"] if NVME_CONTROLLER_RE.match(entry)),
        key=lambda name: int(name[4:]),
    )
    controllers = []
    for name in names:
        base = f"/sys/class/nvme/{name}"
        address = _clean_text(read_text(f"{base}/address"))
        vendor = None
        device = None
        pci_id = None
        link_aspm = {}
        if address:
            pci_base = f"/sys/bus/pci/devices/{address}"
            vendor = parse_pci_id(read_text(f"{pci_base}/vendor"))
            device = parse_pci_id(read_text(f"{pci_base}/device"))
            if vendor and device:
                pci_id = f"{vendor}:{device}"
            for substate in PCIE_LINK_ASPM_FILES:
                val = _parse_int(read_text(f"{pci_base}/link/{substate}"))
                if val is not None:
                    link_aspm[substate] = val

        known_info = KNOWN_DRAM_LESS_CONTROLLERS.get(pci_id) if pci_id else None
        active_link_aspm = [key for key, val in link_aspm.items() if val == 1]

        controllers.append({
            "name": name,
            "address": address,
            "model": _clean_text(read_text(f"{base}/model")),
            "firmwareRev": _clean_text(read_text(f"{base}/firmware_rev")),
            "quirks": _clean_text(read_text(f"{base}/quirks")),
            "state": _clean_text(read_text(f"{base}/state")),
            "transport": _clean_text(read_text(f"{base}/transport")),
            "hmbSysfs": _parse_int(read_text(f"{base}/hmb")),
            "pciVendor": vendor,
            "pciDevice": device,
            "pciId": pci_id,
            "knownDramLess": bool(known_info and known_info.get("dramLess")),
            "controllerFamily": known_info["family"] if known_info else None,
            "dramLessRisk": known_info["risk"] if known_info else None,
            "linkAspm": link_aspm,
            "activeLinkAspmStates": active_link_aspm,
        })
    return controllers


def _collect_kernel_params(read_text, checks):
    cmdline_text = read_text("/proc/cmdline")
    checks.append({
        "check": "proc-cmdline",
        "status": "ok" if cmdline_text is not None else "unavailable",
    })
    cmdline = parse_cmdline(cmdline_text)

    apst_live = _parse_int(
        read_text("/sys/module/nvme_core/parameters/default_ps_max_latency_us")
    )
    hmb_live = _parse_int(
        read_text("/sys/module/nvme/parameters/max_host_mem_size_mb")
    )
    readable = sum(1 for v in (apst_live, hmb_live) if v is not None)
    checks.append({
        "check": "nvme-module-params",
        "status": "ok" if readable == 2 else ("partial" if readable == 1 else "unavailable"),
    })

    effective_apst = (
        apst_live if apst_live is not None else cmdline["nvmeCoreDefaultPsMaxLatencyUs"]
    )
    effective_hmb = (
        hmb_live if hmb_live is not None else cmdline["nvmeMaxHostMemSizeMb"]
    )

    return {
        "cmdline": cmdline,
        "moduleParams": {
            "nvmeCoreDefaultPsMaxLatencyUs": apst_live,
            "nvmeMaxHostMemSizeMb": hmb_live,
        },
        "effective": {
            "nvmeCoreDefaultPsMaxLatencyUs": effective_apst,
            "nvmeMaxHostMemSizeMb": effective_hmb,
            "pcieAspm": cmdline["pcieAspm"],
            "pciePortPm": cmdline["pciePortPm"],
        },
    }


def _collect_pstore_dir(path, check_name, list_dir, checks):
    res = list_dir(path)
    status = res["status"]
    checks.append({"check": check_name, "status": status})
    if status != "ok":
        return {"path": path, "status": status, "artifactCount": None}
    artifacts = [entry for entry in res["entries"] if not entry.startswith(".")]
    return {"path": path, "status": "ok", "artifactCount": len(artifacts)}


def _collect_recovery(read_text, list_dir, checks):
    kernel_panic = _parse_int(read_text("/proc/sys/kernel/panic"))
    panic_on_oops = _parse_int(read_text("/proc/sys/kernel/panic_on_oops"))
    readable = sum(1 for v in (kernel_panic, panic_on_oops) if v is not None)
    checks.append({
        "check": "kernel-panic-sysctl",
        "status": "ok" if readable == 2 else ("partial" if readable == 1 else "unavailable"),
    })

    grub_main = read_text("/etc/default/grub")
    dropin_dir = list_dir("/etc/default/grub.d")
    dropins = []
    if dropin_dir["status"] == "ok":
        for entry in sorted(dropin_dir["entries"]):
            if entry.endswith(".cfg"):
                dropins.append((entry, read_text(f"/etc/default/grub.d/{entry}")))
    grub = parse_grub_configs(grub_main, dropins)
    grub_status = (
        "ok"
        if grub["present"]
        else ("permission-denied" if dropin_dir["status"] == "permission-denied" else "unavailable")
    )
    checks.append({"check": "grub-config", "status": grub_status})

    pstore = {
        "systemd": _collect_pstore_dir(
            "/var/lib/systemd/pstore", "pstore-systemd", list_dir, checks
        ),
        "sysfs": _collect_pstore_dir(
            "/sys/fs/pstore", "pstore-sysfs", list_dir, checks
        ),
    }

    return {
        "kernelPanic": kernel_panic,
        "kernelPanicOnOops": panic_on_oops,
        "grub": grub,
        "pstore": pstore,
    }


def _collect_journal(run, checks):
    current_res = run(["journalctl", "-k", "-b", "0", "--no-pager"])
    checks.append({"check": "journal-current-boot", "status": current_res["status"]})
    current_parsed = parse_kernel_journal(
        current_res["output"] if current_res["status"] == "ok" else ""
    )
    current_parsed["status"] = current_res["status"]

    prev_res = run(["journalctl", "-k", "-b", "-1", "--no-pager"])
    checks.append({"check": "journal-previous-boot", "status": prev_res["status"]})
    prev_parsed = parse_kernel_journal(
        prev_res["output"] if prev_res["status"] == "ok" else ""
    )
    prev_parsed["status"] = prev_res["status"]

    return {
        "currentBoot": current_parsed,
        "previousBoot": prev_parsed,
    }


def collect(read_text=read_file, list_dir=list_entries_with_status, run=run_command):
    checks = []
    controllers = _collect_controllers(read_text, list_dir, checks)
    kernel_params = _collect_kernel_params(read_text, checks)
    recovery = _collect_recovery(read_text, list_dir, checks)
    journal = _collect_journal(run, checks)

    findings = evaluate_findings(controllers, kernel_params, recovery, journal)
    fail_count = sum(1 for item in findings if item["severity"] == "fail")
    warning_count = sum(1 for item in findings if item["severity"] == "warning")
    if fail_count > 0:
        status = "fail"
    elif warning_count > 0:
        status = "warning"
    else:
        status = "ok"

    return {
        "readOnly": True,
        "controllers": controllers,
        "kernelParams": kernel_params,
        "recovery": recovery,
        "journal": journal,
        "status": status,
        "failCount": fail_count,
        "warningCount": warning_count,
        "findings": findings,
        "remediation": dict(REMEDIATION_SNIPPETS),
        "limitations": [
            "Sysfs, procfs, GRUB, and journal checks reflect state at inspection time only.",
            "Non-root users may get permission-denied for /sys/fs/pstore or unreadable journal scopes.",
            "GRUB drop-in parsing checks static config assignments and does not run grub-mkconfig.",
        ],
        "checks": checks,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Read Linux NVMe stability, PCIe power management, and unattended recovery state without modifying the host."
    )
    parser.add_argument("--json", action="store_true", help="Print JSON output (default).")
    parser.parse_args(argv)
    print(json.dumps(collect(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
