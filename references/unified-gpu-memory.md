# Configure unified-memory GPU pools and overlay VPN binding

Use this guide to tune Intel `xe` and `ttm` memory pools on unified-memory GPU hosts, keep small transient scratch files on `tmpfs`, and prevent container boot races on overlay VPN interfaces. Reading this guide does not authorize changing a host. Inspect the host read-only first, back up existing files, and apply only authorized changes.

For zram-disabled inference policy, Ubuntu 26.04 `systemd-zram-generator` masking, and cgroup v2 `MemoryHigh` file-page-cache sizing, see [the zram swap guide](zram-swap.md).

## Tune Intel xe and TTM unified-memory GPU pools

On 16 GiB Intel Lunar Lake and other unified-memory iGPU inference hosts, Linux reports about `15.29 GiB` of `MemTotal` because hardware and BIOS reserve roughly `700 MiB`. The upstream Linux `ttm` module defaults `ttm.pages_limit` to 50% of `MemTotal`, or about `7.65 GiB`. That default ceiling starves GPU inference even when `13.5` to `14 GiB` of RAM is free.

`ttm.pages_limit` is a ceiling, not a pre-allocation. When the GPU is idle, it consumes `0` bytes of RAM.

`ttm.page_pool_size` caps how many freed GPU pages the `ttm` pool retains for reuse. Setting `ttm.page_pool_size` below `ttm.pages_limit` stops freed GPU allocations from holding RAM indefinitely after a model unloads.

Calculate page counts from GiB using 4 KiB pages:

```text
pages = GiB * 262144
```

Target about 75% of physical RAM for `ttm.pages_limit` and 50% of physical RAM for `ttm.page_pool_size`:

| Physical RAM | `ttm.pages_limit` (75%) | `ttm.page_pool_size` (50%) |
| --- | --- | --- |
| `16 GiB` | `12.0 GiB` (`3145728` pages) | `8.0 GiB` (`2097152` pages) |
| `32 GiB` | `24.0 GiB` (`6291456` pages) | `16.0 GiB` (`4194304` pages) |
| `64 GiB` | `48.0 GiB` (`12582912` pages) | `32.0 GiB` (`8388608` pages) |

### Inspect current TTM parameters

Collect the current `ttm` module parameters and kernel command line without changing the host:

```bash
cat /sys/module/ttm/parameters/pages_limit
cat /sys/module/ttm/parameters/page_pool_size
cat /proc/cmdline
python3 scripts/check_zram_swap.py
```

### Configure GRUB for TTM limits

Back up any existing `/etc/default/grub.d/99-ttm-memory.cfg` before editing. On a 16 GiB unified-memory host, write `/etc/default/grub.d/99-ttm-memory.cfg` with `12.0 GiB` for `ttm.pages_limit` and `8.0 GiB` for `ttm.page_pool_size`:

```bash
sudo tee /etc/default/grub.d/99-ttm-memory.cfg <<'EOF'
GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT ttm.pages_limit=3145728 ttm.page_pool_size=2097152"
EOF
```

Adjust the two page counts from the scaling table for 32 GiB or 64 GiB hosts.

Regenerate the GRUB configuration and reboot during an authorized maintenance window:

```bash
sudo update-grub
sudo reboot
```

### Verify TTM parameters

After the host boots, verify the kernel command line, active module parameters, and read-only checker output:

```bash
cat /proc/cmdline
cat /sys/module/ttm/parameters/pages_limit
cat /sys/module/ttm/parameters/page_pool_size
python3 scripts/check_zram_swap.py
```

On a 16 GiB host, confirm `pages_limit` prints `3145728` and `page_pool_size` prints `2097152`.

### Roll back TTM parameters

Remove `/etc/default/grub.d/99-ttm-memory.cfg` (or restore its backup), regenerate GRUB, and reboot during an authorized window:

```bash
sudo rm -f /etc/default/grub.d/99-ttm-memory.cfg
sudo update-grub
sudo reboot
```

