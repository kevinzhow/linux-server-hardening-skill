# Detect a Wi-Fi 6 GHz environment and confirm 5 GHz band lock

Run the bundled checker without sudo first:

```bash
python3 scripts/check_wifi_environment.py
```

The checker runs read-only queries with `iw dev`, `iw phy`, `iw dev INTERFACE link`, cached `iw dev INTERFACE scan dump`, `nmcli --terse --fields IN-USE,FREQ device wifi list --rescan no`, `nmcli --terse --fields TYPE,UUID connection show --active`, and `nmcli --terse --fields 802-11-wireless.band,802-11-wireless.powersave connection show uuid <UUID>`. It never requests a scan, disconnects Wi-Fi, changes a profile, or prints SSIDs, BSSIDs, connection names, UUIDs, or passwords. Missing tools, permission errors, and empty scan caches leave evidence unknown or not observed. Do not interpret missing data as proof that no 6 GHz access point exists. The script does not install packages automatically.

## Interpret the evidence

Distinguish these results:

| Evidence | Meaning | Action |
| --- | --- | --- |
| Current link or cached nearby AP is 6 GHz, and `activeWifiProfileBandLock` is not `a` | A 6 GHz environment is present and the active Wi-Fi profile can still steer onto 6 GHz | Ask the user to confirm applying a 5 GHz band lock (`802-11-wireless.band a`). Do not stop at a passive suggestion, and do not execute silently without confirmation. |
| Current link or cached nearby AP is 6 GHz, and `activeWifiProfileBandLock` is `a` | A 6 GHz environment is present, and the active Wi-Fi profile is already locked to 5 GHz | Report that 5 GHz band lock is already configured. Do not re-prompt. |
| PHY lists 6 GHz without a link or observed AP | The adapter advertises capability, possibly disabled by regulatory policy | Do not claim a 6 GHz environment was detected. |
| No 6 GHz entry or insufficient information | Not observed or unknown | State coverage and missing information. Do not claim absence. |

"Wi-Fi 6" (802.11ax) is not the same as the 6 GHz band. Use actual MHz frequencies instead of marketing names or channel numbers, which repeat across bands. The checker classifies 5925 to 7125 MHz as 6 GHz, including the 5935 MHz channel. Usable spectrum varies by regulatory domain.

## Ask for confirmation before applying 5 GHz band lock

When `environment6GHzObserved` is `true` and `activeWifiProfileBandLock` is not `a` (`confirmBandLockRecommended` is `true`), explicitly ask the user to confirm applying the 5 GHz band lock. State which evidence triggered the check (current link frequency or cached nearby AP frequency) and include these four points:

- **Why:** locking to 5 GHz prevents 6 GHz 802.11v WNM band-steering disconnects and driver authentication failures even when the host is currently associated on 5 GHz.
- **Roaming impact:** setting `802-11-wireless.band a` without pinning `bssid` preserves multi-AP and mesh roaming within 5 GHz while preventing 6 GHz and 2.4 GHz switching.
- **Persistence:** NetworkManager writes the change to disk (for example `/etc/netplan/90-NM-*.yaml` on Ubuntu Netplan or `/etc/NetworkManager/system-connections/`), so it survives reboots.
- **Interruption warning:** `nmcli con up` causes a brief reconnect of about 1 to 3 seconds. Preserve an independent access path or confirm that the brief drop is acceptable.

When `activeWifiProfileBandLock` is already `a`, report that 5 GHz band lock is already configured and skip the confirmation prompt.

## Pre-check, apply, verify, and rollback

Do not modify the host's Wi-Fi profile, router, VPN, routes, or regulatory domain without user confirmation. Prefer Ethernet for an unattended server when available and desired by its owner.

1. Pre-check the active NetworkManager connection profile `<CON>`:

```bash
nmcli -g 802-11-wireless.band,802-11-wireless.bssid,802-11-wireless.powersave con show "<CON>"
```

2. Apply the 5 GHz band lock after the user confirms. For unattended servers, optionally include `802-11-wireless.powersave 2` to disable Wi-Fi power save in the same update:

```bash
sudo nmcli con modify "<CON>" 802-11-wireless.band a 802-11-wireless.powersave 2 && sudo nmcli con up "<CON>"
```

3. Verify the saved profile, active link frequency, and power save state:

```bash
nmcli -g 802-11-wireless.band,802-11-wireless.powersave con show "<CON>"
iw dev <IFACE> link
iw dev <IFACE> get power_save
```

4. Roll back to defaults if needed:

```bash
sudo nmcli con modify "<CON>" 802-11-wireless.band "" 802-11-wireless.powersave default && sudo nmcli con up "<CON>"
```

Compare disconnect events under the same workload before and after the change.

Source: [NetworkManager nmcli reference](https://networkmanager.pages.freedesktop.org/NetworkManager/NetworkManager/nmcli.html) (`device wifi list --rescan no`, `connection show`).
