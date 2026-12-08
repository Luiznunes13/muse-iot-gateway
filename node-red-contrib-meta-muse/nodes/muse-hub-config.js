const path = require("path");
const mqtt = require("mqtt");
const WebSocket = require("ws");

const {
  DeviceRegistry,
  toSemantic,
  buildCommand,
  toolCatalog,
} = require("../lib/device-registry");

module.exports = function (RED) {
  const userDir = (RED.settings && RED.settings.userDir) || ".";
  const registryPath = path.join(userDir, "muse-registry.json");
  const registry = new DeviceRegistry(registryPath);
  registry.load();

  const activeHubs = new Set();

  function getTimeoutMs() {
    for (const hub of activeHubs) {
      if (hub.offlineTimeoutMs) return hub.offlineTimeoutMs;
    }
    return 60000;
  }

  function getPrimaryHub() {
    for (const hub of activeHubs) {
      return hub;
    }
    return null;
  }

  function publishDeviceList() {
    if (RED.comms && typeof RED.comms.publish === "function") {
      RED.comms.publish("muse/devices", registry.listWithStatus(getTimeoutMs()), false);
    }
  }

  const readPerm =
    RED.auth && typeof RED.auth.needsPermission === "function"
      ? RED.auth.needsPermission("muse.read")
      : (_req, _res, next) => next();
  const writePerm =
    RED.auth && typeof RED.auth.needsPermission === "function"
      ? RED.auth.needsPermission("muse.write")
      : (_req, _res, next) => next();

  RED.httpAdmin.get("/muse/devices", readPerm, (_req, res) => {
    res.json(registry.listWithStatus(getTimeoutMs()));
  });

  RED.httpAdmin.post("/muse/devices", writePerm, (req, res) => {
    try {
      const saved = registry.upsert(req.body);
      publishDeviceList();
      res.json(saved);
    } catch (err) {
      res.status(400).json({ error: err.message });
    }
  });

  RED.httpAdmin.delete("/muse/devices/:id", writePerm, (req, res) => {
    const removed = registry.remove(req.params.id);
    if (!removed) {
      return res.status(404).json({ error: "Dispositivo não encontrado." });
    }
    publishDeviceList();
    return res.json({ ok: true, id: req.params.id });
  });

  RED.httpAdmin.post("/muse/devices/:id/command", writePerm, (req, res) => {
    const hub = getPrimaryHub();
    if (!hub) {
      return res.status(503).json({
        ok: false,
        error: "Nenhum hub Muse ativo no fluxo implantado.",
      });
    }
    const { action, value } = req.body || {};
    const result = hub.command(req.params.id, action || "set", value, {
      confirmed: true,
      source: "editor",
    });
    const status = result.ok ? 200 : 400;
    return res.status(status).json(result);
  });

  RED.httpAdmin.get("/muse/catalog", readPerm, (_req, res) => {
    res.json({
      devices: registry.list(),
      tools: toolCatalog(registry.list()),
    });
  });

  function MuseHubConfigNode(config) {
    RED.nodes.createNode(this, config);
    const node = this;

    node.brokerUrl = (config.brokerUrl || "mqtt://mosquitto:1883").trim();
    node.bridgeUrl = (config.bridgeUrl || "ws://muse-sdk-bridge:8765/ws").trim();
    const timeoutSec = Number(config.offlineTimeout);
    node.offlineTimeoutMs = (Number.isFinite(timeoutSec) && timeoutSec > 0 ? timeoutSec : 60) * 1000;

    node.deviceNodes = new Set();
    node.subscribedTopics = new Set();
    node.onlineStates = new Map();
    node.closing = false;
    node.ws = null;
    node.wsReconnectTimer = null;
    node.lastMqttWarnAt = 0;
    node.lastWsWarnAt = 0;

    activeHubs.add(node);

    function warnThrottled(key, msg) {
      const now = Date.now();
      if (now - node[key] > 15000) {
        node[key] = now;
        node.warn(msg);
      }
    }

    node.register = function (deviceNode) {
      node.deviceNodes.add(deviceNode);
    };

    node.deregister = function (deviceNode) {
      node.deviceNodes.delete(deviceNode);
    };

    node.getDeviceStatus = function (deviceId) {
      const dev = registry.get(deviceId);
      if (!dev) return null;
      const rt = registry.runtime.get(deviceId);
      return {
        ...dev,
        online: registry.isOnline(deviceId, node.offlineTimeoutMs),
        lastSeen: rt && rt.lastSeen ? new Date(rt.lastSeen).toISOString() : null,
        lastState: rt ? rt.lastState || null : null,
      };
    };

    node.sendEvent = function (evt) {
      if (node.ws && node.ws.readyState === WebSocket.OPEN) {
        try {
          node.ws.send(JSON.stringify({ type: "event", ...evt }));
        } catch (err) {
          warnThrottled("lastWsWarnAt", `Erro ao enviar evento ao Muse Bridge: ${err.message}`);
        }
      }
    };

    node.sendCatalog = function () {
      if (node.ws && node.ws.readyState === WebSocket.OPEN) {
        const devices = registry.list();
        const tools = toolCatalog(devices);
        try {
          node.ws.send(JSON.stringify({ type: "catalog", devices, tools }));
        } catch (err) {
          warnThrottled("lastWsWarnAt", `Erro ao enviar catálogo ao Muse Bridge: ${err.message}`);
        }
      }
    };

    node.syncSubscriptions = function () {
      if (!node.mqttClient || !node.mqttClient.connected) return;
      const desired = new Set();
      for (const dev of registry.list()) {
        if (dev.enabled && dev.stateTopic) {
          desired.add(dev.stateTopic);
        }
      }
      for (const topic of node.subscribedTopics) {
        if (!desired.has(topic)) {
          node.mqttClient.unsubscribe(topic);
          node.subscribedTopics.delete(topic);
        }
      }
      for (const topic of desired) {
        if (!node.subscribedTopics.has(topic)) {
          node.mqttClient.subscribe(topic, { qos: 0 }, (err) => {
            if (err) {
              warnThrottled("lastMqttWarnAt", `Falha ao assinar tópico ${topic}: ${err.message}`);
            }
          });
          node.subscribedTopics.add(topic);
        }
      }
    };

    node.command = function (deviceId, action, value, options = {}) {
      const dev = registry.get(deviceId);
      if (!dev) {
        return { ok: false, message: `Dispositivo '${deviceId}' não cadastrado.` };
      }
      if (!dev.enabled) {
        return { ok: false, message: `Dispositivo '${dev.name}' está desabilitado.` };
      }
      if (dev.requireConfirmation && !options.confirmed) {
        return {
          ok: false,
          needsConfirmation: true,
          message: `Confirmação necessária para acionar ${dev.name}.`,
        };
      }

      let cmd;
      try {
        cmd = buildCommand(dev, action, value);
      } catch (err) {
        return { ok: false, message: err.message };
      }

      if (!node.mqttClient || !node.mqttClient.connected) {
        return { ok: false, message: "Broker MQTT desconectado no momento." };
      }

      node.mqttClient.publish(cmd.topic, JSON.stringify(cmd.payload), { qos: 1 }, (err) => {
        if (err) {
          node.warn(`Erro ao publicar comando MQTT em ${cmd.topic}: ${err.message}`);
        }
      });

      const record = {
        deviceId: dev.id,
        deviceName: dev.name,
        action: String(action || "set"),
        value: value !== undefined ? value : cmd.payload.state,
        source: options.source || "flow",
        ts: new Date().toISOString(),
      };

      for (const devNode of node.deviceNodes) {
        if (devNode.deviceId === dev.id && typeof devNode.onCommand === "function") {
          devNode.onCommand(record);
        }
      }

      return {
        ok: true,
        message: `Comando '${record.action}' enviado para ${dev.name}.`,
        record,
      };
    };

    function handleIncomingMqtt(topic, payloadBuf) {
      const devices = registry.findByTopic(topic);
      if (devices.length === 0) return;

      const rawText = payloadBuf.toString("utf8");
      let parsed = rawText;
      try {
        parsed = JSON.parse(rawText);
      } catch (_e) {
        // Mantém texto bruto quando o payload não for JSON
      }

      for (const dev of devices) {
        const semantic = toSemantic(dev, parsed);
        const wasOnline = node.onlineStates.get(dev.id) === true;
        registry.markSeen(dev.id, semantic);
        node.onlineStates.set(dev.id, true);

        if (!wasOnline) {
          node.sendEvent({
            kind: "status",
            deviceId: dev.id,
            online: true,
            text: `${dev.name} ficou online`,
          });
        }

        for (const devNode of node.deviceNodes) {
          if (devNode.deviceId === dev.id && typeof devNode.onTelemetry === "function") {
            devNode.onTelemetry(semantic, parsed);
          }
        }
      }

      publishDeviceList();
    }

    node.mqttClient = mqtt.connect(node.brokerUrl, {
      reconnectPeriod: 5000,
      connectTimeout: 5000,
    });

    node.mqttClient.on("connect", () => {
      node.log(`Conectado ao broker MQTT (${node.brokerUrl})`);
      node.subscribedTopics.clear();
      node.syncSubscriptions();
    });

    node.mqttClient.on("message", handleIncomingMqtt);

    node.mqttClient.on("error", (err) => {
      warnThrottled("lastMqttWarnAt", `MQTT (${node.brokerUrl}): ${err.message}`);
    });

    function connectBridge() {
      if (node.closing || !node.bridgeUrl) return;
      try {
        const ws = new WebSocket(node.bridgeUrl);
        node.ws = ws;

        ws.on("open", () => {
          node.log(`Conectado ao Muse SDK Bridge (${node.bridgeUrl})`);
          node.sendCatalog();
        });

        ws.on("message", (data) => {
          let msg;
          try {
            msg = JSON.parse(data.toString("utf8"));
          } catch (_e) {
            return;
          }

          if (msg.type === "command") {
            const res = node.command(msg.deviceId, msg.action, msg.value, {
              confirmed: Boolean(msg.confirmed),
              source: "muse",
            });
            ws.send(
              JSON.stringify({
                type: "command_result",
                id: msg.id,
                ok: res.ok,
                message: res.message,
                needsConfirmation: Boolean(res.needsConfirmation),
              })
            );
          } else if (msg.type === "read") {
            const status = node.getDeviceStatus(msg.deviceId);
            if (!status) {
              ws.send(
                JSON.stringify({
                  type: "command_result",
                  id: msg.id,
                  ok: false,
                  message: `Dispositivo '${msg.deviceId}' não encontrado.`,
                })
              );
            } else {
              const text = status.lastState
                ? status.lastState.text
                : `${status.name}: sem leituras recentes`;
              ws.send(
                JSON.stringify({
                  type: "command_result",
                  id: msg.id,
                  ok: true,
                  online: status.online,
                  state: status.lastState,
                  message: text,
                })
              );
            }
          }
        });

        ws.on("error", (err) => {
          warnThrottled("lastWsWarnAt", `Muse Bridge (${node.bridgeUrl}): ${err.message}`);
        });

        ws.on("close", () => {
          if (node.ws === ws) node.ws = null;
          if (!node.closing) {
            clearTimeout(node.wsReconnectTimer);
            node.wsReconnectTimer = setTimeout(connectBridge, 5000);
          }
        });
      } catch (err) {
        warnThrottled("lastWsWarnAt", `Falha ao abrir WebSocket (${node.bridgeUrl}): ${err.message}`);
        clearTimeout(node.wsReconnectTimer);
        node.wsReconnectTimer = setTimeout(connectBridge, 5000);
      }
    }

    connectBridge();

    const onRegistryChange = () => {
      node.syncSubscriptions();
      node.sendCatalog();
    };
    registry.on("change", onRegistryChange);

    node.statusTimer = setInterval(() => {
      let changed = false;
      for (const dev of registry.list()) {
        const nowOnline = registry.isOnline(dev.id, node.offlineTimeoutMs);
        const prevOnline = node.onlineStates.get(dev.id);
        if (prevOnline === true && !nowOnline) {
          node.onlineStates.set(dev.id, false);
          changed = true;
          node.sendEvent({
            kind: "status",
            deviceId: dev.id,
            online: false,
            text: `${dev.name} ficou offline`,
          });
          for (const devNode of node.deviceNodes) {
            if (devNode.deviceId === dev.id && typeof devNode.onOffline === "function") {
              devNode.onOffline();
            }
          }
        }
      }
      if (changed) {
        publishDeviceList();
      }
    }, 5000);

    node.on("close", (done) => {
      node.closing = true;
      activeHubs.delete(node);
      registry.off("change", onRegistryChange);
      clearInterval(node.statusTimer);
      clearTimeout(node.wsReconnectTimer);
      if (node.ws) {
        try {
          node.ws.close();
        } catch (_e) {
          // ignora erro de fechamento
        }
        node.ws = null;
      }
      if (node.mqttClient) {
        node.mqttClient.end(true, () => done());
      } else {
        done();
      }
    });
  }

  RED.nodes.registerType("muse-hub-config", MuseHubConfigNode);
};