## Keep small bounded scratch files on tmpfs

Store short audio clips, media frames, and similar transient scratch files bounded to tens of MiB on RAM `tmpfs` (such as `/tmp`) rather than on NVMe storage. Writing small, high-churn temporary files to disk wears NVMe endurance without saving meaningful RAM. Reserve disk-backed scratch paths for artifacts that exceed a small fixed MiB budget.

## Fix overlay VPN IP binding boot races

When a container or daemon binds a port explicitly to an overlay VPN interface IP (such as a WireGuard or mesh overlay VPN address) instead of `0.0.0.0`, `dockerd` often starts before the overlay interface assigns its IP. This boot race occurs when the VPN unit runs as `Type=simple` or when the VPN unit declares `After=docker.service`.

Docker fails container network setup with `Exit 128: cannot assign requested address`. Docker `RestartPolicy=unless-stopped` does not retry network-setup failures, so the container remains permanently exited after every reboot.

Do not add `After=<vpn>.service` to `docker.service` without checking the VPN unit dependencies first. Some overlay VPN units already declare `After=docker.service`. Adding the reverse dependency creates a systemd ordering cycle.

Fix the root cause by enabling `net.ipv4.ip_nonlocal_bind = 1` (and `net.ipv6.ip_nonlocal_bind = 1` when binding IPv6 overlay addresses) in `/etc/sysctl.d/99-overlay-nonlocal-bind.conf`.

Enabling non-local bind is safe for explicit overlay bindings:

- Sockets and Docker `nftables` or `iptables` DNAT rules still match only the bound overlay IP, never `0.0.0.0`.
- The change creates no systemd unit cycles.
- The setting takes effect immediately without a reboot and survives overlay VPN interface restarts.

### Inspect current non-local bind settings

Check the current sysctl state and run the read-only checker:

```bash
sysctl net.ipv4.ip_nonlocal_bind net.ipv6.ip_nonlocal_bind
python3 scripts/check_zram_swap.py
```

### Apply non-local bind sysctls

Back up any existing `/etc/sysctl.d/99-overlay-nonlocal-bind.conf`, then write the drop-in and reload sysctl:

```bash
sudo tee /etc/sysctl.d/99-overlay-nonlocal-bind.conf <<'EOF'
net.ipv4.ip_nonlocal_bind = 1
net.ipv6.ip_nonlocal_bind = 1
EOF
sudo sysctl --system
```

Omit `net.ipv6.ip_nonlocal_bind = 1` if the host disables IPv6 or does not bind IPv6 overlay addresses.

### Verify non-local bind settings

Confirm the runtime sysctl values and checker output:

```bash
sysctl net.ipv4.ip_nonlocal_bind net.ipv6.ip_nonlocal_bind
python3 scripts/check_zram_swap.py
```

Confirm `net.ipv4.ip_nonlocal_bind = 1` is active.

### Roll back non-local bind settings

Remove `/etc/sysctl.d/99-overlay-nonlocal-bind.conf` (or restore its backup), reset the runtime values to `0`, and reload sysctl:

```bash
sudo rm -f /etc/sysctl.d/99-overlay-nonlocal-bind.conf
sudo sysctl -w net.ipv4.ip_nonlocal_bind=0
sudo sysctl -w net.ipv6.ip_nonlocal_bind=0
sudo sysctl --system
sysctl net.ipv4.ip_nonlocal_bind net.ipv6.ip_nonlocal_bind
```

## Related guides

See [the zram swap guide](zram-swap.md) for the zram-disabled inference policy, Ubuntu 26.04 `systemd-zram-generator` masking, and cgroup v2 `MemoryHigh` file-page-cache sizing.

Sources: [Linux kernel parameters](https://docs.kernel.org/admin-guide/kernel-parameters.html), [Linux kernel IP sysctl documentation](https://docs.kernel.org/networking/ip-sysctl.html).
