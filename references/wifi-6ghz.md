# Harden Linux Wi-Fi for unattended servers

Run the bundled checker without sudo first:

```bash
python3 scripts/check_wifi_environment.py
```

The checker runs read-only queries with `iw dev`, `iw phy`, `iw dev <IFACE> link`, `iw dev <IFACE> get power_save`, cached `iw dev <IFACE> scan dump`, `nmcli --terse --fields IN-USE,FREQ,SIGNAL,SSID device wifi list --rescan no`, `nmcli --terse --fields TYPE,UUID connection show --active`, `nmcli --terse --fields 802-11-wireless.band,802-11-wireless.bssid,802-11-wireless.powersave,connection.autoconnect,connection.autoconnect-retries connection show uuid <UUID>`, and `journalctl -u wpa_supplicant --since "-1 hour" --no-pager -n 200`. It compares SSIDs in memory only to count same-band access points and signal gaps. It never requests a scan, disconnects Wi-Fi, modifies a profile, or prints SSIDs, BSSIDs, connection names, UUIDs, hostnames, raw journal lines, or passwords. Missing tools, permission errors, and empty scan caches leave evidence unknown or not observed. Do not interpret missing data as proof that no 6 GHz access point or roaming problem exists. The script does not install packages automatically.

## Interpret the findings

The checker emits structured items in `findings` and a `warningCount` summary. Review each finding against the host's setup:

| Finding code | Severity | Meaning | Action |
| --- | --- | --- | --- |
| `6ghz_without_band_lock` | `warning` | Current link or cached AP is 6 GHz and `802-11-wireless.band` is not `a` | Ask the user to confirm applying `802-11-wireless.band a`. |
| `bssid_pinned_to_weaker_ap` | `warning` | `802-11-wireless.bssid` is pinned while a same-SSID AP on the same band is at least 15 percentage points stronger | Clear `802-11-wireless.bssid ""` so the host can associate with the stronger AP. |
| `bssid_pinned_on_multi_ap_network` | `warning` | `802-11-wireless.bssid` is pinned on a multi-AP network (2 or more APs on the same SSID and band) | Clear `802-11-wireless.bssid ""` to allow failover when one AP reboots. |
| `bssid_pinned` | `info` | `802-11-wireless.bssid` is pinned and only one AP was observed | Verify whether pinning is intentional. Unbind it if the network uses mesh APs. |
| `powersave_not_disabled` | `warning` | Profile `802-11-wireless.powersave` is not `disable` or live `iw dev <IFACE> get power_save` reports `on` | Set `802-11-wireless.powersave 2` and verify `Power save: off` after reconnecting. |
| `autoconnect_disabled` | `warning` | `connection.autoconnect` is `no` | Set `connection.autoconnect yes` for unattended hosts. |
| `autoconnect_retries_finite` | `warning` | `connection.autoconnect-retries` is non-zero (default `-1` stops after 4 retries) | Set `connection.autoconnect-retries 0` so NetworkManager retries indefinitely after AP outages. |
| `wpa_supplicant_stuck_scan` | `warning` | Recent `wpa_supplicant` logs show rejected scan triggers from a pending scan | Check driver stability (such as `mt7921e`), reduce roaming churn, and consider a gateway watchdog. |
| `frequent_wnm_roaming_steering` | `warning` | Recent `wpa_supplicant` logs show 3 or more 802.11v WNM steering events in the last hour | Lock to 5 GHz and disable router AP steering for this host. |
| `frequent_wifi_disassociations` | `warning` | Recent `wpa_supplicant` logs show 3 or more non-local disassociations in the last hour | Inspect AP signal, power save state, and router steering settings. |

"Wi-Fi 6" (802.11ax) is not the same as the 6 GHz band. Use actual MHz frequencies instead of marketing names or channel numbers, which repeat across bands. The checker classifies 2400 to 2500 MHz as 2.4 GHz, 5000 to 5924 MHz as 5 GHz, and 5925 to 7125 MHz as 6 GHz. Usable spectrum varies by regulatory domain. PHY 6 GHz capability alone does not prove a 6 GHz environment exists.

## Why these four settings matter

- **5 GHz band lock without BSSID pinning.** Locking `802-11-wireless.band a` prevents 6 GHz 802.11v WNM band-steering disconnects and 2.4 GHz fallback. Leaving `802-11-wireless.bssid` empty avoids locking a stationary server onto a distant AP and preserves failover across multi-AP mesh nodes if one AP reboots.
- **Profile and live power save off.** Setting `802-11-wireless.powersave 2` instructs NetworkManager to disable power save on connect. Always verify live state with `iw dev <IFACE> get power_save`, because some drivers or power-management daemons re-enable power save after association.
- **Unlimited reconnect retries.** NetworkManager defaults `connection.autoconnect-retries` to `-1` (4 attempts). If a router or AP restarts for several minutes, the server exhausts 4 retries and stays offline until manual intervention. Setting `connection.autoconnect yes` and `connection.autoconnect-retries 0` keeps it retrying until the AP returns.
- **`wpa_supplicant` scan lockups and WNM steering.** Some drivers, including `mt7921e`, can enter a pending-scan lockup after repeated 802.11v WNM steering or disassociations, logging `Reject scan trigger since one is already pending`. Once stuck, the interface stops reassociating on its own until Wi-Fi is cycled or the driver reloads.

