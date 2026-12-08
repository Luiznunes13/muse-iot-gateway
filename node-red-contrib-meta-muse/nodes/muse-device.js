module.exports = function (RED) {
  function MuseDeviceNode(config) {
    RED.nodes.createNode(this, config);
    const node = this;

    node.hub = RED.nodes.getNode(config.hub);
    node.deviceId = (config.device || "").trim();

    if (!node.hub || !node.deviceId) {
      node.status({ fill: "red", shape: "ring", text: "não configurado" });
      return;
    }

    node.onTelemetry = function (semantic, rawPayload) {
      node.status({ fill: "green", shape: "dot", text: `online: ${semantic.text}` });
      node.send({
        topic: "telemetry",
        payload: semantic,
        raw: rawPayload,
      });
    };

    node.onCommand = function (record) {
      node.send({
        topic: "command",
        payload: record,
      });
    };

    node.onOffline = function () {
      node.status({ fill: "red", shape: "ring", text: "offline" });
    };

    node.hub.register(node);

    const initial = node.hub.getDeviceStatus(node.deviceId);
    if (initial && initial.online && initial.lastState) {
      node.status({ fill: "green", shape: "dot", text: `online: ${initial.lastState.text}` });
    } else if (initial) {
      node.status({ fill: "grey", shape: "ring", text: "aguardando telemetria" });
    } else {
      node.status({ fill: "yellow", shape: "ring", text: "dispositivo ausente no registro" });
    }

    node.on("input", function (msg, _send, done) {
      if (typeof msg.alarm === "string" && msg.alarm.trim()) {
        node.hub.sendEvent({
          kind: "alarm",
          deviceId: node.deviceId,
          text: msg.alarm.trim(),
        });
        done();
        return;
      }

      let action = "set";
      let value = msg.payload;

      if (msg.payload === true || msg.payload === "on") {
        action = "on";
        value = "on";
      } else if (msg.payload === false || msg.payload === "off") {
        action = "off";
        value = "off";
      } else if (msg.payload && typeof msg.payload === "object") {
        action = msg.payload.action || "set";
        value = msg.payload.value;
      }

      const res = node.hub.command(node.deviceId, action, value, {
        confirmed: true,
        source: "flow",
      });

      if (!res.ok) {
        done(new Error(res.message));
        return;
      }
      done();
    });

    node.on("close", function () {
      if (node.hub) {
        node.hub.deregister(node);
      }
    });
  }

  RED.nodes.registerType("muse-device", MuseDeviceNode);
};
