import importlib.util
from pathlib import Path
import unittest

SPEC = importlib.util.spec_from_file_location(
    'wifi', Path(__file__).resolve().parents[1] / 'scripts/check_wifi_environment.py')
wifi = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(wifi)


class WifiEvidenceTests(unittest.TestCase):
    def collect(self, replies):
        self.commands = []

        def run(args):
            self.commands.append(tuple(args))
            value = replies.get(tuple(args))
            return {'status': 'tool-unavailable' if value is None else 'ok',
                    'output': value or ''}

        result = wifi.collect(run)
        for command in self.commands:
            self.assertNotIn('connect', command)
            self.assertNotIn('rescan', command)
            if 'scan' in command:
                self.assertEqual(command[-2:], ('scan', 'dump'))
            if command[0] == 'nmcli':
                self.assertEqual(command[-2:], ('--rescan', 'no'))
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


if __name__ == '__main__':
    unittest.main()
