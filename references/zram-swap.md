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

## Disk swap coexistence and hibernation

zram lives in volatile RAM, so it cannot store a hibernation image for `resume=`. Keep a disk swapfile or swap partition if the host needs hibernation or a safety valve for cold, incompressible pages.

- Set disk swap priority lower than zram (for example, `pri=-1` in `/etc/fstab` against zram `swap-priority = 100`).
- Optionally configure `writeback-device = /dev/...` in `[zram0]` on kernels built with `CONFIG_ZRAM_WRITEBACK` to push idle or incompressible pages to backing storage.
- On cgroup v2 hosts, remember that `memory.swap.max` limits total swap usage across zram and disk swap combined. Verify container and systemd slice limits before relying on zram for burst headroom.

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

Sources: [Linux kernel zram documentation](https://docs.kernel.org/admin-guide/blockdev/zram.html), [systemd-zram-generator](https://github.com/systemd/zram-generator), [Linux kernel VM sysctl documentation](https://docs.kernel.org/admin-guide/sysctl/vm.html).
