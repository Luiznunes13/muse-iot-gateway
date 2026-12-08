const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const os = require("os");
const path = require("path");

const {
  DeviceRegistry,
  SEED_DEVICES,
  validateDevice,
  toSemantic,
  buildCommand,
  toolCatalog,
} = require("../lib/device-registry");

test("validateDevice rejeita ID inválido, falta de commandTopic e wildcard", () => {
  assert.throws(
    () => validateDevice({ id: "Relay 01!", name: "Teste", access: "read", stateTopic: "a/b" }),
    /ID inválido/
  );
  assert.throws(
    () => validateDevice({ id: "relay-2", name: "Relé", access: "write", commandTopic: "" }),
    /commandTopic/
  );
  assert.throws(
    () => validateDevice({ id: "relay-2", name: "Relé", access: "write", commandTopic: "gw/+/set" }),
    /wildcards/
  );
});

test("toSemantic traduz payload ChirpStack e estado de relé", () => {
  const meter = SEED_DEVICES[0];
  const meterSem = toSemantic(meter, {
    object: { flow_lpm: 12.4, battery: 97 },
    rxInfo: [{ rssi: -88 }],
  });
  assert.equal(meterSem.value, 12.4);
  assert.equal(meterSem.rssi, -88);
  assert.equal(meterSem.battery, 97);
  assert.equal(meterSem.text, "Medidor de Vazão (Entrada de água): 12.4 L/min");

  const relay = SEED_DEVICES[1];
  const onSem = toSemantic(relay, { state: "on" });
  const offSem = toSemantic(relay, { state: false });
  assert.equal(onSem.value, "ligado");
  assert.equal(onSem.text, "Relé da Bomba (Casa de máquinas): ligado");
  assert.equal(offSem.value, "desligado");
});

test("buildCommand bloqueia leitura apenas e gera tópico/payload para escrita", () => {
  const meter = SEED_DEVICES[0];
  assert.throws(() => buildCommand(meter, "on"), /somente leitura/);

  const relay = SEED_DEVICES[1];
  const cmd = buildCommand(relay, "on");
  assert.equal(cmd.topic, "gateway/devices/relay-01/set");
  assert.deepEqual(cmd.payload, { state: "on" });
});

test("toolCatalog gera 1 tool para medidor e 2 tools para relé", () => {
  const tools = toolCatalog(SEED_DEVICES);
  const meterTools = tools.filter((t) => t.deviceId === "medidor-pulso-01");
  const relayTools = tools.filter((t) => t.deviceId === "relay-01");
  assert.equal(meterTools.length, 1);
  assert.equal(meterTools[0].name, "ler_medidor_pulso_01");
  assert.equal(relayTools.length, 2);
  assert.equal(relayTools[0].name, "ler_relay_01");
  assert.equal(relayTools[1].name, "acionar_relay_01");
  assert.equal(relayTools[1].requiresConfirmation, true);
});

test("DeviceRegistry semeia arquivo inexistente, persiste upsert e remove", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "muse-reg-"));
  const filePath = path.join(dir, "registry.json");
  try {
    const reg = new DeviceRegistry(filePath);
    const initial = reg.load();
    assert.equal(initial.length, 2);
    assert.equal(fs.existsSync(filePath), true);

    reg.upsert({
      id: "sensor-temp-01",
      name: "Sensor de Temperatura",
      location: "Estufa",
      type: "sensor",
      protocol: "mqtt",
      unit: "°C",
      access: "read",
      stateTopic: "gateway/devices/temp-01/state",
      valuePath: "temp",
    });

    const reloaded = new DeviceRegistry(filePath);
    assert.equal(reloaded.load().length, 3);
    assert.equal(reloaded.get("sensor-temp-01").name, "Sensor de Temperatura");

    assert.equal(reloaded.remove("sensor-temp-01"), true);
    const afterDelete = new DeviceRegistry(filePath);
    assert.equal(afterDelete.load().length, 2);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
