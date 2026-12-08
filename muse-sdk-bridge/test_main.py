import json
from pathlib import Path
import tempfile
import unittest

from main import SdkAdapter, normalize, parse_intent, write_dropin_commands
from tool_exec import read_history

DEVICES = [
    {
        "id": "medidor-pulso-01",
        "name": "Medidor de Vazão",
        "location": "Entrada de água",
    },
    {
        "id": "relay-01",
        "name": "Relé da Bomba",
        "location": "Casa de máquinas",
    },
]


class TestMuseBridge(unittest.TestCase):
    def test_normalize_strips_accents(self):
        self.assertEqual(normalize("Relé da Vazão   Água"), "rele da vazao agua")

    def test_parse_intent_on_off_read(self):
        self.assertEqual(
            parse_intent("ligar o relé da bomba", DEVICES),
            {"deviceId": "relay-01", "action": "on"},
        )
        self.assertEqual(
            parse_intent("desligue a bomba", DEVICES),
            {"deviceId": "relay-01", "action": "off"},
        )
        self.assertEqual(
            parse_intent("qual a vazão da entrada de água", DEVICES),
            {"deviceId": "medidor-pulso-01", "action": "read"},
        )

    def test_parse_intent_unknown_returns_none(self):
        self.assertIsNone(parse_intent("asdf qwerty zxcv", DEVICES))
        self.assertIsNone(parse_intent("ligar dispositivo inexistente", DEVICES))

    def test_write_dropin_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            written = write_dropin_commands(Path(tmp))
            self.assertEqual(
                sorted(written),
                [
                    "iot.control_device.json",
                    "iot.intent.json",
                    "iot.list_devices.json",
                    "iot.read_device.json",
                    "iot.read_history.json",
                    "iot.register_device.json",
                    "iot.remove_device.json",
                ],
            )
            for name in written:
                data = json.loads((Path(tmp) / name).read_text(encoding="utf-8"))
                self.assertIn("description", data)
                self.assertIsInstance(data["exec"], list)

    def test_read_history_hourly_aggregation(self):
        with tempfile.TemporaryDirectory() as tmp:
            int_dir = Path(tmp) / "int410"
            int_dir.mkdir(parents=True)
            (int_dir / "regras.json").write_text('{"minPulsos": 5}', encoding="utf-8")
            (int_dir / "banco.csv").write_text(
                "\n".join([
                    "Data/Hora,fCnt,Seq,RSSI,SNR,Bat,Modo,Res,Tipo,Fraude,CH1,CH2,CH3,CH4,CH5,CH6,CH7,CH8,CH9",
                    "08/12/2026 13:58:00,1,1,-60,10,4.20 V,HallSensor9,0,periodic,0x00,0,0,0,0,100,0,0,0,0",
                    "08/12/2026 13:59:00,2,2,-60,10,4.20 V,HallSensor9,0,periodic,0x00,0,0,0,0,105,0,0,0,0",
                    "08/12/2026 14:01:00,3,3,-61,11,4.20 V,HallSensor9,0,periodic,0x00,0,0,0,0,120,0,0,0,0",
                ]) + "\n",
                encoding="utf-8",
            )
            res = read_history({"channel": "ch5", "hours": 10}, data_dir=Path(tmp))
            self.assertTrue(res["ok"])
            self.assertEqual(res["totalRows"], 3)
            self.assertEqual(res["rules"], {"minPulsos": 5})
            self.assertEqual(len(res["hourly"]), 2)
            self.assertEqual(res["hourly"][0]["pulses"], 5)
            self.assertEqual(res["hourly"][1]["pulses"], 15)

    def test_sdk_adapter_empty_token_falls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdk = SdkAdapter(token="", state_dir=tmp)
            self.assertFalse(sdk.start())
            self.assertFalse(sdk.is_paired())


if __name__ == "__main__":
    unittest.main()
