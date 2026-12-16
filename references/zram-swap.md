# Configure compressed zram swap

Use zram to absorb memory spikes in compressed RAM before the kernel falls back to disk swap or invokes the OOM killer. Reading this guide does not authorize changing a host. Inspect the host read-only first, back up existing files, and apply only authorized changes.

## Inspect first

Run the bundled read-only checker without sudo:

```bash
python3 scripts/check_zram_swap.py
```

The checker reads `/proc/meminfo`, `/proc/swaps`, `/sys/block/zram*`, `/sys/module/zswap/parameters/enabled`, `/proc/sys/vm/*`, `/proc/pressure/memory`, and zram configuration files. It never enables or disables swap, writes sysctls, or runs `systemctl`.

If you prefer manual inspection, collect the same baseline directly:

```bash
swapon --show --bytes
zramctl --output-all --bytes
cat /sys/module/zswap/parameters/enabled
sysctl vm.swappiness vm.page-cluster vm.watermark_boost_factor vm.watermark_scale_factor
cat /proc/pressure/memory
ls -la /etc/systemd/zram-generator.conf /etc/systemd/zram-generator.conf.d /etc/default/zramswap 2>/dev/null
```

Interpret the checker findings before editing configuration:

| Finding | Meaning | Action |
| --- | --- | --- |
| `ok` | Active zram passes all read-only checks | Record the baseline. Make no change unless sizing or algorithm tuning is requested. |
| `no_zram_configured` | No active zram device and no manager config found | Install and configure `systemd-zram-generator` if authorized. |
| `zram_configured_but_inactive` | Config files exist, but no zram device is in active swap | Inspect `systemctl status systemd-zram-setup@zram0.service` and journal logs before changing config. |
| `zswap_and_zram_both_active` | Both `zswap` and `zram` are enabled | Disable `zswap` so pages are not compressed twice. |
| `zram_priority_not_above_disk_swap` | A zram swap priority is less than or equal to disk swap priority | Set `swap-priority = 100` so zram fills before disk swap. |
| `page_cluster_nonzero_with_zram` | `vm.page-cluster` is greater than `0` while zram is active | Set `vm.page-cluster = 0` to disable swap readahead for random 4 KiB zram access. |
| `dual_zram_managers_detected` | Both `systemd-zram-generator` and `/etc/default/zramswap` appear enabled | Remove or disable one manager so they do not race over `/dev/zram0`. |
| `disk_swap_below_ram` | Active disk swap exists and `diskSwapBytes < memTotalBytes` (zram-only hosts without disk swap do not trigger this) | Resize or replace the backing disk swapfile so total disk swap is at least `1x` physical RAM at low priority (`pri=-1`). |

## Choose one zram manager

Use `systemd-zram-generator` on systemd hosts. It creates native swap units during boot and reloads cleanly without shell init scripts.

Install the package for your distribution:

- Debian and Ubuntu: `sudo apt install systemd-zram-generator`
- Fedora: `sudo dnf install zram-generator`
- Arch Linux: `sudo pacman -S zram-generator`

Do not run `systemd-zram-generator` and legacy `zram-tools` (`/etc/default/zramswap`) at the same time. If `zram-tools` is already installed and you migrate to `systemd-zram-generator`, disable `zramswap.service` or remove `zram-tools` first.

## Configure systemd-zram-generator

Back up any existing `/etc/systemd/zram-generator.conf` or drop-ins under `/etc/systemd/zram-generator.conf.d/` before editing. Create or update `/etc/systemd/zram-generator.conf`:

```ini
[zram0]
zram-size = min(ram / 2, 16384)
compression-algorithm = zstd
swap-priority = 100
```

Choose `zram-size` and `compression-algorithm` for the host workload:

- **Sizing.** `ram / 2` (50% of RAM) is a conservative default for general servers. Workloads with compressible anonymous memory can use up to `ram` (100% of RAM) when the observed compression ratio stays above 2:1. Bound the size with `min(...)` if you want a hard ceiling in MiB.
- **Compression algorithm.** `zstd` gives higher compression ratios and fits more pages into RAM at higher CPU cost. `lzo-rle` and `lz4` give lower latency and lower CPU overhead with larger compressed footprints. Check `/sys/block/zram0/comp_algorithm` for algorithms supported by the running kernel.
- **Swap priority.** Set `swap-priority = 100` so the kernel always allocates zram before any disk swapfile or swap partition (typically priority `-1` or `-2`).

