# Detect a Wi-Fi 6 GHz environment

Run the bundled checker without sudo first:

```bash
python3 scripts/check_wifi_environment.py
```

It uses `iw dev`, `iw phy`, `iw dev INTERFACE link`, cached `iw dev INTERFACE scan dump`, and NetworkManager's `IN-USE,FREQ` fields with `--rescan no`. It never requests a scan, disconnects Wi-Fi, changes a profile, or prints SSIDs/BSSIDs/passwords. Missing tools, permission errors and empty scan caches leave evidence unknown or “not observed”; do not interpret them as proof that no 6 GHz access point exists. It does not install packages automatically.

Distinguish these results:

| Evidence | Meaning | Action |
| --- | --- | --- |
| Current connection frequency is 6 GHz | This host is using the band | Suggest temporarily disabling 6 GHz Wi-Fi or selecting 5 GHz, then compare stability. |
| A cached nearby AP frequency is 6 GHz | A 6 GHz environment was observed; cache may be stale | Give the same suggestion as an optional diagnostic trial and state whether this host is currently connected on 6 GHz. |
| PHY lists 6 GHz, without a link or observed AP | The adapter advertises capability, possibly disabled by regulatory policy | Do not claim a 6 GHz environment was detected. |
| No 6 GHz entry or insufficient information | Not observed, or unknown | State the coverage and missing information; do not claim absence. |

“Wi-Fi 6” / 802.11ax is not the same as the 6 GHz band. Use actual MHz frequencies, not marketing names or channel numbers, which repeat across bands. The checker classifies 5925–7125 MHz as 6 GHz, including the special 5935 MHz channel; usable spectrum varies by regulatory domain.

When current or cached AP evidence shows 6 GHz, tell the user: **“检测到 6 GHz Wi-Fi 环境，建议暂时关闭 6 GHz、改用 5 GHz 做稳定性对照，排除网络不稳定因素。”** Include which evidence triggered this suggestion. This is a troubleshooting trial, not a claim that all 6 GHz networks are unstable or that the incident's cause has been proven.

Do not modify the host's Wi-Fi, router, VPN, routes or country setting without the user's relevant authorization. Changing a remote host's band can drop its only connection; use an existing independent access path when performing an authorized trial. Prefer Ethernet for a server when available and desired by its owner. Compare disconnect events and the same workload before/after; save enough information to restore the previous connection.

Source: [NetworkManager nmcli reference](https://networkmanager.pages.freedesktop.org/NetworkManager/NetworkManager/nmcli.html) (`device wifi list --rescan no`).
