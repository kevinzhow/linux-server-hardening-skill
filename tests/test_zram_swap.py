import contextlib
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location(
    'zram', Path(__file__).resolve().parents[1] / 'scripts/check_zram_swap.py')
zram = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(zram)

MUTATING_TOKENS = {
    'swapon': {'-a', '/dev/zram0'},
    'swapoff': None,
    'sysctl': {'-w'},
    'systemctl': None,
    'zramctl': {'--size', '-s', '--reset', '-r', '--algorithm', '-a'},
}


def healthy_files():
    return {
        '/proc/meminfo': (
            'MemTotal:       16777216 kB\n'
            'MemAvailable:   10485760 kB\n'
            'SwapTotal:      25165824 kB\n'
            'SwapFree:       24117248 kB\n'
        ),
        '/proc/swaps': (
            'Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n'
            '/dev/zram0                              partition\t8388608\t\t1048576\t\t100\n'
            '/swap.img                               file\t\t16777216\t0\t\t-1\n'
        ),
        '/sys/block/zram0/disksize': '8589934592\n',
        '/sys/block/zram0/comp_algorithm': 'lzo lzo-rle lz4 [zstd]\n',
        '/sys/block/zram0/mm_stat': '1073741824 357913941 370000000 0 500000000 100 0 0 0\n',
        '/sys/module/zswap/parameters/enabled': 'N\n',
        '/proc/sys/vm/swappiness': '100\n',
        '/proc/sys/vm/page-cluster': '0\n',
        '/proc/sys/vm/watermark_boost_factor': '0\n',
        '/proc/sys/vm/watermark_scale_factor': '125\n',
        '/proc/pressure/memory': (
            'some avg10=0.10 avg60=0.20 avg300=0.30 total=12345\n'
            'full avg10=0.00 avg60=0.05 avg300=0.10 total=678\n'
        ),
        '/etc/systemd/zram-generator.conf': '[zram0]\nzram-size = ram / 2\ncompression-algorithm = zstd\n',
    }


def healthy_dirs():
    return {
        '/sys/block': ['nvme0n1', 'zram0'],
        '/etc/systemd/zram-generator.conf.d': [],
    }


