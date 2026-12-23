import importlib.util
import json
from pathlib import Path
import unittest

SPEC = importlib.util.spec_from_file_location(
    'wifi', Path(__file__).resolve().parents[1] / 'scripts/check_wifi_environment.py')
wifi = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(wifi)

ACTIVE_CONNS_CMD = (
    'nmcli', '--terse', '--fields', 'TYPE,UUID', 'connection', 'show', '--active',
)
CACHED_FREQ_CMD = (
    'nmcli', '--terse', '--fields', 'IN-USE,FREQ,SIGNAL,SSID', 'device', 'wifi',
    'list', '--rescan', 'no',
)
JOURNAL_CMD = (
    'journalctl', '-u', 'wpa_supplicant', '--since', '-1 hour', '--no-pager', '-n', '200',
)


def policy_cmd(uuid):
    return (
        'nmcli', '--terse', '--fields',
        '802-11-wireless.band,802-11-wireless.bssid,802-11-wireless.powersave,'
        'connection.autoconnect,connection.autoconnect-retries',
        'connection', 'show', 'uuid', uuid,
    )


def finding_codes(result):
    return [item['code'] for item in result['findings']]


def finding_map(result):
    return {item['code']: item for item in result['findings']}


class WifiEvidenceTests(unittest.TestCase):
    def collect(self, replies):
        self.commands = []

        def run(args):
            self.commands.append(tuple(args))
            value = replies.get(tuple(args))
            return {'status': 'tool-unavailable' if value is None else 'ok',
                    'output': value or ''}

        result = wifi.collect(run)
        forbidden_tokens = {
            'modify', 'up', 'down', 'connect', 'rescan', 'add', 'delete', 'set',
        }
        for command in self.commands:
            self.assertTrue(forbidden_tokens.isdisjoint(command), f'Forbidden command: {command}')
            if 'scan' in command:
                self.assertEqual(command[-2:], ('scan', 'dump'))
            if 'power_save' in command:
                self.assertEqual(command[-2:], ('get', 'power_save'))
            if command[0] == 'nmcli':
                if 'device' in command and 'wifi' in command and 'list' in command:
                    self.assertEqual(command[-2:], ('--rescan', 'no'))
                else:
                    self.assertIn('connection', command)
                    self.assertIn('show', command)
            if command[0] == 'journalctl':
                self.assertIn('--no-pager', command)
        return result

    def test_current_six_ghz_recommends_trial_without_exposing_identity(self):
        result = self.collect({
            ('iw', 'dev'): 'phy#0\n Interface wlan0\n',
            ('iw', 'dev', 'wlan0', 'link'):
                'Connected to AA:BB:CC:DD:EE:01\n SSID: my-wifi\n freq: 5975\n',
        })
        self.assertTrue(result['currentConnection6GHz'])
        self.assertTrue(result['environment6GHzObserved'])
        self.assertIn('5 GHz', result['recommendation'])
        self.assertIn('6ghz_without_band_lock', finding_codes(result))
        self.assertNotIn('my-wifi', str(result))
        self.assertNotIn('AA:BB:CC', str(result))

    def test_wifi_six_on_five_ghz_is_not_a_six_ghz_environment(self):
        result = self.collect({
            ('iw', 'dev'): ' Interface wlan0\n',
            ('iw', 'dev', 'wlan0', 'link'): ' freq: 5180\n 802.11ax\n',
            ('iw', 'dev', 'wlan0', 'scan', 'dump'): ' freq: 5180\n',
        })
        self.assertFalse(result['currentConnection6GHz'])
        self.assertFalse(result['environment6GHzObserved'])

    def test_capability_alone_does_not_trigger_environment_advice(self):
        result = self.collect({('iw', 'phy'): ' * 5955.0 MHz [1] (disabled)\n'})
        self.assertTrue(result['adapter6GHzListed'])
        self.assertFalse(result['environment6GHzObserved'])
        self.assertIsNone(result['currentConnection6GHz'])

    def test_cached_nearby_six_ghz_is_distinct_from_current_five_ghz(self):
        result = self.collect({
            CACHED_FREQ_CMD: '*:5180 MHz\n:5975 MHz\n',
        })
        self.assertFalse(result['currentConnection6GHz'])
        self.assertTrue(result['cached6GHzObserved'])
        self.assertTrue(result['environment6GHzObserved'])
        self.assertIsNone(result['sameSsidSameBandApCount'])

    def test_missing_tools_are_unknown_not_a_clean_bill(self):
        result = self.collect({})
        self.assertIsNone(result['currentConnection6GHz'])
        self.assertIsNone(result['cached6GHzObserved'])
        self.assertIsNone(result['adapter6GHzListed'])
        self.assertFalse(result['environment6GHzObserved'])
        self.assertEqual(result['livePowerSave'], 'unknown')
        self.assertIsNone(result['activeWifiProfileBssidPinned'])
        self.assertEqual(result['activeWifiProfileAutoconnect'], 'unknown')
        self.assertIsNone(result['activeWifiProfileAutoconnectRetries'])
        self.assertIsNone(result['journalHealth'])

    def test_empty_cache_does_not_invent_a_current_connection(self):
        result = self.collect({
            CACHED_FREQ_CMD: '',
        })
        self.assertIsNone(result['currentConnection6GHz'])
        self.assertFalse(result['cached6GHzObserved'])

    def test_special_channel_and_band_boundaries(self):
        self.assertTrue(wifi.is_6ghz(5935))
        self.assertTrue(wifi.is_6ghz(7115))
        self.assertFalse(wifi.is_6ghz(5885))
        self.assertFalse(wifi.is_6ghz(2412))

        self.assertEqual(wifi.freq_band(2412), '2.4ghz')
        self.assertEqual(wifi.freq_band(2484), '2.4ghz')
        self.assertEqual(wifi.freq_band(5180), '5ghz')
        self.assertEqual(wifi.freq_band(5924), '5ghz')
        self.assertEqual(wifi.freq_band(5925), '6ghz')
        self.assertEqual(wifi.freq_band(7125), '6ghz')
        self.assertEqual(wifi.freq_band(900), 'unknown')

    def test_six_ghz_with_unset_band_recommends_confirmation(self):
        uuid = '11111111-2222-3333-4444-555555555555'
        result = self.collect({
            CACHED_FREQ_CMD: '*:5180 MHz:80:my-wifi\n:6295 MHz:75:my-wifi\n',
            ACTIVE_CONNS_CMD: f'802-3-ethernet:aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee\n802-11-wireless:{uuid}\n',
            policy_cmd(uuid): (
                '802-11-wireless.band:\n'
                '802-11-wireless.bssid:\n'
                '802-11-wireless.powersave:0 (default)\n'
                'connection.autoconnect:yes\n'
                'connection.autoconnect-retries:0\n'
            ),
        })
        self.assertTrue(result['environment6GHzObserved'])
        self.assertEqual(result['activeWifiProfileBandLock'], 'unset')
        self.assertEqual(result['activeWifiProfilePowersave'], 'default')
        self.assertTrue(result['confirmBandLockRecommended'])
        self.assertIn('确认是否执行 5 GHz band 绑定', result['recommendation'])
        self.assertIn('6ghz_without_band_lock', finding_codes(result))
        self.assertIn('powersave_not_disabled', finding_codes(result))

    def test_six_ghz_with_band_a_already_locked_does_not_reprompt(self):
        uuid = '22222222-3333-4444-5555-666666666666'
        result = self.collect({
            CACHED_FREQ_CMD: '*:5180 MHz:80:my-wifi\n:6295 MHz:75:my-wifi\n',
            ACTIVE_CONNS_CMD: f'wifi:{uuid}\n',
            policy_cmd(uuid): (
                '802-11-wireless.band:a\n'
                '802-11-wireless.bssid:\n'
                '802-11-wireless.powersave:2 (disable)\n'
                'connection.autoconnect:yes\n'
                'connection.autoconnect-retries:0\n'
            ),
        })
        self.assertTrue(result['environment6GHzObserved'])
        self.assertEqual(result['activeWifiProfileBandLock'], 'a')
        self.assertEqual(result['activeWifiProfilePowersave'], 'disable')
        self.assertFalse(result['confirmBandLockRecommended'])
        self.assertIn('已绑定 5 GHz', result['recommendation'])
        self.assertIn('无需重复绑定', result['recommendation'])
        self.assertEqual(result['warningCount'], 0)
        self.assertEqual(finding_codes(result), ['ok'])

    def test_current_six_ghz_with_band_a_also_does_not_reprompt(self):
        uuid = '33333333-4444-5555-6666-777777777777'
        result = self.collect({
            ('iw', 'dev'): ' Interface wlan0\n',
            ('iw', 'dev', 'wlan0', 'link'): ' freq: 6295\n',
            ('iw', 'dev', 'wlan0', 'get', 'power_save'): 'Power save: off\n',
            ACTIVE_CONNS_CMD: f'802-11-wireless:{uuid}\n',
            policy_cmd(uuid): (
                '802-11-wireless.band:a\n'
                '802-11-wireless.bssid:\n'
                '802-11-wireless.powersave:2\n'
                'connection.autoconnect:yes\n'
                'connection.autoconnect-retries:0\n'
            ),
        })
        self.assertTrue(result['currentConnection6GHz'])
        self.assertTrue(result['environment6GHzObserved'])
        self.assertEqual(result['activeWifiProfileBandLock'], 'a')
        self.assertFalse(result['confirmBandLockRecommended'])
        self.assertEqual(result['warningCount'], 0)

    def test_parse_helpers_variants(self):
        self.assertEqual(wifi.parse_band_lock('a'), 'a')
        self.assertEqual(wifi.parse_band_lock('A'), 'a')
        self.assertEqual(wifi.parse_band_lock('bg'), 'bg')
        self.assertEqual(wifi.parse_band_lock(''), 'unset')
        self.assertEqual(wifi.parse_band_lock('--'), 'unset')
        self.assertEqual(wifi.parse_band_lock('weird'), 'unknown')

        self.assertEqual(wifi.parse_powersave('0'), 'default')
        self.assertEqual(wifi.parse_powersave('default'), 'default')
        self.assertEqual(wifi.parse_powersave('0 (default)'), 'default')
        self.assertEqual(wifi.parse_powersave('1'), 'ignore')
        self.assertEqual(wifi.parse_powersave('ignore'), 'ignore')
        self.assertEqual(wifi.parse_powersave('1 (ignore)'), 'ignore')
        self.assertEqual(wifi.parse_powersave('2'), 'disable')
        self.assertEqual(wifi.parse_powersave('disable'), 'disable')
        self.assertEqual(wifi.parse_powersave('2 (disable)'), 'disable')
        self.assertEqual(wifi.parse_powersave('3'), 'enable')
        self.assertEqual(wifi.parse_powersave('enable'), 'enable')
        self.assertEqual(wifi.parse_powersave('3 (enable)'), 'enable')
        self.assertEqual(wifi.parse_powersave('99'), 'unknown')
        self.assertEqual(wifi.parse_powersave(''), 'unknown')

        self.assertFalse(wifi.parse_bssid_pinned(''))
        self.assertFalse(wifi.parse_bssid_pinned('--'))
        self.assertTrue(wifi.parse_bssid_pinned('AA:BB:CC:DD:EE:01'))
        self.assertTrue(wifi.parse_bssid_pinned(r'AA\:BB\:CC\:DD\:EE\:01'))

        self.assertEqual(wifi.parse_autoconnect('yes'), 'yes')
        self.assertEqual(wifi.parse_autoconnect('true'), 'yes')
        self.assertEqual(wifi.parse_autoconnect('1'), 'yes')
        self.assertEqual(wifi.parse_autoconnect('no'), 'no')
        self.assertEqual(wifi.parse_autoconnect('false'), 'no')
        self.assertEqual(wifi.parse_autoconnect('0'), 'no')
        self.assertEqual(wifi.parse_autoconnect(''), 'unknown')

        self.assertEqual(wifi.parse_autoconnect_retries('0'), 0)
        self.assertEqual(wifi.parse_autoconnect_retries('-1'), -1)
        self.assertEqual(wifi.parse_autoconnect_retries('-1 (default)'), -1)
        self.assertEqual(wifi.parse_autoconnect_retries('4'), 4)
        self.assertIsNone(wifi.parse_autoconnect_retries(''))
        self.assertIsNone(wifi.parse_autoconnect_retries('--'))

    def test_missing_nmcli_reports_unknown_profile_policy(self):
        result = self.collect({
            ('iw', 'dev'): ' Interface wlan0\n',
            ('iw', 'dev', 'wlan0', 'link'): ' freq: 6295\n',
        })
        self.assertEqual(result['activeWifiProfileBandLock'], 'unknown')
        self.assertEqual(result['activeWifiProfilePowersave'], 'unknown')
        self.assertTrue(result['confirmBandLockRecommended'])

    def test_multiple_active_wifi_profiles_aggregation(self):
        u1 = '10000000-0000-0000-0000-000000000001'
        u2 = '10000000-0000-0000-0000-000000000002'
        all_locked = self.collect({
            CACHED_FREQ_CMD: '*:5180 MHz:80:my-wifi\n:6295 MHz:70:my-wifi\n',
            ACTIVE_CONNS_CMD: f'802-11-wireless:{u1}\n802-11-wireless:{u2}\n',
            policy_cmd(u1): (
                '802-11-wireless.band:a\n'
                '802-11-wireless.bssid:\n'
                '802-11-wireless.powersave:2 (disable)\n'
                'connection.autoconnect:yes\n'
                'connection.autoconnect-retries:0\n'
            ),
            policy_cmd(u2): (
                '802-11-wireless.band:a\n'
                '802-11-wireless.bssid:--\n'
                '802-11-wireless.powersave:2 (disable)\n'
                'connection.autoconnect:yes\n'
                'connection.autoconnect-retries:0\n'
            ),
        })
        self.assertEqual(all_locked['activeWifiProfileBandLock'], 'a')
        self.assertEqual(all_locked['activeWifiProfilePowersave'], 'disable')
        self.assertFalse(all_locked['activeWifiProfileBssidPinned'])
        self.assertEqual(all_locked['activeWifiProfileAutoconnect'], 'yes')
        self.assertEqual(all_locked['activeWifiProfileAutoconnectRetries'], 0)
        self.assertFalse(all_locked['confirmBandLockRecommended'])

        mixed = self.collect({
            CACHED_FREQ_CMD: '*:5180 MHz:80:my-wifi\n:6295 MHz:70:my-wifi\n',
            ACTIVE_CONNS_CMD: f'802-11-wireless:{u1}\n802-11-wireless:{u2}\n',
            policy_cmd(u1): (
                '802-11-wireless.band:a\n'
                '802-11-wireless.bssid:\n'
                '802-11-wireless.powersave:2 (disable)\n'
                'connection.autoconnect:yes\n'
                'connection.autoconnect-retries:0\n'
            ),
            policy_cmd(u2): (
                '802-11-wireless.band:--\n'
                '802-11-wireless.bssid:AA\\:BB\\:CC\\:DD\\:EE\\:01\n'
                '802-11-wireless.powersave:3 (enable)\n'
                'connection.autoconnect:no\n'
                'connection.autoconnect-retries:-1\n'
            ),
        })
        self.assertEqual(mixed['activeWifiProfileBandLock'], 'unset')
        self.assertEqual(mixed['activeWifiProfilePowersave'], 'unknown')
        self.assertTrue(mixed['activeWifiProfileBssidPinned'])
        self.assertEqual(mixed['activeWifiProfileAutoconnect'], 'no')
        self.assertEqual(mixed['activeWifiProfileAutoconnectRetries'], -1)
        self.assertTrue(mixed['confirmBandLockRecommended'])

    def test_bssid_pinned_to_weaker_ap_warns_with_signal_gap(self):
        uuid = '40000000-0000-0000-0000-000000000001'
        result = self.collect({
            CACHED_FREQ_CMD: (
                r'*:5180 MHz:55:my\:mesh' + '\n'
                + r' :5240 MHz:85:my\:mesh' + '\n'
                + r' :2437 MHz:99:my\:mesh' + '\n'
                + r' :5180 MHz:95:other-net' + '\n'
            ),
            ACTIVE_CONNS_CMD: f'802-11-wireless:{uuid}\n',
            policy_cmd(uuid): (
                '802-11-wireless.band:a\n'
                '802-11-wireless.bssid:AA\\:BB\\:CC\\:DD\\:EE\\:01\n'
                '802-11-wireless.powersave:2 (disable)\n'
                'connection.autoconnect:yes\n'
                'connection.autoconnect-retries:0\n'
            ),
        })
        self.assertTrue(result['activeWifiProfileBssidPinned'])
        self.assertEqual(result['sameSsidSameBandApCount'], 2)
        self.assertEqual(result['activeSignalPct'], 55)
        self.assertEqual(result['strongestSameSsidSameBandSignalPct'], 85)
        self.assertEqual(result['signalGapToStrongestSameBandPct'], 30)
        findings = finding_map(result)
        self.assertIn('bssid_pinned_to_weaker_ap', findings)
        self.assertEqual(findings['bssid_pinned_to_weaker_ap']['severity'], 'warning')
        self.assertNotIn('bssid_pinned_on_multi_ap_network', findings)
        self.assertNotIn('bssid_pinned', findings)
        self.assertEqual(result['warningCount'], 1)

    def test_bssid_pinned_on_multi_ap_mesh_with_small_gap_warns(self):
        uuid = '40000000-0000-0000-0000-000000000002'
        result = self.collect({
            CACHED_FREQ_CMD: (
                '*:5180 MHz:80:my-wifi\n'
                ' :5240 MHz:85:my-wifi\n'
            ),
            ACTIVE_CONNS_CMD: f'802-11-wireless:{uuid}\n',
            policy_cmd(uuid): (
                '802-11-wireless.band:a\n'
                '802-11-wireless.bssid:AA:BB:CC:DD:EE:02\n'
                '802-11-wireless.powersave:2\n'
                'connection.autoconnect:yes\n'
                'connection.autoconnect-retries:0\n'
            ),
        })
        self.assertEqual(result['sameSsidSameBandApCount'], 2)
        self.assertEqual(result['signalGapToStrongestSameBandPct'], 5)
        findings = finding_map(result)
        self.assertIn('bssid_pinned_on_multi_ap_network', findings)
        self.assertEqual(findings['bssid_pinned_on_multi_ap_network']['severity'], 'warning')
        self.assertNotIn('bssid_pinned_to_weaker_ap', findings)
        self.assertNotIn('bssid_pinned', findings)
        self.assertEqual(result['warningCount'], 1)

    def test_bssid_pinned_single_ap_emits_info_only(self):
        uuid = '40000000-0000-0000-0000-000000000003'
        result = self.collect({
            CACHED_FREQ_CMD: '*:5180 MHz:85:my-wifi\n',
            ACTIVE_CONNS_CMD: f'802-11-wireless:{uuid}\n',
            policy_cmd(uuid): (
                '802-11-wireless.band:a\n'
                '802-11-wireless.bssid:AA:BB:CC:DD:EE:03\n'
                '802-11-wireless.powersave:2\n'
                'connection.autoconnect:yes\n'
                'connection.autoconnect-retries:0\n'
            ),
        })
        findings = finding_map(result)
        self.assertIn('bssid_pinned', findings)
        self.assertEqual(findings['bssid_pinned']['severity'], 'info')
        self.assertIn('ok', findings)
        self.assertEqual(result['warningCount'], 0)

    def test_powersave_profile_and_live_iw_power_save(self):
        uuid = '50000000-0000-0000-0000-000000000001'
        live_on = self.collect({
            ('iw', 'dev'): ' Interface wlan0\n',
            ('iw', 'dev', 'wlan0', 'get', 'power_save'): 'Power save: on\n',
            ACTIVE_CONNS_CMD: f'802-11-wireless:{uuid}\n',
            policy_cmd(uuid): (
                '802-11-wireless.band:a\n'
                '802-11-wireless.bssid:\n'
                '802-11-wireless.powersave:2 (disable)\n'
                'connection.autoconnect:yes\n'
                'connection.autoconnect-retries:0\n'
            ),
        })
        self.assertEqual(live_on['livePowerSave'], 'on')
        self.assertIn('powersave_not_disabled', finding_codes(live_on))
        self.assertEqual(live_on['warningCount'], 1)

        both_off = self.collect({
            ('iw', 'dev'): ' Interface wlan0\n',
            ('iw', 'dev', 'wlan0', 'get', 'power_save'): 'Power save: off\n',
            ACTIVE_CONNS_CMD: f'802-11-wireless:{uuid}\n',
            policy_cmd(uuid): (
                '802-11-wireless.band:a\n'
                '802-11-wireless.bssid:\n'
                '802-11-wireless.powersave:2 (disable)\n'
                'connection.autoconnect:yes\n'
                'connection.autoconnect-retries:0\n'
            ),
        })
        self.assertEqual(both_off['livePowerSave'], 'off')
        self.assertEqual(both_off['warningCount'], 0)
        self.assertEqual(finding_codes(both_off), ['ok'])

        multi_iface_one_on = self.collect({
            ('iw', 'dev'): ' Interface wlan0\n Interface wlan1\n',
            ('iw', 'dev', 'wlan0', 'get', 'power_save'): 'Power save: off\n',
            ('iw', 'dev', 'wlan1', 'get', 'power_save'): 'Power save: on\n',
        })
        self.assertEqual(multi_iface_one_on['livePowerSave'], 'on')
        self.assertIn('powersave_not_disabled', finding_codes(multi_iface_one_on))

    def test_autoconnect_disabled_and_finite_retries_warn(self):
        uuid = '60000000-0000-0000-0000-000000000001'
        bad_default = self.collect({
            ACTIVE_CONNS_CMD: f'802-11-wireless:{uuid}\n',
            policy_cmd(uuid): (
                '802-11-wireless.band:a\n'
                '802-11-wireless.bssid:\n'
                '802-11-wireless.powersave:2\n'
                'connection.autoconnect:no\n'
                'connection.autoconnect-retries:-1\n'
            ),
        })
        self.assertEqual(bad_default['activeWifiProfileAutoconnect'], 'no')
        self.assertEqual(bad_default['activeWifiProfileAutoconnectRetries'], -1)
        self.assertIn('autoconnect_disabled', finding_codes(bad_default))
        self.assertIn('autoconnect_retries_finite', finding_codes(bad_default))
        self.assertEqual(bad_default['warningCount'], 2)

        bad_four = self.collect({
            ACTIVE_CONNS_CMD: f'802-11-wireless:{uuid}\n',
            policy_cmd(uuid): (
                '802-11-wireless.band:a\n'
                '802-11-wireless.bssid:\n'
                '802-11-wireless.powersave:2\n'
                'connection.autoconnect:yes\n'
                'connection.autoconnect-retries:4\n'
            ),
        })
        self.assertEqual(bad_four['activeWifiProfileAutoconnect'], 'yes')
        self.assertEqual(bad_four['activeWifiProfileAutoconnectRetries'], 4)
        self.assertNotIn('autoconnect_disabled', finding_codes(bad_four))
        self.assertIn('autoconnect_retries_finite', finding_codes(bad_four))
        self.assertEqual(bad_four['warningCount'], 1)

    def test_journal_stuck_scan_active_and_resolved_by_reconnect(self):
        active_wedge = self.collect({
            JOURNAL_CMD: (
                'Dec 01 10:00:01 host wpa_supplicant[1]: wlan0: CTRL-EVENT-CONNECTED - Connection to AA:BB:CC:DD:EE:01 completed\n'
                'Dec 01 10:05:01 host wpa_supplicant[1]: wlan0: Reject scan trigger since one is already pending\n'
            ),
        })
        self.assertEqual(active_wedge['journalHealth'], {
            'stuckScanPendingCount': 1,
            'stuckScanSinceLastConnectCount': 1,
            'wnmPreferredListCount': 0,
            'disassociatedCount': 0,
        })
        self.assertIn('wpa_supplicant_stuck_scan', finding_codes(active_wedge))

        resolved_small = self.collect({
            JOURNAL_CMD: (
                'Dec 01 10:00:01 host wpa_supplicant[1]: wlan0: Reject scan trigger since one is already pending\n'
                'Dec 01 10:00:05 host wpa_supplicant[1]: wlan0: Reject scan trigger since one is already pending\n'
                'Dec 01 10:01:00 host wpa_supplicant[1]: wlan0: CTRL-EVENT-CONNECTED - Connection to AA:BB:CC:DD:EE:01 completed\n'
            ),
        })
        self.assertEqual(resolved_small['journalHealth']['stuckScanPendingCount'], 2)
        self.assertEqual(resolved_small['journalHealth']['stuckScanSinceLastConnectCount'], 0)
        self.assertNotIn('wpa_supplicant_stuck_scan', finding_codes(resolved_small))

        resolved_frequent = self.collect({
            JOURNAL_CMD: (
                'Dec 01 10:00:01 host wpa_supplicant[1]: wlan0: Reject scan trigger since one is already pending\n'
                'Dec 01 10:00:05 host wpa_supplicant[1]: wlan0: Reject scan trigger since one is already pending\n'
                'Dec 01 10:00:10 host wpa_supplicant[1]: wlan0: Reject scan trigger since one is already pending\n'
                'Dec 01 10:01:00 host wpa_supplicant[1]: wlan0: CTRL-EVENT-CONNECTED - Connection to AA:BB:CC:DD:EE:01 completed\n'
            ),
        })
        self.assertEqual(resolved_frequent['journalHealth']['stuckScanPendingCount'], 3)
        self.assertEqual(resolved_frequent['journalHealth']['stuckScanSinceLastConnectCount'], 0)
        self.assertIn('wpa_supplicant_stuck_scan', finding_codes(resolved_frequent))

    def test_journal_wnm_steering_and_non_local_disassociations(self):
        result = self.collect({
            JOURNAL_CMD: (
                'Dec 01 10:00:01 host wpa_supplicant[1]: wlan0: WNM: Preferred List Available\n'
                'Dec 01 10:01:01 host wpa_supplicant[1]: wlan0: WNM: Preferred List Available\n'
                'Dec 01 10:02:01 host wpa_supplicant[1]: wlan0: WNM: Preferred List Available\n'
                'Dec 01 10:03:01 host wpa_supplicant[1]: wlan0: CTRL-EVENT-DISCONNECTED bssid=AA:BB:CC:DD:EE:01 reason=3 locally_generated=1\n'
                'Dec 01 10:04:01 host wpa_supplicant[1]: wlan0: CTRL-EVENT-DISCONNECTED bssid=AA:BB:CC:DD:EE:01 reason=4\n'
                'Dec 01 10:05:01 host wpa_supplicant[1]: wlan0: Disassociated from AA:BB:CC:DD:EE:01\n'
                'Dec 01 10:06:01 host wpa_supplicant[1]: wlan0: CTRL-EVENT-DISCONNECTED bssid=AA:BB:CC:DD:EE:01 reason=7\n'
            ),
        })
        self.assertEqual(result['journalHealth'], {
            'stuckScanPendingCount': 0,
            'stuckScanSinceLastConnectCount': 0,
            'wnmPreferredListCount': 3,
            'disassociatedCount': 3,
        })
        self.assertIn('frequent_wnm_roaming_steering', finding_codes(result))
        self.assertIn('frequent_wifi_disassociations', finding_codes(result))
        self.assertEqual(result['warningCount'], 2)

        local_only = self.collect({
            JOURNAL_CMD: (
                'Dec 01 10:03:01 host wpa_supplicant[1]: wlan0: CTRL-EVENT-DISCONNECTED bssid=AA:BB:CC:DD:EE:01 reason=3 locally_generated=1\n'
                'Dec 01 10:04:01 host wpa_supplicant[1]: wlan0: CTRL-EVENT-DISCONNECTED bssid=AA:BB:CC:DD:EE:01 reason=3 locally_generated=1\n'
                'Dec 01 10:05:01 host wpa_supplicant[1]: wlan0: CTRL-EVENT-DISCONNECTED bssid=AA:BB:CC:DD:EE:01 reason=3 locally_generated=1\n'
            ),
        })
        self.assertEqual(local_only['journalHealth']['disassociatedCount'], 0)
        self.assertNotIn('frequent_wifi_disassociations', finding_codes(local_only))

    def test_strict_privacy_never_leaks_identifiers_or_secrets(self):
        uuid = 'deadbeef-1234-5678-90ab-cdef12345678'
        result = self.collect({
            ('iw', 'dev'): 'phy#0\n Interface wlan0\n',
            ('iw', 'dev', 'wlan0', 'link'): (
                'Connected to AA:BB:CC:DD:EE:01\n'
                ' SSID: my-wifi\n'
                ' freq: 5975\n'
            ),
            ('iw', 'dev', 'wlan0', 'get', 'power_save'): 'Power save: on\n',
            ('iw', 'dev', 'wlan0', 'scan', 'dump'): (
                'BSS AA:BB:CC:DD:EE:01(on wlan0)\n'
                ' freq: 6295\n'
                ' SSID: my-wifi\n'
            ),
            CACHED_FREQ_CMD: (
                '*:5975 MHz:50:my\\:wifi\n'
                ' :6295 MHz:85:my\\:wifi\n'
            ),
            ACTIVE_CONNS_CMD: f'802-11-wireless:{uuid}\n',
            policy_cmd(uuid): (
                '802-11-wireless.band:\n'
                '802-11-wireless.bssid:AA\\:BB\\:CC\\:DD\\:EE\\:01\n'
                '802-11-wireless.powersave:0 (default)\n'
                'connection.autoconnect:no\n'
                'connection.autoconnect-retries:-1\n'
                'connection.id:my-private-profile\n'
                '802-11-wireless-security.psk:example-secret-pass\n'
            ),
            JOURNAL_CMD: (
                'Dec 01 10:00:01 secret-host-name wpa_supplicant[1]: wlan0: Reject scan trigger since one is already pending\n'
                'Dec 01 10:01:01 secret-host-name wpa_supplicant[1]: wlan0: WNM: Preferred List Available\n'
                'Dec 01 10:02:01 secret-host-name wpa_supplicant[1]: wlan0: CTRL-EVENT-DISCONNECTED bssid=AA:BB:CC:DD:EE:01 reason=4\n'
            ),
        })
        serialized = json.dumps(result, ensure_ascii=False)
        for sensitive in (
            'my-wifi',
            'my:wifi',
            'my\\:wifi',
            'AA:BB:CC:DD:EE:01',
            'my-private-profile',
            uuid,
            'example-secret-pass',
            'secret-host-name',
            'Reject scan trigger',
            'WNM: Preferred List Available',
            'CTRL-EVENT-DISCONNECTED',
        ):
            self.assertNotIn(sensitive, serialized)


if __name__ == '__main__':
    unittest.main()
