const { EventEmitter } = require("events");
const fs = require("fs");
const path = require("path");

const DEVICE_TYPES = ["relay", "pulse_meter", "sensor", "generic"];
const PROTOCOLS = ["mqtt", "lorawan"];
const ACCESS_MODES = ["read", "write", "readwrite"];
const ID_REGEX = /^[a-z0-9][a-z0-9_-]{0,47}$/;

const SEED_DEVICES = [
  {
    id: "medidor-pulso-01",
    name: "Medidor de Vazão",
    location: "Entrada de água",
    type: "pulse_meter",
    protocol: "lorawan",
    unit: "L/min",
    access: "read",
    requireConfirmation: false,
    stateTopic: "application/demo-app/device/0004a30b001c0001/event/up",
    commandTopic: "",
    valuePath: "object.flow_lpm",
    enabled: true,
  },
  {
    id: "relay-01",
    name: "Relé da Bomba",
    location: "Casa de máquinas",
    type: "relay",
    protocol: "mqtt",
    unit: "",
    access: "readwrite",
    requireConfirmation: true,
    stateTopic: "gateway/devices/relay-01/state",
    commandTopic: "gateway/devices/relay-01/set",
    valuePath: "state",
    enabled: true,
  },
];

function isReadable(device) {
  return device.access === "read" || device.access === "readwrite";
}

function isWritable(device) {
  return device.access === "write" || device.access === "readwrite";
}

function validateDevice(raw) {
  if (!raw || typeof raw !== "object") {
    throw new Error("Dispositivo inválido: objeto esperado.");
  }

  const device = {
    id: String(raw.id || "").trim(),
    name: String(raw.name || "").trim(),
    location: String(raw.location || "").trim(),
    type: String(raw.type || "generic").trim(),
    protocol: String(raw.protocol || "mqtt").trim(),
    unit: String(raw.unit || "").trim(),
    access: String(raw.access || "read").trim(),
    requireConfirmation: Boolean(raw.requireConfirmation),
    stateTopic: String(raw.stateTopic || "").trim(),
    commandTopic: String(raw.commandTopic || "").trim(),
    valuePath: String(raw.valuePath || "").trim(),
    enabled: raw.enabled === undefined ? true : Boolean(raw.enabled),
  };

  if (!ID_REGEX.test(device.id)) {
    throw new Error(
      "ID inválido: use apenas letras minúsculas, números, '-' ou '_', começando por letra/número (máx. 48 caracteres)."
    );
  }
  if (!device.name) {
    throw new Error("Nome amigável do dispositivo é obrigatório.");
  }
  if (!DEVICE_TYPES.includes(device.type)) {
    throw new Error(`Tipo inválido: ${device.type}. Use: ${DEVICE_TYPES.join(", ")}.`);
  }
  if (!PROTOCOLS.includes(device.protocol)) {
    throw new Error(`Protocolo inválido: ${device.protocol}. Use: ${PROTOCOLS.join(", ")}.`);
  }
  if (!ACCESS_MODES.includes(device.access)) {
    throw new Error(`Modo de acesso inválido: ${device.access}. Use: ${ACCESS_MODES.join(", ")}.`);
  }
  if (isReadable(device) && !device.stateTopic) {
    throw new Error("Tópico de estado (stateTopic) é obrigatório para dispositivos de leitura.");
  }
  if (isWritable(device)) {
    if (!device.commandTopic) {
      throw new Error("Tópico de comando (commandTopic) é obrigatório para dispositivos de escrita.");
    }
    if (device.commandTopic.includes("+") || device.commandTopic.includes("#")) {
      throw new Error("Tópico de comando (commandTopic) não pode conter wildcards ('+' ou '#').");
    }
  }

  return device;
}

function getPath(obj, dotPath) {
  if (!dotPath) return obj;
  if (obj === null || obj === undefined) return undefined;
  const parts = String(dotPath).split(".");
  let current = obj;
  for (const part of parts) {
    if (current === null || current === undefined) return undefined;
    current = current[part];
  }
  return current;
}

function normalizeRelayLabel(value) {
  if (value === true || value === 1) return "ligado";
  if (value === false || value === 0) return "desligado";
  const str = String(value ?? "").trim().toLowerCase();
  if (["on", "true", "1", "ligado", "ligar"].includes(str)) return "ligado";
  if (["off", "false", "0", "desligado", "desligar"].includes(str)) return "desligado";
  return String(value ?? "");
}

function toSemantic(device, payload) {
  const extracted = device.valuePath ? getPath(payload, device.valuePath) : payload;
  const value = device.type === "relay" ? normalizeRelayLabel(extracted) : extracted;
  const unit = device.unit || "";
  const locPart = device.location ? ` (${device.location})` : "";
  const valueStr = value === undefined || value === null ? "sem leitura" : String(value);
  const unitPart = unit && value !== undefined && value !== null ? ` ${unit}` : "";

  const semantic = {
    deviceId: device.id,
    name: device.name,
    location: device.location,
    value,
    unit,
    text: `${device.name}${locPart}: ${valueStr}${unitPart}`,
    ts: new Date().toISOString(),
  };

  if (payload && typeof payload === "object") {
    const rssi = getPath(payload, "rxInfo.0.rssi");
    if (typeof rssi === "number") semantic.rssi = rssi;
    const battery = getPath(payload, "object.battery");
    if (typeof battery === "number") semantic.battery = battery;
  }

  return semantic;
}