class ZramSwapCheckTests(unittest.TestCase):
    def collect(self, files, dirs=None, replies=None, links=None):
        dirs = {} if dirs is None else dirs
        replies = {} if replies is None else replies
        links = {} if links is None else links
        self.commands = []

        def read_text(path):
            return files.get(path)

        def list_dir(path):
            return dirs.get(path)

        def read_link(path):
            return links.get(path)

        def run(args):
            self.commands.append(tuple(args))
            value = replies.get(tuple(args))
            if isinstance(value, dict):
                return value
            return {
                'status': 'tool-unavailable' if value is None else 'ok',
                'output': value or '',
            }

        result = zram.collect(read_text=read_text, list_dir=list_dir, run=run, read_link=read_link)
        for command in self.commands:
            prog = command[0]
            if prog in MUTATING_TOKENS:
                forbidden = MUTATING_TOKENS[prog]
                self.assertIsNotNone(forbidden, f'unexpected mutating tool: {command}')
                for flag in forbidden:
                    self.assertNotIn(flag, command)
            if prog == 'swapon':
                self.assertEqual(command, ('swapon', '--show', '--bytes'))
        return result

    def finding_codes(self, result):
        return [item['code'] for item in result['findings']]

    def test_healthy_zram_above_disk_swap_is_ok(self):
        result = self.collect(healthy_files(), healthy_dirs())
        self.assertTrue(result['readOnly'])
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(self.finding_codes(result), ['ok'])
        self.assertEqual(result['memory']['memTotalBytes'], 16777216 * 1024)
        self.assertEqual(result['swapSummary'], {
            'memTotalBytes': 16777216 * 1024,
            'diskSwapBytes': 16777216 * 1024,
            'zramSwapBytes': 8388608 * 1024,
            'totalSwapBytes': 25165824 * 1024,
        })
        self.assertEqual(len(result['swaps']), 2)
        self.assertEqual(result['swaps'][0]['sizeBytes'], 8388608 * 1024)
        self.assertTrue(result['swaps'][0]['isZram'])
        self.assertFalse(result['swaps'][1]['isZram'])
        device = result['zramDevices'][0]
        self.assertEqual(device['algorithm'], 'zstd')
        self.assertEqual(device['diskSizeBytes'], 8589934592)
        self.assertEqual(device['compressionRatio'], 3.0)
        self.assertFalse(result['zswapEnabled'])
        self.assertEqual(result['memoryPressure']['some']['total'], 12345)

    def test_no_zram_configured_warns(self):
        files = {
            '/proc/meminfo': 'MemTotal: 8388608 kB\n',
            '/proc/swaps': (
                'Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n'
                '/swap.img                               file\t\t4194304\t\t0\t\t-1\n'
            ),
            '/sys/module/zswap/parameters/enabled': 'N\n',
            '/proc/sys/vm/page-cluster': '3\n',
        }
        result = self.collect(files, {'/sys/block': ['sda']})
        self.assertEqual(result['status'], 'warning')
        self.assertIn('no_zram_configured', self.finding_codes(result))
        self.assertNotIn('page_cluster_nonzero_with_zram', self.finding_codes(result))

    def test_zram_configured_but_inactive_warns(self):
        files = {
            '/proc/swaps': 'Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n',
            '/etc/systemd/zram-generator.conf': '[zram0]\nzram-size = ram / 2\n',
        }
        result = self.collect(files, {'/sys/block': []})
        self.assertEqual(result['status'], 'warning')
        self.assertIn('zram_configured_but_inactive', self.finding_codes(result))
        self.assertNotIn('no_zram_configured', self.finding_codes(result))

    def test_zswap_and_zram_both_active_warns(self):
        files = healthy_files()
        files['/sys/module/zswap/parameters/enabled'] = 'Y\n'
        result = self.collect(files, healthy_dirs())
        self.assertTrue(result['zswapEnabled'])
        self.assertEqual(result['status'], 'warning')
        self.assertIn('zswap_and_zram_both_active', self.finding_codes(result))

    def test_zram_priority_equal_or_below_disk_swap_warns(self):
        for zram_prio in ('-1', '-2'):
            with self.subTest(zram_prio=zram_prio):
                files = healthy_files()
                files['/proc/swaps'] = (
                    'Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n'
                    f'/dev/zram0                              partition\t8388608\t\t0\t\t{zram_prio}\n'
                    '/swap.img                               file\t\t4194304\t\t0\t\t-1\n'
                )
                result = self.collect(files, healthy_dirs())
                self.assertEqual(result['status'], 'warning')
                self.assertIn('zram_priority_not_above_disk_swap', self.finding_codes(result))

    def test_nonzero_page_cluster_with_active_zram_warns(self):
        files = healthy_files()
        files['/proc/sys/vm/page-cluster'] = '3\n'
        result = self.collect(files, healthy_dirs())
        self.assertEqual(result['status'], 'warning')
        self.assertIn('page_cluster_nonzero_with_zram', self.finding_codes(result))

    def test_dual_zram_managers_detected_and_disabled_zramswap_ignored(self):
        files = healthy_files()
        files.pop('/etc/systemd/zram-generator.conf')
        files['/etc/systemd/zram-generator.conf.d/10-zram.conf'] = '[zram0]\n'
        files['/etc/default/zramswap'] = 'ALGO=zstd\nPERCENT=50\n'
        dirs = healthy_dirs()
        dirs['/etc/systemd/zram-generator.conf.d'] = ['10-zram.conf']

        both_enabled = self.collect(files, dirs)
        self.assertEqual(both_enabled['status'], 'warning')
        self.assertIn('dual_zram_managers_detected', self.finding_codes(both_enabled))

        files['/etc/default/zramswap'] = 'ENABLED="false" # disabled\nPERCENT=50\n'
        zramswap_disabled = self.collect(files, dirs)
        self.assertTrue(zramswap_disabled['config']['zramswapDefaultPresent'])
        self.assertFalse(zramswap_disabled['config']['zramswapDefaultEnabled'])
        self.assertEqual(zramswap_disabled['status'], 'ok')
        self.assertNotIn('dual_zram_managers_detected', self.finding_codes(zramswap_disabled))

    def test_disk_swap_below_ram_warns(self):
        for disk_kb in (4194304, 2097152):
            with self.subTest(disk_kb=disk_kb):
                files = healthy_files()
                files['/proc/swaps'] = (
                    'Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n'
                    '/dev/zram0                              partition\t8388608\t\t1048576\t\t100\n'
                    f'/swap.img                               file\t\t{disk_kb}\t\t0\t\t-1\n'
                )
                result = self.collect(files, healthy_dirs())
                self.assertEqual(result['status'], 'warning')
                self.assertIn('disk_swap_below_ram', self.finding_codes(result))
                self.assertEqual(result['swapSummary'], {
                    'memTotalBytes': 16777216 * 1024,
                    'diskSwapBytes': disk_kb * 1024,
                    'zramSwapBytes': 8388608 * 1024,
                    'totalSwapBytes': (8388608 + disk_kb) * 1024,
                })

    def test_disk_swap_at_or_above_ram_is_ok(self):
        for mem_kb in (16777216, 15728640):
            with self.subTest(mem_kb=mem_kb):
                files = healthy_files()
                files['/proc/meminfo'] = (
                    f'MemTotal:       {mem_kb} kB\n'
                    'MemAvailable:   10485760 kB\n'
                    'SwapTotal:      25165824 kB\n'
                    'SwapFree:       24117248 kB\n'
                )
                result = self.collect(files, healthy_dirs())
                self.assertEqual(result['status'], 'ok')
                self.assertNotIn('disk_swap_below_ram', self.finding_codes(result))
                self.assertEqual(result['swapSummary']['memTotalBytes'], mem_kb * 1024)
                self.assertEqual(result['swapSummary']['diskSwapBytes'], 16777216 * 1024)

    def test_zram_only_host_does_not_trigger_disk_swap_below_ram(self):
        files = healthy_files()
        files['/proc/swaps'] = (
            'Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n'
            '/dev/zram0                              partition\t8388608\t\t1048576\t\t100\n'
        )
        result = self.collect(files, healthy_dirs())
        self.assertEqual(result['status'], 'ok')
        self.assertNotIn('disk_swap_below_ram', self.finding_codes(result))
        self.assertEqual(result['swapSummary'], {
            'memTotalBytes': 16777216 * 1024,
            'diskSwapBytes': 0,
            'zramSwapBytes': 8388608 * 1024,
            'totalSwapBytes': 8388608 * 1024,
        })

    def test_unavailable_swaps_leaves_swap_summary_fields_null(self):
        files = {
            '/proc/meminfo': 'MemTotal:       16777216 kB\n',
        }
        result = self.collect(files=files, dirs={}, replies={})
        self.assertNotIn('disk_swap_below_ram', self.finding_codes(result))
        self.assertEqual(result['swapSummary'], {
            'memTotalBytes': 16777216 * 1024,
            'diskSwapBytes': None,
            'zramSwapBytes': None,
            'totalSwapBytes': None,
        })

    def test_graceful_fallback_when_zswap_psi_sysfs_and_tools_absent(self):
        result = self.collect(files={}, dirs={}, replies={})
        self.assertIsNone(result['zswapEnabled'])
        self.assertIsNone(result['memoryPressure'])
        self.assertEqual(result['zramDevices'], [])
        self.assertEqual(result['swaps'], [])
        self.assertIn('no_zram_configured', self.finding_codes(result))
        check_statuses = {item['check']: item['status'] for item in result['checks']}
        self.assertEqual(check_statuses['zswap-enabled'], 'unavailable')
        self.assertEqual(check_statuses['memory-pressure'], 'unavailable')
        self.assertEqual(check_statuses['zramctl-json'], 'tool-unavailable')

    def test_command_fallbacks_when_proc_swaps_and_sysfs_unreadable(self):
        replies = {
            ('swapon', '--show', '--bytes'): (
                'NAME       TYPE      SIZE USED PRIO\n'
                '/dev/zram0 partition 4294967296 1048576 100\n'
            ),
            ('zramctl', '--output-all', '--bytes', '--json'): json.dumps({
                'zramdevices': [{
                    'name': '/dev/zram0',
                    'disksize': 4294967296,
                    'data': 2097152,
                    'compr': 1048576,
                    'total': 1100000,
                    'algorithm': 'lzo-rle',
                    'mem-limit': 0,
                    'mem-used-max': 1200000,
                }],
            }),
        }
        result = self.collect(
            files={
                '/proc/sys/vm/page-cluster': '0\n',
                '/etc/systemd/zram-generator.conf': '[zram0]\n',
            },
            dirs={},
            replies=replies,
        )
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['swaps'][0]['sizeBytes'], 4294967296)
        self.assertEqual(result['zramDevices'][0]['algorithm'], 'lzo-rle')
        self.assertEqual(result['zramDevices'][0]['compressionRatio'], 2.0)

    def test_zramctl_table_fallback_when_json_flag_unsupported(self):
        replies = {
            ('zramctl', '--output-all', '--bytes', '--json'): {
                'status': 'command-failed',
                'output': '',
            },
            (
                'zramctl',
                '--bytes',
                '--noheadings',
                '--output',
                'NAME,DISKSIZE,DATA,COMPR,ALGORITHM,TOTAL,MEM-LIMIT,MEM-USED',
            ): '/dev/zram0 8589934592 2097152 1048576 lzo-rle 1100000 0 1200000\n',
        }
        result = self.collect(
            files={
                '/proc/swaps': (
                    'Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n'
                    '/dev/zram0                              partition\t8388608\t\t1024\t\t100\n'
                ),
                '/proc/sys/vm/page-cluster': '0\n',
                '/etc/systemd/zram-generator.conf': '[zram0]\n',
            },
            dirs={},
            replies=replies,
        )
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['zramDevices'][0]['diskSizeBytes'], 8589934592)
        self.assertEqual(result['zramDevices'][0]['algorithm'], 'lzo-rle')
        self.assertEqual(result['zramDevices'][0]['memUsedMaxBytes'], 1200000)
        self.assertEqual(result['zramDevices'][0]['compressionRatio'], 2.0)

    def test_masked_zram_generator_with_full_disk_swap_is_ok(self):
        files = {
            '/proc/meminfo': 'MemTotal:       16777216 kB\n',
            '/proc/swaps': (
                'Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n'
                '/swapfile                               file\t\t16777216\t0\t\t-2\n'
            ),
            '/sys/module/zswap/parameters/enabled': 'N\n',
            '/proc/sys/vm/page-cluster': '3\n',
            '/usr/lib/systemd/zram-generator.conf': '[zram0]\nzram-size = ram / 2\n',
        }
        result = self.collect(
            files=files,
            dirs={'/sys/block': ['nvme0n1']},
            links={'/etc/systemd/zram-generator.conf': '/dev/null'},
        )
        self.assertEqual(result['status'], 'ok')
        self.assertTrue(result['config']['zramGeneratorMasked'])
        self.assertTrue(result['config']['vendorZramGeneratorPresent'])
        self.assertEqual(result['config']['zramGeneratorFiles'], [])
        self.assertEqual(result['config']['zramGeneratorDevices'], [])
        codes = self.finding_codes(result)
        self.assertIn('zram_intentionally_masked', codes)
        self.assertNotIn('no_zram_configured', codes)
        self.assertNotIn('zram_configured_but_inactive', codes)
        self.assertNotIn('disk_swap_below_ram', codes)

    def test_masked_zram_generator_with_disk_swap_below_ram_warns(self):
        files = {
            '/proc/meminfo': 'MemTotal:       16777216 kB\n',
            '/proc/swaps': (
                'Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n'
                '/swapfile                               file\t\t8388608\t\t0\t\t-2\n'
            ),
            '/usr/lib/systemd/zram-generator.conf': '[zram0]\nzram-size = ram / 2\n',
        }
        result = self.collect(
            files=files,
            dirs={'/sys/block': ['nvme0n1']},
            links={'/etc/systemd/zram-generator.conf': '/dev/null'},
        )
        self.assertEqual(result['status'], 'warning')
        codes = self.finding_codes(result)
        self.assertIn('disk_swap_below_ram', codes)
        self.assertIn('zram_intentionally_masked', codes)

    def test_masked_zram_generator_with_zero_swap_warns_no_swap(self):
        files = {
            '/proc/meminfo': 'MemTotal:       16777216 kB\n',
            '/proc/swaps': 'Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n',
            '/usr/lib/systemd/zram-generator.conf': '[zram0]\nzram-size = ram / 2\n',
        }
        result = self.collect(
            files=files,
            dirs={'/sys/block': ['nvme0n1']},
            links={'/etc/systemd/zram-generator.conf': '/dev/null'},
        )
        self.assertEqual(result['status'], 'warning')
        codes = self.finding_codes(result)
        self.assertIn('no_swap', codes)
        self.assertNotIn('no_zram_configured', codes)
        self.assertNotIn('zram_configured_but_inactive', codes)

    def test_unmasked_vendor_zram_generator_active_and_inactive(self):
        active_files = healthy_files()
        active_files.pop('/etc/systemd/zram-generator.conf')
        active_files['/usr/lib/systemd/zram-generator.conf'] = '[zram0]\nzram-size = ram / 2\n'
        active = self.collect(active_files, healthy_dirs())
        self.assertEqual(active['status'], 'ok')
        self.assertEqual(self.finding_codes(active), ['ok'])
        self.assertTrue(active['config']['vendorZramGeneratorPresent'])
        self.assertFalse(active['config']['zramGeneratorMasked'])
        self.assertEqual(
            active['config']['zramGeneratorFiles'],
            ['/usr/lib/systemd/zram-generator.conf'],
        )
        self.assertEqual(active['config']['zramGeneratorDevices'], ['zram0'])

        inactive_files = {
            '/proc/swaps': 'Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n',
            '/usr/lib/systemd/zram-generator.conf': '[zram0]\nzram-size = ram / 2\n',
        }
        inactive = self.collect(inactive_files, {'/sys/block': []})
        self.assertEqual(inactive['status'], 'warning')
        self.assertTrue(inactive['config']['vendorZramGeneratorPresent'])
        self.assertFalse(inactive['config']['zramGeneratorMasked'])
        self.assertIn('zram_configured_but_inactive', self.finding_codes(inactive))

    def test_ttm_absent_leaves_fields_null_without_finding(self):
        result = self.collect(healthy_files(), healthy_dirs())
        self.assertEqual(result['ttm'], {
            'present': False,
            'pagesLimit': None,
            'pagesLimitBytes': None,
            'pagePoolSize': None,
            'pagePoolSizeBytes': None,
            'pagesLimitPctOfMemTotal': None,
        })
        self.assertNotIn('ttm_pages_limit_default', self.finding_codes(result))
        check_statuses = {item['check']: item['status'] for item in result['checks']}
        self.assertEqual(check_statuses['ttm-parameters'], 'unavailable')

    def test_ttm_default_zero_pages_limit_emits_info_without_warning(self):
        files = healthy_files()
        files['/sys/module/ttm/parameters/pages_limit'] = '0\n'
        files['/sys/module/ttm/parameters/page_pool_size'] = '0\n'
        result = self.collect(files, healthy_dirs())
        self.assertEqual(result['status'], 'ok')
        self.assertTrue(result['ttm']['present'])
        self.assertEqual(result['ttm']['pagesLimit'], 0)
        self.assertIsNone(result['ttm']['pagesLimitBytes'])
        self.assertEqual(result['ttm']['pagePoolSize'], 0)
        self.assertIsNone(result['ttm']['pagePoolSizeBytes'])
        self.assertIsNone(result['ttm']['pagesLimitPctOfMemTotal'])
        codes = self.finding_codes(result)
        self.assertIn('ttm_pages_limit_default', codes)
        self.assertIn('ok', codes)
        ttm_finding = next(f for f in result['findings'] if f['code'] == 'ttm_pages_limit_default')
        self.assertEqual(ttm_finding['severity'], 'info')

    def test_ttm_raised_pages_limit_and_pool_size_clean(self):
        files = healthy_files()
        files['/proc/meminfo'] = (
            'MemTotal:       16032768 kB\n'
            'MemAvailable:   10485760 kB\n'
            'SwapTotal:      25165824 kB\n'
            'SwapFree:       24117248 kB\n'
        )
        files['/sys/module/ttm/parameters/pages_limit'] = '3145728\n'
        files['/sys/module/ttm/parameters/page_pool_size'] = '2097152\n'
        result = self.collect(files, healthy_dirs())
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['ttm'], {
            'present': True,
            'pagesLimit': 3145728,
            'pagesLimitBytes': 3145728 * 4096,
            'pagePoolSize': 2097152,
            'pagePoolSizeBytes': 2097152 * 4096,
            'pagesLimitPctOfMemTotal': 78.5,
        })
        self.assertNotIn('ttm_pages_limit_default', self.finding_codes(result))
        self.assertEqual(self.finding_codes(result), ['ok'])

    def test_ip_nonlocal_bind_values_are_informational_only(self):
        cases = [
            ('both_enabled', {'/proc/sys/net/ipv4/ip_nonlocal_bind': '1\n', '/proc/sys/net/ipv6/ip_nonlocal_bind': '1\n'}, {'ipv4': True, 'ipv6': True}, 'ok'),
            ('both_disabled', {'/proc/sys/net/ipv4/ip_nonlocal_bind': '0\n', '/proc/sys/net/ipv6/ip_nonlocal_bind': '0\n'}, {'ipv4': False, 'ipv6': False}, 'ok'),
            ('ipv4_only', {'/proc/sys/net/ipv4/ip_nonlocal_bind': '1\n'}, {'ipv4': True, 'ipv6': None}, 'partial'),
            ('absent', {}, {'ipv4': None, 'ipv6': None}, 'unavailable'),
        ]
        for label, extra, expected, expected_check in cases:
            with self.subTest(case=label):
                files = healthy_files()
                files.update(extra)
                result = self.collect(files, healthy_dirs())
                self.assertEqual(result['ipNonlocalBind'], expected)
                self.assertEqual(result['status'], 'ok')
                self.assertEqual(self.finding_codes(result), ['ok'])
                check_statuses = {item['check']: item['status'] for item in result['checks']}
                self.assertEqual(check_statuses['ip-nonlocal-bind'], expected_check)

    def test_cli_default_and_json_flag_print_valid_json(self):
        fake_payload = {'readOnly': True, 'status': 'ok', 'findings': []}
        for argv in ([], ['--json']):
            with self.subTest(argv=argv):
                stdout = io.StringIO()
                with mock.patch.object(zram, 'collect', return_value=fake_payload):
                    with contextlib.redirect_stdout(stdout):
                        exit_code = zram.main(argv)
                self.assertEqual(exit_code, 0)
                self.assertEqual(json.loads(stdout.getvalue()), fake_payload)


if __name__ == '__main__':
    unittest.main()