## Keep zswap disabled when using zram

`zswap` intercepts pages bound for disk swap and compresses them in a separate RAM pool. Running `zswap` alongside `zram` wastes RAM and CPU cycles by compressing pages in two layers and complicating eviction.

Check `/sys/module/zswap/parameters/enabled`. If it prints `Y` or `1`, disable `zswap` in the kernel command line by adding `zswap.enabled=0` to the bootloader configuration, then regenerate the bootloader config and plan a reboot window. For an immediate runtime change on an authorized host, write `0` to `/sys/module/zswap/parameters/enabled` only if you also make the boot parameter persistent.

## Disk swap sizing, coexistence, and hibernation

zram lives in volatile RAM, so it cannot store a hibernation image for `resume=`. Keep a backing disk swapfile or swap partition if the host needs hibernation or a safety valve for cold, incompressible pages.

### Backing disk swapfile sizing policy

Size the backing disk swapfile or swap partition to at least `1x` physical RAM (for example, `16 GiB` on a `16 GiB` host) and assign it a low priority (`pri=-1` in `/etc/fstab`) below `zram0` (`swap-priority = 100`).

Tiny default swapfiles such as `512 MiB` or `2 GiB` fill immediately once zram saturates with cold or incompressible pages (model weights, encrypted buffers, or media streams). When the backing swapfile is too small, the kernel loses its overflow valve and triggers abrupt OOM kills instead of paging cold memory out cleanly.

- Set disk swap priority lower than zram (for example, `pri=-1` in `/etc/fstab` against zram `swap-priority = 100`).
- Optionally configure `writeback-device = /dev/...` in `[zram0]` on kernels built with `CONFIG_ZRAM_WRITEBACK` to push idle or incompressible pages to backing storage.
- On `ext4` and `xfs`, create the swapfile with `fallocate -l <size> /swapfile` (fall back to `dd if=/dev/zero` only if the filesystem rejects `fallocate`). On `btrfs`, create the swapfile with `btrfs filesystem mkswapfile --size <size> /swapfile` or set `chattr +C` on an empty file before writing it, so copy-on-write and compression stay disabled.

Back up `/etc/fstab` before changing disk swap. On an authorized host with sufficient free disk space (`df -h /`), create and enable a `16 GiB` backing swapfile on `ext4` or `xfs`:

```bash
sudo cp -a /etc/fstab /etc/fstab.bak.$(date +%Y%m%d%H%M%S)
sudo fallocate -l 16G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon -p -1 /swapfile
```

Persist the swapfile in `/etc/fstab` (replace any existing entry for an older, smaller swapfile before deactivating and removing the old file):

```fstab
/swapfile none swap sw,pri=-1 0 0
```

Verify active swap priority, total backing swap size, and `fstab` syntax:

```bash
swapon --show --bytes
sudo findmnt --verify --tab-file /etc/fstab
python3 scripts/check_zram_swap.py
```

To roll back a newly added `/swapfile`, disable it, remove the file, and restore the `/etc/fstab` backup:

```bash
sudo swapoff /swapfile
sudo rm -f /swapfile
sudo cp -a /etc/fstab.bak.<timestamp> /etc/fstab
swapon --show
```

## Systemd cgroup v2 memory and swap policy

On cgroup v2 hosts, `MemorySwapMax` (`memory.swap.max`) caps zram and disk swap combined. The kernel does not separate compressed RAM swap from disk swap inside a unit's swap accounting. Setting an arbitrary cap such as `MemorySwapMax=1G` discards the host's zram capacity for that service and causes premature swap saturation or OOM kills even when gigabytes of zram and backing disk swap remain free.

Choose unit memory limits by host class:

- **Dedicated single-service or heavy-model worker hosts** (such as AI/ML inference or GPU worker servers): reserve about `2.5` to `3 GiB` (roughly `20%` of RAM) for the kernel, SSH, monitoring, and VPN so the host stays reachable under load. Set `MemoryHigh` around `70%` to `75%` of RAM (for example, `11G` on a `15` to `16 GiB` host), `MemoryMax` around `80%` of RAM (for example, `12G` on a `15` to `16 GiB` host), and `MemorySwapMax` equal to `MemoryMax` (for example, `12G`, or matching the host swap budget) instead of a `1G` cap.
- **Shared multi-tenant or development hosts**: keep tighter per-job or per-slice `MemoryMax` caps sized to each workload so one job cannot starve peers, while aligning `MemorySwapMax` with workload headroom instead of hardcoding `1G` when zram is available.

