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
    'nmcli', '--terse', '--fields', 'IN-USE,FREQ', 'device', 'wifi',
    'list', '--rescan', 'no',
)


def policy_cmd(uuid):
    return (
        'nmcli', '--terse', '--fields',
        '802-11-wireless.band,802-11-wireless.powersave',
        'connection', 'show', 'uuid', uuid,
    )


class WifiEvidenceTests(unittest.TestCase):
    def collect(self, replies):
        self.commands = []

        def run(args):
            self.commands.append(tuple(args))
            value = replies.get(tuple(args))
            return {'status': 'tool-unavailable' if value is None else 'ok',
                    'output': value or ''}

        result = wifi.collect(run)
        forbidden_tokens = {'modify', 'up', 'down', 'connect', 'rescan', 'add', 'delete'}
        for command in self.commands:
            self.assertTrue(forbidden_tokens.isdisjoint(command), f'Forbidden command: {command}')
            if 'scan' in command:
                self.assertEqual(command[-2:], ('scan', 'dump'))
            if command[0] == 'nmcli':
                if 'device' in command and 'wifi' in command and 'list' in command:
                    self.assertEqual(command[-2:], ('--rescan', 'no'))
                else:
                    self.assertIn('connection', command)
                    self.assertIn('show', command)
        return result

    def test_current_six_ghz_recommends_trial_without_exposing_identity(self):
        result = self.collect({
            ('iw', 'dev'): 'phy#0\n Interface wlan0\n',
            ('iw', 'dev', 'wlan0', 'link'):
                'Connected to 11:22:33:44:55:66\n SSID: private-name\n freq: 5975\n',
        })
        self.assertTrue(result['currentConnection6GHz'])
        self.assertTrue(result['environment6GHzObserved'])
        self.assertIn('5 GHz', result['recommendation'])
        self.assertNotIn('private-name', str(result))
        self.assertNotIn('11:22:33', str(result))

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
            ('nmcli', '--terse', '--fields', 'IN-USE,FREQ', 'device', 'wifi',
             'list', '--rescan', 'no'): '*:5180 MHz\n:5975 MHz\n',
        })
        self.assertFalse(result['currentConnection6GHz'])
        self.assertTrue(result['cached6GHzObserved'])
        self.assertTrue(result['environment6GHzObserved'])

    def test_missing_tools_are_unknown_not_a_clean_bill(self):
        result = self.collect({})
        self.assertIsNone(result['currentConnection6GHz'])
        self.assertIsNone(result['cached6GHzObserved'])
        self.assertIsNone(result['adapter6GHzListed'])
        self.assertFalse(result['environment6GHzObserved'])

    def test_empty_cache_does_not_invent_a_current_connection(self):
        result = self.collect({
            ('nmcli', '--terse', '--fields', 'IN-USE,FREQ', 'device', 'wifi',
             'list', '--rescan', 'no'): '',
        })
        self.assertIsNone(result['currentConnection6GHz'])
        self.assertFalse(result['cached6GHzObserved'])

    def test_special_channel_and_band_boundaries(self):
        self.assertTrue(wifi.is_6ghz(5935))
        self.assertTrue(wifi.is_6ghz(7115))
        self.assertFalse(wifi.is_6ghz(5885))
        self.assertFalse(wifi.is_6ghz(2412))

    def test_six_ghz_with_unset_band_recommends_confirmation(self):
        uuid = '11111111-2222-3333-4444-555555555555'
        result = self.collect({
            CACHED_FREQ_CMD: '*:5180 MHz\n:6295 MHz\n',
            ACTIVE_CONNS_CMD: f'802-3-ethernet:aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee\n802-11-wireless:{uuid}\n',
            policy_cmd(uuid): '802-11-wireless.band:\n802-11-wireless.powersave:0 (default)\n',
        })
        self.assertTrue(result['environment6GHzObserved'])
        self.assertEqual(result['activeWifiProfileBandLock'], 'unset')
        self.assertEqual(result['activeWifiProfilePowersave'], 'default')
        self.assertTrue(result['confirmBandLockRecommended'])
        self.assertIn('确认是否执行 5 GHz band 绑定', result['recommendation'])

    def test_six_ghz_with_band_a_already_locked_does_not_reprompt(self):
        uuid = '22222222-3333-4444-5555-666666666666'
        result = self.collect({
            CACHED_FREQ_CMD: '*:5180 MHz\n:6295 MHz\n',
            ACTIVE_CONNS_CMD: f'wifi:{uuid}\n',
            policy_cmd(uuid): '802-11-wireless.band:a\n802-11-wireless.powersave:2 (disable)\n',
        })
        self.assertTrue(result['environment6GHzObserved'])
        self.assertEqual(result['activeWifiProfileBandLock'], 'a')
        self.assertEqual(result['activeWifiProfilePowersave'], 'disable')
        self.assertFalse(result['confirmBandLockRecommended'])
        self.assertIn('已绑定 5 GHz', result['recommendation'])
        self.assertIn('无需重复绑定', result['recommendation'])

    def test_current_six_ghz_with_band_a_also_does_not_reprompt(self):
        uuid = '33333333-4444-5555-6666-777777777777'
        result = self.collect({
            ('iw', 'dev'): ' Interface wlan0\n',
            ('iw', 'dev', 'wlan0', 'link'): ' freq: 6295\n',
            ACTIVE_CONNS_CMD: f'802-11-wireless:{uuid}\n',
            policy_cmd(uuid): '802-11-wireless.band:a\n802-11-wireless.powersave:2\n',
        })
        self.assertTrue(result['currentConnection6GHz'])
        self.assertTrue(result['environment6GHzObserved'])
        self.assertEqual(result['activeWifiProfileBandLock'], 'a')
        self.assertFalse(result['confirmBandLockRecommended'])

    def test_parse_band_lock_and_powersave_variants(self):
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
            CACHED_FREQ_CMD: '*:5180 MHz\n:6295 MHz\n',
            ACTIVE_CONNS_CMD: f'802-11-wireless:{u1}\n802-11-wireless:{u2}\n',
            policy_cmd(u1): '802-11-wireless.band:a\n802-11-wireless.powersave:2 (disable)\n',
            policy_cmd(u2): '802-11-wireless.band:a\n802-11-wireless.powersave:2 (disable)\n',
        })
        self.assertEqual(all_locked['activeWifiProfileBandLock'], 'a')
        self.assertEqual(all_locked['activeWifiProfilePowersave'], 'disable')
        self.assertFalse(all_locked['confirmBandLockRecommended'])

        mixed = self.collect({
            CACHED_FREQ_CMD: '*:5180 MHz\n:6295 MHz\n',
            ACTIVE_CONNS_CMD: f'802-11-wireless:{u1}\n802-11-wireless:{u2}\n',
            policy_cmd(u1): '802-11-wireless.band:a\n802-11-wireless.powersave:2 (disable)\n',
            policy_cmd(u2): '802-11-wireless.band:--\n802-11-wireless.powersave:3 (enable)\n',
        })
        self.assertEqual(mixed['activeWifiProfileBandLock'], 'unset')
        self.assertEqual(mixed['activeWifiProfilePowersave'], 'unknown')
        self.assertTrue(mixed['confirmBandLockRecommended'])

    def test_strict_privacy_never_leaks_identifiers_or_secrets(self):
        uuid = 'deadbeef-1234-5678-90ab-cdef12345678'
        result = self.collect({
            ('iw', 'dev'): 'phy#0\n Interface wlan0\n',
            ('iw', 'dev', 'wlan0', 'link'): (
                'Connected to aa:bb:cc:dd:ee:ff\n'
                ' SSID: super-secret-corp-wifi\n'
                ' freq: 5975\n'
            ),
            ('iw', 'dev', 'wlan0', 'scan', 'dump'): (
                'BSS aa:bb:cc:dd:ee:ff(on wlan0)\n'
                ' freq: 6295\n'
                ' SSID: super-secret-corp-wifi\n'
            ),
            CACHED_FREQ_CMD: '*:5975 MHz\n:6295 MHz\n',
            ACTIVE_CONNS_CMD: f'802-11-wireless:{uuid}\n',
            policy_cmd(uuid): (
                '802-11-wireless.band:\n'
                '802-11-wireless.powersave:0 (default)\n'
                'connection.id:my-private-profile\n'
                '802-11-wireless-security.psk:hunter2-secret-pass\n'
            ),
        })
        serialized = json.dumps(result, ensure_ascii=False)
        for sensitive in (
            'super-secret-corp-wifi',
            'aa:bb:cc:dd:ee:ff',
            'my-private-profile',
            uuid,
            'hunter2-secret-pass',
        ):
            self.assertNotIn(sensitive, serialized)


if __name__ == '__main__':
    unittest.main()
