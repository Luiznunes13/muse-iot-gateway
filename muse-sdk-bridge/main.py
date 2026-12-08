"""Daemon ponte entre o Node-RED (IPC WebSocket) e o Meta Muse Linux Device SDK."""

import asyncio
from collections import deque
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import unicodedata
import uuid

STOPWORDS = {
    "a", "o", "as", "os", "de", "da", "do", "das", "dos", "e", "em", "na", "no",
    "nas", "nos", "para", "pra", "um", "uma", "por", "qual", "quanto", "esta",
    "ligar", "ligue", "liga", "ativar", "ative", "on",
    "desligar", "desligue", "desliga", "desativar", "desative", "off",
    "ler", "leia", "status", "estado",
}


def normalize(text: str) -> str:
    """Normaliza texto para minúsculas sem acentos."""
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped.lower()).strip()


def _tokenize(text: str) -> set[str]:
    tokens = set(re.findall(r"[a-z0-9]+", normalize(text)))
    return {t for t in tokens if len(t) >= 2 and t not in STOPWORDS}


def parse_intent(text: str, devices: list[dict]) -> dict | None:
    """Interpreta intenção simples em português/inglês para um dispositivo cadastrado."""
    norm = normalize(text)
    if not norm or not devices:
        return None

    # Verifica negação/desligar antes de ligar para evitar falso positivo em 'desligar'
    if re.search(r"\b(deslig\w*|desativ\w*|off)\b", norm):
        action = "off"
    elif re.search(r"\b(lig\w*|ativ\w*|acion\w*|on)\b", norm):
        action = "on"
    elif re.search(r"\b(ler|leia|qual|status|estado|quanto)\b", norm):
        action = "read"
    else:
        return None

    query_tokens = _tokenize(norm)
    if not query_tokens:
        return None

    best_device = None
    best_score = 0
    for dev in devices:
        dev_text = " ".join(
            [
                str(dev.get("id", "")),
                str(dev.get("name", "")),
                str(dev.get("location", "")),
            ]
        )
        dev_tokens = _tokenize(dev_text)
        score = len(query_tokens & dev_tokens)
        if score > best_score:
            best_score = score
            best_device = dev

    if best_score < 1 or not best_device:
        return None

    return {"deviceId": best_device["id"], "action": action}


