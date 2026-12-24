import contextlib
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location(
    'nvme_health',
    Path(__file__).resolve().parents[1] / 'scripts/check_nvme_health.py',
)
nvme_health = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(nvme_health)

ALLOWED_JOURNALCTL_COMMANDS = {
    ('journalctl', '-k', '-b', '0', '--no-pager'),
    ('journalctl', '-k', '-b', '-1', '--no-pager'),
}


def healthy_files():
    return {
        '/sys/class/nvme/nvme0/address': '0000:81:00.0\n',
        '/sys/class/nvme/nvme0/model': 'PCIe SSD\n',
        '/sys/class/nvme/nvme0/firmware_rev': '1.0.0\n',
        '/sys/class/nvme/nvme0/quirks': '0x0\n',
        '/sys/class/nvme/nvme0/state': 'live\n',
        '/sys/class/nvme/nvme0/transport': 'pcie\n',
        '/sys/class/nvme/nvme0/hmb': '0\n',
        '/sys/bus/pci/devices/0000:81:00.0/vendor': '0x144d\n',
        '/sys/bus/pci/devices/0000:81:00.0/device': '0xa80a\n',
        '/sys/bus/pci/devices/0000:81:00.0/link/l0s_aspm': '0\n',
        '/sys/bus/pci/devices/0000:81:00.0/link/l1_aspm': '0\n',
        '/sys/bus/pci/devices/0000:81:00.0/link/l1_1_aspm': '0\n',
        '/sys/bus/pci/devices/0000:81:00.0/link/l1_2_aspm': '0\n',
        '/sys/bus/pci/devices/0000:81:00.0/link/l1_1_pcipm': '0\n',
        '/sys/bus/pci/devices/0000:81:00.0/link/l1_2_pcipm': '0\n',
        '/sys/module/nvme_core/parameters/default_ps_max_latency_us': '0\n',
        '/sys/module/nvme/parameters/max_host_mem_size_mb': '0\n',
        '/proc/cmdline': (
            'BOOT_IMAGE=/vmlinuz root=UUID=11111111-2222-3333-4444-555555555555 ro '
            'nvme_core.default_ps_max_latency_us=0 '
            'nvme.max_host_mem_size_mb=0 '
            'pcie_aspm=off '
            'pcie_port_pm=off\n'
        ),
        '/proc/sys/kernel/panic': '10\n',
        '/proc/sys/kernel/panic_on_oops': '1\n',
        '/etc/default/grub': (
            'GRUB_DEFAULT=0\n'
            'GRUB_TIMEOUT=5\n'
            'GRUB_CMDLINE_LINUX_DEFAULT="quiet"\n'
        ),
        '/etc/default/grub.d/60-nvme-stability.cfg': (
            'GRUB_CMDLINE_LINUX_DEFAULT="${GRUB_CMDLINE_LINUX_DEFAULT} '
            'nvme_core.default_ps_max_latency_us=0 nvme.max_host_mem_size_mb=0 '
            'pcie_aspm=off pcie_port_pm=off"\n'
        ),
        '/etc/default/grub.d/61-unattended-recordfail.cfg': 'GRUB_RECORDFAIL_TIMEOUT=5\n',
    }


def healthy_dirs():
    return {
        '/sys/class/nvme': {'status': 'ok', 'entries': ['nvme0']},
        '/etc/default/grub.d': {
            'status': 'ok',
            'entries': ['60-nvme-stability.cfg', '61-unattended-recordfail.cfg'],
        },
        '/var/lib/systemd/pstore': {'status': 'ok', 'entries': []},
        '/sys/fs/pstore': {'status': 'ok', 'entries': []},
    }


