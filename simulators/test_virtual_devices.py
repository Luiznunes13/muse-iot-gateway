import json
import unittest

from virtual_devices import build_meter_uplink, handle_relay_command


class TestVirtualDevices(unittest.TestCase):
    def test_json_on_and_off(self):
        self.assertEqual(handle_relay_command("off", b'{"state": "on"}'), "on")
        self.assertEqual(handle_relay_command("on", b'{"state": "off"}'), "off")

    def test_plain_text_and_toggle(self):
        self.assertEqual(handle_relay_command("off", b"on"), "on")
        self.assertEqual(handle_relay_command("on", b"off"), "off")
        self.assertEqual(handle_relay_command("off", b"toggle"), "on")
        self.assertEqual(handle_relay_command("on", b"toggle"), "off")

    def test_invalid_payload_keeps_current_state(self):
        self.assertEqual(handle_relay_command("on", b"{bad json"), "on")
        self.assertEqual(handle_relay_command("off", b'{"other": 1}'), "off")
        self.assertEqual(handle_relay_command("on", b"unknown"), "on")
        self.assertEqual(handle_relay_command("off", b"\xff\xfe"), "off")

    def test_build_meter_uplink_shape(self):
        uplink = build_meter_uplink("demo-app", 120, 12.345, 95, -92, 6.44)
        self.assertEqual(uplink["deviceInfo"]["applicationId"], "demo-app")
        self.assertEqual(uplink["object"]["pulses"], 120)
        self.assertEqual(uplink["object"]["flow_lpm"], 12.35)
        self.assertEqual(uplink["rxInfo"][0]["rssi"], -92)
        self.assertTrue(json.dumps(uplink))


if __name__ == "__main__":
    unittest.main()