def write_dropin_commands(
    commands_dir: Path,
    python_bin: str = sys.executable,
    script_path: str = "/app/tool_exec.py",
) -> list[str]:
    """Grava os comandos drop-in (commands.d) para o Meta Muse Linux Device SDK."""
    commands_dir.mkdir(parents=True, exist_ok=True)
    specs = {
        "iot.list_devices.json": {
            "description": "Lista dispositivos IoT cadastrados no gateway local (Node-RED/Muse) e seus estados atuais.",
            "exec": [python_bin, script_path, "list_devices"],
            "required": {},
            "optional": {},
            "timeout_ms": 10000,
        },
        "iot.read_device.json": {
            "description": "Le a telemetria atual de um dispositivo IoT pelo device_id (ex: int410-01).",
            "exec": [python_bin, script_path, "read_device"],
            "required": {
                "device_id": {"type": "string", "description": "ID do dispositivo no catalogo (ex: int410-01)."},
            },
            "optional": {},
            "timeout_ms": 10000,
        },
        "iot.control_device.json": {
            "description": "Envia comando (on, off, set) para um dispositivo IoT atuavel pelo device_id.",
            "exec": [python_bin, script_path, "control_device"],
            "required": {
                "device_id": {"type": "string", "description": "ID do dispositivo no catalogo."},
                "action": {"type": "string", "description": "Acao desejada: on, off ou set."},
            },
            "optional": {
                "value": {"type": "string", "description": "Valor opcional para acao set."},
                "confirmed": {"type": "boolean", "description": "Confirmacao explicita quando exigida pelo dispositivo."},
            },
            "timeout_ms": 10000,
        },
        "iot.intent.json": {
            "description": "Interpreta e executa um comando ou pergunta em linguagem natural sobre os dispositivos IoT locais.",
            "exec": [python_bin, script_path, "intent"],
            "required": {
                "text": {"type": "string", "description": "Pergunta ou comando em portugues/ingles sobre um dispositivo."},
            },
            "optional": {
                "confirmed": {"type": "boolean", "description": "Confirmacao explicita para acoes que alteram estado."},
            },
            "timeout_ms": 10000,
        },
        "iot.register_device.json": {
            "description": "Cadastra ou atualiza um dispositivo IoT (sensor ou atuador MQTT/LoRaWAN) no gateway Node-RED/Muse.",
            "exec": [python_bin, script_path, "register_device"],
            "required": {
                "id": {"type": "string", "description": "Identificador unico slug (ex: rele-bomba-01)."},
                "name": {"type": "string", "description": "Nome amigavel do dispositivo."},
                "state_topic": {"type": "string", "description": "Topico MQTT de telemetria/estado do dispositivo."},
            },
            "optional": {
                "location": {"type": "string", "description": "Localizacao fisica (ex: Casa de maquinas)."},
                "type": {"type": "string", "description": "Tipo semantico: relay, pulse_meter, sensor ou generic."},
                "protocol": {"type": "string", "description": "Protocolo de origem: mqtt ou lorawan."},
                "unit": {"type": "string", "description": "Unidade de medida (ex: pulsos, L/min, C)."},
                "access": {"type": "string", "description": "Modo de acesso: read, write ou readwrite."},
                "command_topic": {"type": "string", "description": "Topico MQTT para comandos (obrigatorio para write/readwrite)."},
                "value_path": {"type": "string", "description": "Caminho JSON do valor (ex: channels.ch5 ou flow)."},
                "require_confirmation": {"type": "boolean", "description": "Exigir confirmacao humana antes de atuar."},
            },
            "timeout_ms": 10000,
        },
        "iot.remove_device.json": {
            "description": "Remove um dispositivo IoT cadastrado do registro do gateway Node-RED/Muse.",
            "exec": [python_bin, script_path, "remove_device"],
            "required": {
                "device_id": {"type": "string", "description": "ID do dispositivo a remover."},
            },
            "optional": {},
            "timeout_ms": 10000,
        },
        "iot.read_history.json": {
            "description": "Le o historico do sensor INT410 (banco.csv) e as regras de vazamento (regras.json), agregado por hora ou amostras brutas.",
            "exec": [python_bin, script_path, "read_history"],
            "required": {},
            "optional": {
                "channel": {"type": "string", "description": "Canal de ch1 a ch9 (padrao: ch5)."},
                "mode": {"type": "string", "description": "hourly (agregado hora a hora, padrao) ou raw (ultimas amostras)."},
                "hours": {"type": "integer", "description": "Quantidade de horas recentes no modo hourly (padrao: 48, max: 720)."},
                "limit": {"type": "integer", "description": "Quantidade de linhas recentes no modo raw (padrao: 50, max: 300)."},
            },
            "timeout_ms": 15000,
        },
    }
    written = []
    for filename, payload in specs.items():
        target = commands_dir / filename
        target.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(filename)
    return written