def healthy_replies():
    return {
        ('journalctl', '-k', '-b', '0', '--no-pager'): (
            'Dec 24 00:00:01 example-host kernel: nvme nvme0: pci function 0000:81:00.0\n'
            'Dec 24 00:00:01 example-host kernel: nvme0: min host memory (64 MiB) above limit (0 MiB).\n'
            'Dec 24 00:00:01 example-host kernel: pcieport 0000:00:01.1: AER: enabled with IRQ 31\n'
            'Dec 24 00:00:01 example-host kernel: DMAR: Host address width 48\n'
        ),
        ('journalctl', '-k', '-b', '-1', '--no-pager'): (
            'Dec 23 00:00:01 example-host kernel: nvme nvme0: pci function 0000:81:00.0\n'
        ),
    }


class NvmeHealthCheckTests(unittest.TestCase):
    def collect(self, files, dirs=None, replies=None):
        dirs = {} if dirs is None else dirs
        replies = {} if replies is None else replies
        self.commands = []

        def read_text(path):
            return files.get(path)

        def list_dir(path):
            value = dirs.get(path)
            if value is None:
                return {'status': 'unavailable', 'entries': []}
            if isinstance(value, dict):
                return value
            return {'status': 'ok', 'entries': list(value)}

        def run(args):
            cmd = tuple(args)
            self.commands.append(cmd)
            value = replies.get(cmd)
            if isinstance(value, dict):
                return value
            return {
                'status': 'tool-unavailable' if value is None else 'ok',
                'output': value or '',
            }

        result = nvme_health.collect(read_text=read_text, list_dir=list_dir, run=run)
        for cmd in self.commands:
            self.assertIn(cmd, ALLOWED_JOURNALCTL_COMMANDS, f'unexpected command: {cmd}')
        return result

    def finding_codes(self, result):
        return [item['code'] for item in result['findings']]

    def finding_by_code(self, result, code):
        return next(item for item in result['findings'] if item['code'] == code)

    def test_healthy_fully_hardened_baseline_passes(self):
        result = self.collect(healthy_files(), healthy_dirs(), healthy_replies())
        self.assertTrue(result['readOnly'])
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['failCount'], 0)
        self.assertEqual(result['warningCount'], 0)
        self.assertEqual(self.finding_codes(result), ['ok'])
        self.assertEqual(len(result['controllers']), 1)
        ctrl = result['controllers'][0]
        self.assertEqual(ctrl['name'], 'nvme0')
        self.assertEqual(ctrl['address'], '0000:81:00.0')
        self.assertEqual(ctrl['pciVendor'], '144d')
        self.assertEqual(ctrl['pciDevice'], 'a80a')
        self.assertEqual(ctrl['pciId'], '144d:a80a')
        self.assertFalse(ctrl['knownDramLess'])
        self.assertEqual(ctrl['activeLinkAspmStates'], [])
        self.assertEqual(result['journal']['currentBoot']['hmbAboveLimitCount'], 1)
        self.assertIsNone(result['journal']['currentBoot']['hmbAllocatedMiB'])
        self.assertEqual(result['journal']['currentBoot']['aerCorrectableRxErrCount'], 0)
        self.assertEqual(result['journal']['currentBoot']['dmarFaultCount'], 0)
        self.assertIn('grubNvmeStabilityDropin', result['remediation'])
        self.assertIn('${GRUB_CMDLINE_LINUX_DEFAULT}', result['remediation']['grubNvmeStabilityDropin'])
        self.assertIn('GRUB_RECORDFAIL_TIMEOUT=5', result['remediation']['grubUnattendedDropin'])
        self.assertIn('kernel.panic = 10', result['remediation']['sysctlRecoveryDropin'])
        self.assertIn('kernel.panic_on_oops = 1', result['remediation']['sysctlRecoveryDropin'])

    def test_missing_each_mandatory_nvme_param_and_active_link_aspm_fail(self):
        cases = [
            (
                'missing_apst',
                {
                    '/sys/module/nvme_core/parameters/default_ps_max_latency_us': '100000\n',
                    '/proc/cmdline': 'nvme.max_host_mem_size_mb=0 pcie_aspm=off pcie_port_pm=off\n',
                },
                'nvme_apst_not_disabled',
            ),
            (
                'missing_hmb',
                {
                    '/sys/module/nvme/parameters/max_host_mem_size_mb': '128\n',
                    '/proc/cmdline': 'nvme_core.default_ps_max_latency_us=0 pcie_aspm=off pcie_port_pm=off\n',
                },
                'nvme_hmb_not_disabled',
            ),
            (
                'missing_pcie_aspm',
                {
                    '/proc/cmdline': (
                        'nvme_core.default_ps_max_latency_us=0 '
                        'nvme.max_host_mem_size_mb=0 pcie_port_pm=off\n'
                    ),
                },
                'pcie_aspm_not_disabled',
            ),
            (
                'active_link_l1_aspm_even_with_cmdline',
                {
                    '/sys/bus/pci/devices/0000:81:00.0/link/l1_aspm': '1\n',
                },
                'pcie_aspm_not_disabled',
            ),
            (
                'missing_pcie_port_pm',
                {
                    '/proc/cmdline': (
                        'nvme_core.default_ps_max_latency_us=0 '
                        'nvme.max_host_mem_size_mb=0 pcie_aspm=off\n'
                    ),
                },
                'pcie_port_pm_not_disabled',
            ),
        ]
        for label, overrides, expected_code in cases:
            with self.subTest(case=label):
                files = healthy_files()
                files.update(overrides)
                result = self.collect(files, healthy_dirs(), healthy_replies())
                self.assertEqual(result['status'], 'fail')
                self.assertIn(expected_code, self.finding_codes(result))
                self.assertEqual(self.finding_by_code(result, expected_code)['severity'], 'fail')

    def test_nvme_core_hmb_typo_in_cmdline_and_grub_fails(self):
        cmdline_files = healthy_files()
        cmdline_files['/sys/module/nvme/parameters/max_host_mem_size_mb'] = '128\n'
        cmdline_files['/proc/cmdline'] = (
            'nvme_core.default_ps_max_latency_us=0 '
            'nvme_core.max_host_mem_size_mb=0 '
            'pcie_aspm=off pcie_port_pm=off\n'
        )
        res_cmdline = self.collect(cmdline_files, healthy_dirs(), healthy_replies())
        self.assertEqual(res_cmdline['status'], 'fail')
        self.assertTrue(res_cmdline['kernelParams']['cmdline']['nvmeCoreMaxHostMemSizeMbTypo'])
        self.assertEqual(res_cmdline['kernelParams']['cmdline']['nvmeCoreMaxHostMemSizeMbTypoValue'], '0')
        self.assertIn('nvme_core_hmb_typo', self.finding_codes(res_cmdline))
        self.assertEqual(self.finding_by_code(res_cmdline, 'nvme_core_hmb_typo')['severity'], 'fail')
        self.assertIn('nvme_hmb_not_disabled', self.finding_codes(res_cmdline))

        grub_files = healthy_files()
        grub_files['/etc/default/grub.d/60-nvme-stability.cfg'] = (
            'GRUB_CMDLINE_LINUX_DEFAULT="${GRUB_CMDLINE_LINUX_DEFAULT} '
            'nvme_core.max_host_mem_size_mb=0"\n'
        )
        res_grub = self.collect(grub_files, healthy_dirs(), healthy_replies())
        self.assertEqual(res_grub['status'], 'fail')
        self.assertTrue(res_grub['recovery']['grub']['grubHasHmbTypo'])
        self.assertIn('nvme_core_hmb_typo', self.finding_codes(res_grub))

    def test_known_dramless_controllers_info_when_hardened_and_warning_when_unhardened(self):
        controllers = [
            ('tenafe', '0xfe19\n', '0x0001\n', 'GMK 512GB\n', 'TenaFe TC2200/TC2201', 'high'),
            ('phison', '0x1987\n', '0x5027\n', 'PCIe SSD\n', 'Phison PS5027-E27T', 'elevated'),
        ]
        for label, vendor, device, model, family, risk in controllers:
            with self.subTest(controller=label, state='hardened'):
                files = healthy_files()
                files['/sys/bus/pci/devices/0000:81:00.0/vendor'] = vendor
                files['/sys/bus/pci/devices/0000:81:00.0/device'] = device
                files['/sys/class/nvme/nvme0/model'] = model
                result = self.collect(files, healthy_dirs(), healthy_replies())
                self.assertEqual(result['status'], 'ok')
                ctrl = result['controllers'][0]
                self.assertTrue(ctrl['knownDramLess'])
                self.assertEqual(ctrl['controllerFamily'], family)
                self.assertEqual(ctrl['dramLessRisk'], risk)
                self.assertIn('known_dramless_nvme_controller', self.finding_codes(result))
                self.assertEqual(
                    self.finding_by_code(result, 'known_dramless_nvme_controller')['severity'],
                    'info',
                )
                self.assertIn('ok', self.finding_codes(result))

            with self.subTest(controller=label, state='unhardened'):
                files = healthy_files()
                files['/sys/bus/pci/devices/0000:81:00.0/vendor'] = vendor
                files['/sys/bus/pci/devices/0000:81:00.0/device'] = device
                files['/sys/class/nvme/nvme0/model'] = model
                files['/sys/module/nvme/parameters/max_host_mem_size_mb'] = '128\n'
                files['/proc/cmdline'] = (
                    'nvme_core.default_ps_max_latency_us=0 pcie_aspm=off pcie_port_pm=off\n'
                )
                result = self.collect(files, healthy_dirs(), healthy_replies())
                self.assertEqual(result['status'], 'fail')
                self.assertEqual(
                    self.finding_by_code(result, 'known_dramless_nvme_controller')['severity'],
                    'warning',
                )
                hmb_finding = self.finding_by_code(result, 'nvme_hmb_not_disabled')
                self.assertEqual(hmb_finding['severity'], 'fail')
                self.assertIn('DRAM-less', hmb_finding['message'])

    def test_benign_aer_and_dmar_lines_do_not_false_positive(self):
        replies = {
            ('journalctl', '-k', '-b', '0', '--no-pager'): (
                'Dec 24 00:00:01 example-host kernel: pcieport 0000:00:01.1: AER: enabled with IRQ 31\n'
                'Dec 24 00:00:01 example-host kernel: pcieport 0000:00:02.1: AER: enabled with IRQ 32\n'
                'Dec 24 00:00:01 example-host kernel: DMAR: Host address width 48\n'
                'Dec 24 00:00:01 example-host kernel: DMAR: DRHD base: 0x000000fed90000 flags: 0x0\n'
                'Dec 24 00:00:01 example-host kernel: DMAR: Intel(R) Virtualization Technology for Directed I/O\n'
            ),
            ('journalctl', '-k', '-b', '-1', '--no-pager'): (
                'Dec 23 00:00:01 example-host kernel: pcieport 0000:00:01.1: AER: enabled with IRQ 31\n'
                'Dec 23 00:00:01 example-host kernel: DMAR: Host address width 48\n'
            ),
        }
        result = self.collect(healthy_files(), healthy_dirs(), replies)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['failCount'], 0)
        self.assertEqual(result['warningCount'], 0)
        self.assertEqual(self.finding_codes(result), ['ok'])
        self.assertEqual(result['journal']['currentBoot']['aerCorrectableRxErrCount'], 0)
        self.assertEqual(result['journal']['currentBoot']['aerUncorrectableCount'], 0)
        self.assertEqual(result['journal']['currentBoot']['dmarFaultCount'], 0)

    def test_journal_errors_fail_in_current_boot_and_warn_in_previous_boot_only(self):
        journal_cases = [
            (
                'aer_rxerr_single_line',
                'Dec 24 01:00:00 example-host kernel: pcieport 0000:00:01.1: AER: Correctable error: RxErr\n',
                'pcie_aer_rxerr_detected',
                'aerCorrectableRxErrCount',
            ),
            (
                'aer_rxerr_multiline',
                (
                    'Dec 24 01:00:00 example-host kernel: pcieport 0000:00:01.1: AER: Corrected error message received from 0000:81:00.0\n'
                    'Dec 24 01:00:00 example-host kernel: nvme 0000:81:00.0:   [ 0] RxErr                  (First)\n'
                ),
                'pcie_aer_rxerr_detected',
                'aerCorrectableRxErrCount',
            ),
            (
                'aer_uncorrectable',
                'Dec 24 01:00:01 example-host kernel: pcieport 0000:00:01.1: AER: Uncorrectable (Non-Fatal) error message received from 0000:81:00.0\n',
                'pcie_aer_uncorrectable_detected',
                'aerUncorrectableCount',
            ),
            (
                'nvme_timeout',
                'Dec 24 01:00:02 example-host kernel: nvme nvme0: I/O tag 12 QID 3 timeout, aborting\n',
                'nvme_timeout_or_reset_detected',
                'nvmeTimeoutOrResetCount',
            ),
            (
                'nvme_aborting_reset',
                'Dec 24 01:00:03 example-host kernel: nvme nvme0: Device not ready; aborting reset, CSTS=0x1\n',
                'nvme_timeout_or_reset_detected',
                'nvmeTimeoutOrResetCount',
            ),
            (
                'nvme_disabling_device',
                'Dec 24 01:00:04 example-host kernel: nvme nvme0: Disabling device after reset failure: -19\n',
                'nvme_timeout_or_reset_detected',
                'nvmeTimeoutOrResetCount',
            ),
            (
                'nvme_genctr_mismatch',
                'Dec 24 01:00:05 example-host kernel: nvme nvme0: req 12 genctr mismatch (got 0x1 expected 0x2)\n',
                'nvme_genctr_mismatch_detected',
                'nvmeGenctrMismatchCount',
            ),
            (
                'dmar_fault',
                'Dec 24 01:00:06 example-host kernel: DMAR: [DMA Write] Request device [81:00.0] fault reason 0x71 [Present bit in context entry is clear]\n',
                'dmar_fault_detected',
                'dmarFaultCount',
            ),
        ]
        for label, log_line, code, count_field in journal_cases:
            with self.subTest(case=label, boot='current'):
                replies = healthy_replies()
                replies[('journalctl', '-k', '-b', '0', '--no-pager')] = log_line
                result = self.collect(healthy_files(), healthy_dirs(), replies)
                self.assertEqual(result['status'], 'fail')
                self.assertEqual(result['journal']['currentBoot'][count_field], 1)
                self.assertEqual(self.finding_by_code(result, code)['severity'], 'fail')

            with self.subTest(case=label, boot='previous_only'):
                replies = healthy_replies()
                replies[('journalctl', '-k', '-b', '-1', '--no-pager')] = log_line
                result = self.collect(healthy_files(), healthy_dirs(), replies)
                self.assertEqual(result['status'], 'warning')
                self.assertEqual(result['journal']['previousBoot'][count_field], 1)
                self.assertEqual(self.finding_by_code(result, code)['severity'], 'warning')

    def test_hmb_allocation_vs_above_limit_in_journal_and_sysfs(self):
        replies = healthy_replies()
        replies[('journalctl', '-k', '-b', '0', '--no-pager')] = (
            'Dec 24 00:00:02 example-host kernel: nvme0: allocated 64 MiB host memory buffer.\n'
        )
        res_alloc = self.collect(healthy_files(), healthy_dirs(), replies)
        self.assertEqual(res_alloc['status'], 'fail')
        self.assertEqual(res_alloc['journal']['currentBoot']['hmbAllocatedMiB'], 64)
        self.assertIn('nvme_hmb_not_disabled', self.finding_codes(res_alloc))

        files_sysfs_hmb = healthy_files()
        files_sysfs_hmb['/sys/class/nvme/nvme0/hmb'] = '65536\n'
        res_sysfs = self.collect(files_sysfs_hmb, healthy_dirs(), healthy_replies())
        self.assertEqual(res_sysfs['status'], 'fail')
        self.assertEqual(res_sysfs['controllers'][0]['hmbSysfs'], 65536)
        self.assertIn('nvme_hmb_not_disabled', self.finding_codes(res_sysfs))

    def test_unattended_recovery_checks_and_grub_dropins(self):
        with self.subTest(case='kernel_panic_zero_and_oops_zero'):
            files = healthy_files()
            files['/proc/sys/kernel/panic'] = '0\n'
            files['/proc/sys/kernel/panic_on_oops'] = '0\n'
            result = self.collect(files, healthy_dirs(), healthy_replies())
            self.assertEqual(result['status'], 'fail')
            self.assertEqual(self.finding_by_code(result, 'kernel_panic_not_configured')['severity'], 'fail')
            self.assertEqual(self.finding_by_code(result, 'kernel_panic_on_oops_disabled')['severity'], 'fail')

        with self.subTest(case='kernel_panic_sysctls_unavailable_warn_not_fail'):
            files = healthy_files()
            files.pop('/proc/sys/kernel/panic')
            files.pop('/proc/sys/kernel/panic_on_oops')
            result = self.collect(files, healthy_dirs(), healthy_replies())
            self.assertEqual(result['status'], 'warning')
            self.assertEqual(self.finding_by_code(result, 'kernel_panic_not_configured')['severity'], 'warning')
            self.assertEqual(self.finding_by_code(result, 'kernel_panic_on_oops_disabled')['severity'], 'warning')

        with self.subTest(case='missing_recordfail_timeout'):
            files = healthy_files()
            files.pop('/etc/default/grub.d/61-unattended-recordfail.cfg')
            dirs = healthy_dirs()
            dirs['/etc/default/grub.d'] = {'status': 'ok', 'entries': ['60-nvme-stability.cfg']}
            result = self.collect(files, dirs, healthy_replies())
            self.assertEqual(result['status'], 'fail')
            self.assertIsNone(result['recovery']['grub']['recordfailTimeout'])
            self.assertEqual(
                self.finding_by_code(result, 'grub_recordfail_timeout_missing')['severity'],
                'fail',
            )

        with self.subTest(case='negative_recordfail_timeout_fails'):
            files = healthy_files()
            files['/etc/default/grub.d/61-unattended-recordfail.cfg'] = 'GRUB_RECORDFAIL_TIMEOUT=-1\n'
            result = self.collect(files, healthy_dirs(), healthy_replies())
            self.assertEqual(result['status'], 'fail')
            self.assertEqual(result['recovery']['grub']['recordfailTimeout'], -1)
            self.assertEqual(
                self.finding_by_code(result, 'grub_recordfail_timeout_missing')['severity'],
                'fail',
            )

        with self.subTest(case='grub_dropin_overwrites_cmdline_without_reference'):
            files = healthy_files()
            files['/etc/default/grub.d/90-overwrite.cfg'] = 'GRUB_CMDLINE_LINUX_DEFAULT="quiet splash"\n'
            dirs = healthy_dirs()
            dirs['/etc/default/grub.d'] = {
                'status': 'ok',
                'entries': [
                    '60-nvme-stability.cfg',
                    '61-unattended-recordfail.cfg',
                    '90-overwrite.cfg',
                ],
            }
            result = self.collect(files, dirs, healthy_replies())
            self.assertEqual(result['status'], 'fail')
            self.assertEqual(
                result['recovery']['grub']['cmdlineOverwriteDropins'],
                ['90-overwrite.cfg'],
            )
            self.assertEqual(
                self.finding_by_code(result, 'grub_cmdline_dropin_overwrite')['severity'],
                'fail',
            )

        with self.subTest(case='grub_dropin_with_unbraced_var_reference_and_comments_is_valid'):
            files = healthy_files()
            files['/etc/default/grub.d/60-nvme-stability.cfg'] = (
                '# GRUB_CMDLINE_LINUX_DEFAULT="commented-out"\n'
                'GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT pcie_aspm=off" # keep base\n'
            )
            result = self.collect(files, healthy_dirs(), healthy_replies())
            self.assertEqual(result['status'], 'ok')
            self.assertEqual(result['recovery']['grub']['cmdlineOverwriteDropins'], [])

    def test_pstore_counts_and_permission_denied_handling(self):
        with self.subTest(case='systemd_pstore_artifacts_warn'):
            dirs = healthy_dirs()
            dirs['/var/lib/systemd/pstore'] = {
                'status': 'ok',
                'entries': ['.keep', 'dmesg-efi-1700000001'],
            }
            dirs['/sys/fs/pstore'] = {'status': 'permission-denied', 'entries': []}
            result = self.collect(healthy_files(), dirs, healthy_replies())
            self.assertEqual(result['status'], 'warning')
            self.assertEqual(result['recovery']['pstore']['systemd']['artifactCount'], 1)
            self.assertEqual(result['recovery']['pstore']['sysfs']['status'], 'permission-denied')
            self.assertIsNone(result['recovery']['pstore']['sysfs']['artifactCount'])
            self.assertEqual(
                self.finding_by_code(result, 'pstore_crash_artifacts_present')['severity'],
                'warning',
            )

        with self.subTest(case='sysfs_pstore_permission_denied_clean_host_is_ok'):
            dirs = healthy_dirs()
            dirs['/sys/fs/pstore'] = {'status': 'permission-denied', 'entries': []}
            result = self.collect(healthy_files(), dirs, healthy_replies())
            self.assertEqual(result['status'], 'ok')
            self.assertEqual(self.finding_codes(result), ['ok'])
            check_map = {c['check']: c['status'] for c in result['checks']}
            self.assertEqual(check_map['pstore-sysfs'], 'permission-denied')

        with self.subTest(case='sysfs_pstore_artifacts_fail'):
            dirs = healthy_dirs()
            dirs['/sys/fs/pstore'] = {
                'status': 'ok',
                'entries': ['dmesg-efi-1700000002'],
            }
            result = self.collect(healthy_files(), dirs, healthy_replies())
            self.assertEqual(result['status'], 'fail')
            self.assertEqual(result['recovery']['pstore']['sysfs']['artifactCount'], 1)
            self.assertEqual(
                self.finding_by_code(result, 'pstore_crash_artifacts_present')['severity'],
                'fail',
            )

    def test_non_nvme_host_skips_nvme_params_but_enforces_recovery(self):
        files = {
            '/proc/cmdline': 'BOOT_IMAGE=/vmlinuz root=UUID=11111111-2222-3333-4444-555555555555 ro\n',
            '/proc/sys/kernel/panic': '10\n',
            '/proc/sys/kernel/panic_on_oops': '1\n',
            '/etc/default/grub': 'GRUB_RECORDFAIL_TIMEOUT=5\n',
        }
        dirs = {
            '/sys/class/nvme': {'status': 'ok', 'entries': []},
            '/etc/default/grub.d': {'status': 'ok', 'entries': []},
            '/var/lib/systemd/pstore': {'status': 'ok', 'entries': []},
            '/sys/fs/pstore': {'status': 'ok', 'entries': []},
        }
        res_ok = self.collect(files, dirs, healthy_replies())
        self.assertEqual(res_ok['status'], 'ok')
        self.assertEqual(self.finding_codes(res_ok), ['ok'])

        files['/proc/sys/kernel/panic'] = '0\n'
        res_fail = self.collect(files, dirs, healthy_replies())
        self.assertEqual(res_fail['status'], 'fail')
        self.assertIn('kernel_panic_not_configured', self.finding_codes(res_fail))
        self.assertNotIn('nvme_apst_not_disabled', self.finding_codes(res_fail))
        self.assertNotIn('nvme_hmb_not_disabled', self.finding_codes(res_fail))
        self.assertNotIn('pcie_aspm_not_disabled', self.finding_codes(res_fail))
        self.assertNotIn('pcie_port_pm_not_disabled', self.finding_codes(res_fail))

    def test_cmdline_last_token_wins_and_pci_id_normalization(self):
        parsed = nvme_health.parse_cmdline(
            'nvme_core.default_ps_max_latency_us=100000 '
            'nvme_core.default_ps_max_latency_us=0 '
            'nvme.max_host_mem_size_mb=64 nvme.max_host_mem_size_mb=0 '
            'pcie_aspm=force pcie_aspm=off '
            'pcie_port_pm=force pcie_port_pm=off '
            'nvme.quirks=0x1987:0x5027:0x40 '
            'iommu=pt'
        )
        self.assertEqual(parsed['nvmeCoreDefaultPsMaxLatencyUs'], 0)
        self.assertEqual(parsed['nvmeMaxHostMemSizeMb'], 0)
        self.assertEqual(parsed['pcieAspm'], 'off')
        self.assertEqual(parsed['pciePortPm'], 'off')
        self.assertEqual(parsed['nvmeQuirks'], '0x1987:0x5027:0x40')
        self.assertEqual(parsed['iommu'], 'pt')
        self.assertFalse(parsed['nvmeCoreMaxHostMemSizeMbTypo'])

        self.assertEqual(nvme_health.parse_pci_id('0xFE19\n'), 'fe19')
        self.assertEqual(nvme_health.parse_pci_id('0x1\n'), '0001')
        self.assertIsNone(nvme_health.parse_pci_id('not-hex'))
        self.assertIsNone(nvme_health.parse_pci_id(None))

    def test_privacy_never_emits_serial_subsysnqn_root_uuid_hostname_or_raw_journal(self):
        files = healthy_files()
        files['/sys/class/nvme/nvme0/serial'] = 'SECRET-DRIVE-SERIAL-9999\n'
        files['/sys/class/nvme/nvme0/subsysnqn'] = 'nqn.2026-01.org.example:secret-subsys-8888\n'
        files['/proc/cmdline'] = (
            'BOOT_IMAGE=/vmlinuz root=UUID=deadbeef-1111-2222-3333-444455556666 ro '
            'nvme_core.default_ps_max_latency_us=0 nvme.max_host_mem_size_mb=0 '
            'pcie_aspm=off pcie_port_pm=off\n'
        )
        replies = {
            ('journalctl', '-k', '-b', '0', '--no-pager'): (
                'Dec 24 01:02:03 private-hostname-token kernel: nvme nvme0: I/O timeout RAW-JOURNAL-LINE-TOKEN\n'
            ),
            ('journalctl', '-k', '-b', '-1', '--no-pager'): (
                'Dec 23 01:02:03 private-hostname-token kernel: DMAR: fault reason 0x71 PREV-BOOT-SECRET-LINE\n'
            ),
        }
        result = self.collect(files, healthy_dirs(), replies)
        serialized = json.dumps(result)
        for forbidden in (
            'SECRET-DRIVE-SERIAL-9999',
            'secret-subsys-8888',
            'subsysnqn',
            'deadbeef-1111-2222-3333-444455556666',
            'root=UUID=',
            'private-hostname-token',
            'RAW-JOURNAL-LINE-TOKEN',
            'PREV-BOOT-SECRET-LINE',
        ):
            self.assertNotIn(forbidden, serialized)
        self.assertNotIn('serial', result['controllers'][0])
        self.assertNotIn('subsysnqn', result['controllers'][0])

    def test_cli_default_and_json_flag_print_valid_json(self):
        fake_payload = {'readOnly': True, 'status': 'ok', 'findings': []}
        for argv in ([], ['--json']):
            with self.subTest(argv=argv):
                stdout = io.StringIO()
                with mock.patch.object(nvme_health, 'collect', return_value=fake_payload):
                    with contextlib.redirect_stdout(stdout):
                        exit_code = nvme_health.main(argv)
                self.assertEqual(exit_code, 0)
                self.assertEqual(json.loads(stdout.getvalue()), fake_payload)


if __name__ == '__main__':
    unittest.main()
