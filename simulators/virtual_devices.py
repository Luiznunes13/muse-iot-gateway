"""Simulador local de dispositivos IoT (medidor de pulso LoRaWAN e relé MQTT)."""

from datetime import datetime, timezone
import json
import os
import random
import signal
import sys
import time
import uuid

METER_DEV_EUI = "0004a30b001c0001"
METER_NAME = "medidor-pulso-01"
RELAY_STATE_TOPIC = "gateway/devices/relay-01/state"
RELAY_COMMAND_TOPIC = "gateway/devices/relay-01/set"


def handle_relay_command(current: str, payload_bytes: bytes) -> str:
    """Processa comando de atuador e retorna o novo estado ('on' ou 'off')."""
    try:
        raw = payload_bytes.decode("utf-8").strip()
    except UnicodeDecodeError:
        return current

    value = raw
    if raw.startswith("{"):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return current
        if not isinstance(data, dict):
            return current
        raw_state = data.get("state")
        if raw_state is None:
            raw_state = data.get("value")
        if raw_state is None:
            return current
        value = str(raw_state).strip()

    normalized = value.lower()
    if normalized in ("on", "true", "1", "ligar", "ligado"):
        return "on"
    if normalized in ("off", "false", "0", "desligar", "desligado"):
        return "off"
    if normalized == "toggle":
        return "off" if current == "on" else "on"
    return current


def build_meter_uplink(
    app_id: str,
    pulses: int,
    flow_lpm: float,
    battery: int,
    rssi: int,
    snr: float,
) -> dict:
    """Monta payload compatível com uplink JSON do ChirpStack v4."""
    return {
        "deduplicationId": str(uuid.uuid4()),
        "time": datetime.now(timezone.utc).isoformat(),
        "deviceInfo": {
            "deviceName": METER_NAME,
            "devEui": METER_DEV_EUI,
            "applicationId": app_id,
        },
        "fPort": 2,
        "object": {
            "pulses": pulses,
            "flow_lpm": round(flow_lpm, 2),
            "battery": battery,
        },
        "rxInfo": [
            {
                "rssi": rssi,
                "snr": round(snr, 1),
            }
        ],
    }


def main() -> None:
    import paho.mqtt.client as mqtt

    mqtt_host = os.getenv("MQTT_HOST", "mosquitto")
    mqtt_port = int(os.getenv("MQTT_PORT", "1883"))
    app_id = os.getenv("CHIRPSTACK_APP_ID", "demo-app")
    interval = float(os.getenv("PUBLISH_INTERVAL", "5"))
    meter_topic = f"application/{app_id}/device/{METER_DEV_EUI}/event/up"

    state = {"relay": "off", "pulses": 100, "battery": 98, "connected": False}
    running = True

    def stop_handler(_signum, _frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, stop_handler)
    signal.signal(signal.SIGTERM, stop_handler)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="muse-virtual-devices")
    client.reconnect_delay_set(min_delay=1, max_delay=30)

    def publish_relay_state(c):
        payload = json.dumps({"state": state["relay"]})
        c.publish(RELAY_STATE_TOPIC, payload, qos=1, retain=True)

    def on_connect(c, _userdata, _flags, reason_code, _properties):
        if reason_code == 0:
            state["connected"] = True
            print(f"[simulador] Conectado ao broker MQTT {mqtt_host}:{mqtt_port}")
            c.subscribe(RELAY_COMMAND_TOPIC, qos=1)
            publish_relay_state(c)
        else:
            print(f"[simulador] Falha ao conectar ao MQTT: {reason_code}")

    def on_disconnect(_c, _userdata, _flags, reason_code, _properties):
        state["connected"] = False
        print(f"[simulador] Desconectado do MQTT ({reason_code}); reconectando...")

    def on_message(c, _userdata, msg):
        if msg.topic == RELAY_COMMAND_TOPIC:
            previous = state["relay"]
            updated = handle_relay_command(previous, msg.payload)
            state["relay"] = updated
            publish_relay_state(c)
            if updated != previous:
                print(f"[simulador] Relé relay-01 alterado: {previous} -> {updated}")
            else:
                print(f"[simulador] Relé relay-01 mantido em: {updated}")

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message

    while running:
        try:
            client.connect(mqtt_host, mqtt_port, keepalive=60)
            break
        except OSError as exc:
            print(f"[simulador] Aguardando broker MQTT em {mqtt_host}:{mqtt_port} ({exc})")
            time.sleep(2)

    client.loop_start()
    try:
        while running:
            if state["connected"]:
                # Vazão simulada maior quando o relé da bomba está ligado
                flow = random.uniform(11.0, 15.5) if state["relay"] == "on" else random.uniform(0.0, 0.4)
                state["pulses"] += max(1, int(round(flow))) if state["relay"] == "on" else 0
                rssi = random.randint(-110, -80)
                snr = random.uniform(2.0, 9.5)

                uplink = build_meter_uplink(
                    app_id=app_id,
                    pulses=state["pulses"],
                    flow_lpm=flow,
                    battery=state["battery"],
                    rssi=rssi,
                    snr=snr,
                )
                client.publish(meter_topic, json.dumps(uplink), qos=0)
                publish_relay_state(client)
                print(
                    f"[simulador] Uplink {METER_NAME}: {uplink['object']['flow_lpm']} L/min "
                    f"| pulsos={state['pulses']} | relé={state['relay']}"
                )
            time.sleep(interval)
    finally:
        client.loop_stop()
        client.disconnect()
        sys.exit(0)


if __name__ == "__main__":
    main()