Back up any existing drop-in before editing. Create `/etc/systemd/system/<service>.service.d/memory.conf` for a dedicated worker on a `15` to `16 GiB` host:

```ini
[Service]
MemoryHigh=11G
MemoryMax=12G
MemorySwapMax=12G
```

Reload systemd and apply the drop-in (restart the service only when authorized for a service interruption, or apply live with `systemctl set-property` where appropriate):

```bash
sudo systemctl daemon-reload
sudo systemctl restart <service>.service
```

Verify the effective cgroup v2 limits on the running unit:

```bash
systemctl show -p MemoryHigh -p MemoryMax -p MemorySwapMax <service>.service
```

To roll back the drop-in, remove `/etc/systemd/system/<service>.service.d/memory.conf` (or restore its backup), reload systemd, and restart the unit when authorized:

```bash
sudo rm -f /etc/systemd/system/<service>.service.d/memory.conf
sudo systemctl daemon-reload
sudo systemctl restart <service>.service
systemctl show -p MemoryHigh -p MemoryMax -p MemorySwapMax <service>.service
```

## Tune VM sysctl parameters

Check which keys the running kernel exposes under `/proc/sys/vm/` before writing a sysctl drop-in. Apply only keys that exist on the host. Back up any existing file, then write `/etc/sysctl.d/99-zram.conf`:

```ini
vm.swappiness = 100
vm.page-cluster = 0
vm.watermark_boost_factor = 0
vm.watermark_scale_factor = 125
```

Adjust each key to match the swap layout:

- `vm.swappiness`: On Linux 5.8 and later, values from `100` to `180` encourage reclaiming anonymous pages into fast zram rather than evicting file cache when zram is the sole or primary swap. Keep `60` to `100` when low-priority disk swap is also active and you want to limit disk writeback.
- `vm.page-cluster = 0`: Disables multi-page swap readahead. zram has no rotational seek penalty, so reading extra neighboring pages wastes CPU on unneeded decompression.
- `vm.watermark_boost_factor = 0`: Prevents the kernel from inflating memory watermarks after fragmentation events.
- `vm.watermark_scale_factor = 125`: Gives `kswapd` slightly more headroom to reclaim in the background before allocations stall in direct reclaim.

## Activate and verify

Reload systemd, start the generated zram setup unit, and apply sysctl settings:

```bash
sudo systemctl daemon-reload
sudo systemctl start systemd-zram-setup@zram0.service
sudo sysctl --system
```

Verify active swap priority, algorithm, compression stats, unit state, and sysctl values:

```bash
swapon --show
zramctl
systemctl status systemd-zram-setup@zram0.service --no-pager
sysctl vm.swappiness vm.page-cluster vm.watermark_boost_factor vm.watermark_scale_factor
python3 scripts/check_zram_swap.py
```

Confirm that `/dev/zram0` appears in `swapon --show` at priority `100`, `zramctl` shows the expected size and algorithm, and `check_zram_swap.py` reports `"status": "ok"`.

## Roll back

To undo changes made during a run, deactivate `/dev/zram0`, stop the unit, restore the backed-up configuration files, and reload systemd and sysctl:

```bash
sudo swapoff /dev/zram0
sudo systemctl stop systemd-zram-setup@zram0.service
```

Remove `/etc/systemd/zram-generator.conf` and `/etc/sysctl.d/99-zram.conf` if this run created them, or restore their backups if they existed before. Removing or restoring `/etc/systemd/zram-generator.conf` stops the generator from recreating `systemd-zram-setup@zram0.service` on reload or boot. Then reload both subsystems and verify with `swapon --show` and `sysctl`:

```bash
sudo systemctl daemon-reload
sudo sysctl --system
swapon --show
```

Sources: [Linux kernel zram documentation](https://docs.kernel.org/admin-guide/blockdev/zram.html), [systemd-zram-generator](https://github.com/systemd/zram-generator), [Linux kernel VM sysctl documentation](https://docs.kernel.org/admin-guide/sysctl/vm.html), [systemd.resource-control](https://www.freedesktop.org/software/systemd/man/latest/systemd.resource-control.html).