function extractDevEui(device) {
  const topic = device.commandTopic || device.stateTopic || "";
  const match = topic.match(/\/device\/([^/]+)\//);
  return match ? match[1] : device.id;
}

function buildCommand(device, action, value) {
  if (!isWritable(device)) {
    throw new Error(`Dispositivo '${device.name}' (${device.id}) é somente leitura.`);
  }
  if (!device.commandTopic) {
    throw new Error(`Dispositivo '${device.id}' não possui commandTopic configurado.`);
  }

  const act = String(action || "set").trim().toLowerCase();
  let body;
  if (act === "on" || act === "off") {
    body = { state: act };
  } else if (act === "set") {
    body = device.type === "relay" ? { state: String(value) } : { value };
  } else {
    throw new Error(`Ação inválida: ${action}. Use 'on', 'off' ou 'set'.`);
  }

  if (device.protocol === "lorawan") {
    return {
      topic: device.commandTopic,
      payload: {
        devEui: extractDevEui(device),
        confirmed: false,
        fPort: 10,
        object: body,
      },
    };
  }

  return {
    topic: device.commandTopic,
    payload: body,
  };
}

function toolCatalog(devices) {
  const tools = [];
  for (const device of devices) {
    if (!device.enabled) continue;
    const safeId = device.id.replace(/-/g, "_");
    const loc = device.location ? ` em ${device.location}` : "";
    const unitInfo = device.unit ? ` (unidade: ${device.unit})` : "";

    if (isReadable(device)) {
      tools.push({
        name: `ler_${safeId}`,
        description: `Lê o estado ou telemetria atual de ${device.name}${loc}${unitInfo}.`,
        deviceId: device.id,
        action: "read",
        parameters: {
          type: "object",
          properties: {},
          additionalProperties: false,
        },
        requiresConfirmation: false,
      });
    }

    if (isWritable(device)) {
      const schema =
        device.type === "relay"
          ? {
              type: "object",
              properties: {
                action: { type: "string", enum: ["on", "off"] },
              },
              required: ["action"],
              additionalProperties: false,
            }
          : {
              type: "object",
              properties: {
                value: { type: "number" },
              },
              required: ["value"],
              additionalProperties: false,
            };

      tools.push({
        name: `acionar_${safeId}`,
        description: `Aciona ou envia comando para ${device.name}${loc}${unitInfo}.`,
        deviceId: device.id,
        action: "command",
        parameters: schema,
        requiresConfirmation: Boolean(device.requireConfirmation),
      });
    }
  }
  return tools;
}

class DeviceRegistry extends EventEmitter {
  constructor(filePath) {
    super();
    this.filePath = filePath;
    this.devices = new Map();
    this.runtime = new Map();
  }

  load() {
    if (!fs.existsSync(this.filePath)) {
      this.devices.clear();
      for (const seed of SEED_DEVICES) {
        const valid = validateDevice(seed);
        this.devices.set(valid.id, valid);
      }
      this.save();
      return this.list();
    }

    const raw = fs.readFileSync(this.filePath, "utf8");
    const parsed = JSON.parse(raw);
    const items = Array.isArray(parsed) ? parsed : parsed.devices || [];
    this.devices.clear();
    for (const item of items) {
      const valid = validateDevice(item);
      this.devices.set(valid.id, valid);
    }
    return this.list();
  }

  save() {
    const dir = path.dirname(this.filePath);
    fs.mkdirSync(dir, { recursive: true });
    const tmpPath = `${this.filePath}.tmp`;
    const payload = JSON.stringify(this.list(), null, 2);
    fs.writeFileSync(tmpPath, payload, "utf8");
    fs.renameSync(tmpPath, this.filePath);
  }

  list() {
    return Array.from(this.devices.values()).map((d) => ({ ...d }));
  }

  get(id) {
    const dev = this.devices.get(id);
    return dev ? { ...dev } : null;
  }

  upsert(rawDevice) {
    const valid = validateDevice(rawDevice);
    this.devices.set(valid.id, valid);
    this.save();
    this.emit("change", this.list());
    return { ...valid };
  }

  remove(id) {
    const existed = this.devices.delete(id);
    this.runtime.delete(id);
    if (existed) {
      this.save();
      this.emit("change", this.list());
    }
    return existed;
  }

  findByTopic(topic) {
    const matches = [];
    for (const dev of this.devices.values()) {
      if (dev.enabled && dev.stateTopic === topic) {
        matches.push({ ...dev });
      }
    }
    return matches;
  }

  markSeen(id, semantic) {
    const prev = this.runtime.get(id) || {};
    this.runtime.set(id, {
      ...prev,
      lastSeen: Date.now(),
      lastState: semantic,
    });
  }

  isOnline(id, timeoutMs = 60000) {
    const rt = this.runtime.get(id);
    if (!rt || !rt.lastSeen) return false;
    return Date.now() - rt.lastSeen <= timeoutMs;
  }

  listWithStatus(timeoutMs = 60000) {
    return this.list().map((dev) => {
      const rt = this.runtime.get(dev.id);
      return {
        ...dev,
        online: this.isOnline(dev.id, timeoutMs),
        lastSeen: rt && rt.lastSeen ? new Date(rt.lastSeen).toISOString() : null,
        lastState: rt ? rt.lastState || null : null,
      };
    });
  }
}

module.exports = {
  DEVICE_TYPES,
  PROTOCOLS,
  ACCESS_MODES,
  SEED_DEVICES,
  DeviceRegistry,
  validateDevice,
  getPath,
  toSemantic,
  buildCommand,
  toolCatalog,
  isReadable,
  isWritable,
};