## Ask for confirmation before modifying a profile

When `confirmBandLockRecommended` is `true` or `warningCount` is greater than 0, ask the user to confirm before changing NetworkManager settings. State which findings triggered the recommendation and include these four points:

- **Why.** Applying the 5 GHz band lock, clearing any pinned BSSID, disabling power save, and setting unlimited autoconnect retries reduces WNM steering drops and prevents permanent offline states after router reboots.
- **Roaming impact.** Setting `802-11-wireless.band a` with `802-11-wireless.bssid ""` keeps multi-AP roaming and failover within 5 GHz while blocking 6 GHz and 2.4 GHz switching.
- **Persistence.** NetworkManager writes the change to disk (for example `/etc/netplan/90-NM-*.yaml` on Ubuntu Netplan or `/etc/NetworkManager/system-connections/`), so it survives reboots.
- **Interruption warning.** Running `nmcli con up` causes a brief reconnect of about 1 to 3 seconds. Preserve an independent access path or confirm that the brief drop is acceptable.

When `activeWifiProfileBandLock` is already `a` and `warningCount` is `0`, report that the profile passes the read-only checks and skip the confirmation prompt.

## Pre-check, apply, verify, and rollback

Do not modify the host's Wi-Fi profile, router, VPN, routes, or regulatory domain without user confirmation. Prefer Ethernet for an unattended server when available and desired by its owner.

1. Pre-check the active NetworkManager connection profile `<CON>`, live power save state, and recent `wpa_supplicant` logs:

```bash
nmcli -g 802-11-wireless.band,802-11-wireless.bssid,802-11-wireless.powersave,connection.autoconnect,connection.autoconnect-retries con show "<CON>"
iw dev <IFACE> link
iw dev <IFACE> get power_save
journalctl -u wpa_supplicant --since "-1 hour" --no-pager -n 200
```

2. Apply the hardened Wi-Fi profile settings after the user confirms:

```bash
sudo nmcli con modify "<CON>" 802-11-wireless.band a 802-11-wireless.bssid "" 802-11-wireless.powersave 2 connection.autoconnect yes connection.autoconnect-retries 0 && sudo nmcli con up "<CON>"
```

3. Verify the saved profile, active link frequency, and live power save state:

```bash
nmcli -g 802-11-wireless.band,802-11-wireless.bssid,802-11-wireless.powersave,connection.autoconnect,connection.autoconnect-retries con show "<CON>"
iw dev <IFACE> link
iw dev <IFACE> get power_save
python3 scripts/check_wifi_environment.py
```

4. Roll back to defaults if needed:

```bash
sudo nmcli con modify "<CON>" 802-11-wireless.band "" 802-11-wireless.bssid "" 802-11-wireless.powersave default connection.autoconnect yes connection.autoconnect-retries -1 && sudo nmcli con up "<CON>"
```

Compare disconnect events under the same workload before and after the change.

## Router-side steering recommendation

Client-side settings reduce disconnects, but an aggressive mesh controller can still send 802.11v BSS Transition Management kicks or deauthenticate stationary clients. When the router or AP controller supports per-client or per-SSID options, disable AP steering, band steering, and forced 802.11v roaming for stationary headless servers.

## Optional gateway-watchdog recovery

If a host uses a Wi-Fi adapter that enters a pending-scan lockup (such as `mt7921e` logging repeated `Reject scan trigger since one is already pending`), profile hardening alone may not recover a stuck driver. With explicit host authorization and an independent backup access path, you can install a lightweight systemd timer that checks reachability to the default gateway every minute and recovers after N consecutive failed minutes (for example 3 to 5 minutes):

1. First cycle the NetworkManager connection (`nmcli con up "<CON>"` or `nmcli radio wifi off && sleep 2 && nmcli radio wifi on`).
2. If the default gateway remains unreachable after the connection cycle, reload the Wi-Fi kernel module (for example `modprobe -r mt7921e && modprobe mt7921e`) and bring `<CON>` back up.
3. Enforce a cooldown between recovery attempts (for example 10 minutes) so a prolonged router outage does not cause continuous interface resets.

Do not install a recovery timer without user approval, and test the rollback command (`systemctl disable --now <timer>`) before relying on it.

Source: [NetworkManager nmcli reference](https://networkmanager.pages.freedesktop.org/NetworkManager/NetworkManager/nmcli.html) (`device wifi list --rescan no`, `connection show`).