class SdkAdapter:
    """Encapsula o Meta Muse Linux Device SDK (musegadget) com fallback para mock."""

    def __init__(
        self,
        token: str,
        on_tool_call=None,
        state_dir: str | Path | None = None,
        commands_dir: str | Path | None = None,
        socket_path: str | Path | None = None,
    ):
        self.token = token
        self.on_tool_call = on_tool_call
        self.state_dir = Path(state_dir or os.getenv("MUSEGADGET_STATE_DIR") or "/data/musegadget")
        self.commands_dir = Path(
            commands_dir or os.getenv("MUSEGADGET_COMMANDS_DIR") or (self.state_dir / "commands.d")
        )
        self.socket_path = Path(socket_path or os.getenv("MUSEGADGET_SOCKET") or "/tmp/musegadget.sock")
        self.active = False
        self._proc: subprocess.Popen | None = None

    def is_paired(self) -> bool:
        return (self.state_dir / "pairing.json").exists()

    def _child_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["MUSEGADGET_SDK_TOKEN"] = self.token
        env["MUSEGADGET_STATE_DIR"] = str(self.state_dir)
        env["MUSEGADGET_COMMANDS_DIR"] = str(self.commands_dir)
        env["MUSEGADGET_SOCKET"] = str(self.socket_path)
        return env

    def start(self) -> bool:
        if not self.token:
            return False
        try:
            from musegadget import config as mg_config  # type: ignore
            from musegadget import identity as mg_identity  # type: ignore
        except Exception as exc:
            print(f"[bridge] Falha ao importar musegadget ({type(exc).__name__}); usando modo mock.")
            self.active = False
            return False

        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)

        os.environ["MUSEGADGET_SDK_TOKEN"] = self.token
        os.environ["MUSEGADGET_STATE_DIR"] = str(self.state_dir)
        os.environ["MUSEGADGET_COMMANDS_DIR"] = str(self.commands_dir)
        os.environ["MUSEGADGET_SOCKET"] = str(self.socket_path)

        try:
            mg_config.sdk_token()
            token_file = self.state_dir / "sdk_token"
            token_file.write_text(self.token + "\n", encoding="utf-8")
            try:
                os.chmod(token_file, 0o600)
            except OSError:
                pass
            ident = mg_identity.load_or_create()
        except ValueError:
            print("[bridge] MUSE_SDK_TOKEN invalido para musegadget; usando modo mock.")
            self.active = False
            return False
        except Exception as exc:
            print(f"[bridge] Erro ao inicializar identidade musegadget ({type(exc).__name__}); usando modo mock.")
            self.active = False
            return False

        cmds = write_dropin_commands(self.commands_dir)
        cmd = [sys.executable, "-m", "musegadget", "run"]
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            cmd.extend(["--run-as", os.getenv("MUSEGADGET_RUN_AS", "muse")])

        try:
            self._proc = subprocess.Popen(cmd, env=self._child_env())
            time.sleep(0.3)
            if self._proc.poll() is not None:
                print(f"[bridge] Daemon musegadget encerrou cedo (codigo={self._proc.returncode}); usando modo mock.")
                self._proc = None
                self.active = False
                return False
        except Exception as exc:
            print(f"[bridge] Falha ao iniciar daemon musegadget ({type(exc).__name__}); usando modo mock.")
            self._proc = None
            self.active = False
            return False

        self.active = True
        print(
            f"[bridge] SdkAdapter ativo (node_id={ident.node_id}, pareado={self.is_paired()}, "
            f"comandos={len(cmds)})."
        )
        return True

    def stop(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        self._proc = None
        self.active = False

    def update_catalog(self, tools: list[dict]) -> None:
        # Os comandos iot.* ja ficam expostos em commands.d via tool_exec.py
        return None

    def send_event(self, evt: dict) -> None:
        text = str(evt.get("text") or "").strip()
        print(f"[bridge:sdk] Evento ({evt.get('kind')}): {text}")
        session_id = os.getenv("MUSE_SESSION_ID", "").strip()
        if not (self.active and self.is_paired() and session_id and text):
            return
        try:
            proc = subprocess.Popen(
                [sys.executable, "-m", "musegadget", "send-user-msg", "--session-id", session_id, "-"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=self._child_env(),
            )
            if proc.stdin:
                proc.stdin.write(text.encode("utf-8"))
                proc.stdin.close()
        except Exception as exc:
            print(f"[bridge] Erro ao encaminhar evento ao musegadget: {type(exc).__name__}")


class BridgeState:
    def __init__(self, mode: str, sdk: SdkAdapter):
        self.mode = mode
        self.sdk = sdk
        self.ws = None
        self.catalog = {"devices": [], "tools": []}
        self.events: deque[dict] = deque(maxlen=100)
        self.pending: dict[str, asyncio.Future] = {}

    async def dispatch_to_nodered(self, payload: dict, timeout: float = 5.0) -> tuple[int, dict]:
        if self.ws is None or self.ws.closed:
            return 503, {"ok": False, "error": "Node-RED desconectado do bridge."}

        req_id = str(uuid.uuid4())
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self.pending[req_id] = fut

        message = {**payload, "id": req_id}
        try:
            await self.ws.send_json(message)
            result = await asyncio.wait_for(fut, timeout=timeout)
            return 200, result
        except asyncio.TimeoutError:
            return 504, {"ok": False, "error": "Tempo esgotado aguardando resposta do Node-RED."}
        finally:
            self.pending.pop(req_id, None)


def resolve_mode(requested_mode: str, token: str, sdk: SdkAdapter) -> str:
    req = (requested_mode or "auto").strip().lower()
    if req == "mock":
        return "mock"
    if req in ("auto", "sdk"):
        if token and sdk.start():
            return "sdk"
        if req == "sdk":
            print("[bridge] BRIDGE_MODE=sdk solicitado, mas indisponível; operando em modo mock.")
    return "mock"


def create_app(state: BridgeState):
    from aiohttp import WSMsgType, web

    async def ws_handler(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        if state.ws is not None and not state.ws.closed:
            await state.ws.close(message=b"Substituido por nova conexao")
        state.ws = ws
        print("[bridge] Node-RED conectado via WebSocket IPC.")

        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except json.JSONDecodeError:
                    continue

                msg_type = data.get("type")
                if msg_type == "catalog":
                    state.catalog = {
                        "devices": data.get("devices", []),
                        "tools": data.get("tools", []),
                    }
                    state.sdk.update_catalog(state.catalog["tools"])
                    print(
                        f"[bridge] Catálogo atualizado: {len(state.catalog['devices'])} dispositivos, "
                        f"{len(state.catalog['tools'])} ferramentas."
                    )
                elif msg_type == "command_result":
                    req_id = data.get("id")
                    fut = state.pending.get(req_id)
                    if fut and not fut.done():
                        fut.set_result(data)
                elif msg_type == "event":
                    record = {**data, "receivedAt": datetime.now(timezone.utc).isoformat()}
                    state.events.append(record)
                    if state.mode == "sdk":
                        state.sdk.send_event(record)
                    else:
                        print(f"[bridge:mock] Evento recebido: {record.get('kind')} -> {record.get('text')}")
        finally:
            if state.ws is ws:
                state.ws = None
            print("[bridge] Node-RED desconectado do WebSocket IPC.")

        return ws

    async def health_handler(_request):
        return web.json_response(
            {
                "mode": state.mode,
                "paired": state.sdk.is_paired(),
                "nodeRedConnected": state.ws is not None and not state.ws.closed,
                "devices": len(state.catalog["devices"]),
            }
        )

    async def catalog_handler(_request):
        return web.json_response(state.catalog)

    async def events_handler(_request):
        return web.json_response(list(state.events))

    async def intent_handler(request):
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "JSON inválido."}, status=400)

        text = str(body.get("text", "")).strip()
        confirmed = bool(body.get("confirmed", False))
        parsed = parse_intent(text, state.catalog["devices"])
        if not parsed:
            return web.json_response(
                {
                    "ok": False,
                    "error": "Não foi possível identificar dispositivo e ação na frase informada.",
                },
                status=400,
            )

        if parsed["action"] == "read":
            status, result = await state.dispatch_to_nodered(
                {"type": "read", "deviceId": parsed["deviceId"]}
            )
        else:
            status, result = await state.dispatch_to_nodered(
                {
                    "type": "command",
                    "deviceId": parsed["deviceId"],
                    "action": parsed["action"],
                    "confirmed": confirmed,
                }
            )
        return web.json_response({"intent": parsed, **result}, status=status)

    async def command_handler(request):
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "JSON inválido."}, status=400)

        device_id = str(body.get("deviceId", "")).strip()
        action = str(body.get("action", "set")).strip()
        if not device_id:
            return web.json_response({"ok": False, "error": "deviceId é obrigatório."}, status=400)

        if action == "read":
            status, result = await state.dispatch_to_nodered(
                {"type": "read", "deviceId": device_id}
            )
        else:
            status, result = await state.dispatch_to_nodered(
                {
                    "type": "command",
                    "deviceId": device_id,
                    "action": action,
                    "value": body.get("value"),
                    "confirmed": bool(body.get("confirmed", False)),
                }
            )
        return web.json_response(result, status=status)

    async def on_cleanup(_app):
        state.sdk.stop()

    app = web.Application()
    app.on_cleanup.append(on_cleanup)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/health", health_handler)
    app.router.add_get("/catalog", catalog_handler)
    app.router.add_get("/events", events_handler)
    app.router.add_post("/intent", intent_handler)
    app.router.add_post("/command", command_handler)
    return app


def run() -> None:
    from aiohttp import web

    port = int(os.getenv("BRIDGE_PORT", "8765"))
    token = os.getenv("MUSE_SDK_TOKEN", "").strip()
    requested_mode = os.getenv("BRIDGE_MODE", "auto")

    sdk = SdkAdapter(token=token, on_tool_call=None)
    mode = resolve_mode(requested_mode, token, sdk)
    state = BridgeState(mode=mode, sdk=sdk)
    print(f"[bridge] Iniciando servidor IPC na porta {port} (modo={mode}).")

    app = create_app(state)
    web.run_app(app, host="0.0.0.0", port=port, print=None)


if __name__ == "__main__":
    run()
