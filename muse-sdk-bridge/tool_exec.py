#!/usr/bin/env python3
"""Executor CLI para os comandos drop-in (commands.d) do Meta Muse SDK."""

from __future__ import annotations

import csv
from datetime import datetime
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request


def _read_nodered_text(local_path: Path, container_path: str) -> str | None:
    if local_path.exists():
        return local_path.read_text(encoding="utf-8", errors="replace")
    try:
        res = subprocess.run(
            ["docker", "exec", "muse-node-red", "cat", container_path],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        if res.returncode == 0 and res.stdout:
            return res.stdout
    except Exception:
        pass
    return None


def _parse_dt(raw: str) -> datetime | None:
    text = (raw or "").strip().replace(",", "")
    for fmt in ("%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def read_history(params: dict, data_dir: Path | None = None) -> dict:
    base_dir = Path(data_dir or os.environ.get("NODE_RED_DATA_DIR") or "/data/node-red")
    csv_path = base_dir / "int410" / "banco.csv"
    rules_path = base_dir / "int410" / "regras.json"

    channel = str(params.get("channel") or "ch5").strip().lower()
    if not channel.startswith("ch") or not channel[2:].isdigit():
        return {"ok": False, "error": f"Canal invalido: {channel}"}
    ch_col_name = channel.upper()

    mode = str(params.get("mode") or "hourly").strip().lower()
    hours = max(1, min(720, int(params.get("hours") or 48)))
    limit = max(1, min(300, int(params.get("limit") or 50)))

    rules = None
    rules_text = _read_nodered_text(rules_path, "/data/int410/regras.json")
    if rules_text:
        try:
            rules = json.loads(rules_text)
        except Exception:
            rules = None

    csv_text = _read_nodered_text(csv_path, "/data/int410/banco.csv")
    if csv_text is None:
        return {"ok": False, "error": f"Historico nao encontrado em {csv_path}"}

    rows_parsed: list[dict] = []
    reader = csv.reader(io.StringIO(csv_text))
    header = next(reader, None) or []
    try:
        ch_idx = header.index(ch_col_name)
    except ValueError:
        ch_idx = 9 + int(channel[2:])

    for row in reader:
        if len(row) <= ch_idx:
            continue
        dt = _parse_dt(row[0])
        if dt is None:
            continue
        try:
            count = int(float(row[ch_idx]))
        except ValueError:
            continue
        rows_parsed.append(
            {
                "timestamp": dt.strftime("%Y-%m-%d %H:%M:%S"),
                "hour": dt.strftime("%Y-%m-%d %H:00"),
                "fCnt": int(row[1]) if row[1].isdigit() else row[1],
                "rssi": float(row[3]) if len(row) > 3 else None,
                "snr": float(row[4]) if len(row) > 4 else None,
                "battery": row[5] if len(row) > 5 else None,
                "messageType": row[8] if len(row) > 8 else None,
                "fraud": row[9] if len(row) > 9 else None,
                "count": count,
            }
        )

    if not rows_parsed:
        return {"ok": True, "channel": channel, "totalRows": 0, "latest": None, "rules": rules, "hourly": []}

    latest = rows_parsed[-1]
    if mode == "raw":
        return {
            "ok": True,
            "channel": channel,
            "totalRows": len(rows_parsed),
            "latest": latest,
            "rules": rules,
            "rows": rows_parsed[-limit:],
        }

    buckets: dict[str, dict] = {}
    prev_count: int | None = None
    for item in rows_parsed:
        delta = (item["count"] - prev_count) if (prev_count is not None and item["count"] >= prev_count) else 0
        prev_count = item["count"]
        hk = item["hour"]
        b = buckets.get(hk)
        if b is None:
            buckets[hk] = {
                "hour": hk,
                "pulses": delta,
                "samples": 1,
                "startCount": item["count"],
                "endCount": item["count"],
            }
        else:
            b["pulses"] += delta
            b["samples"] += 1
            b["endCount"] = item["count"]

    hourly = list(buckets.values())[-hours:]
    return {
        "ok": True,
        "channel": channel,
        "totalRows": len(rows_parsed),
        "latest": latest,
        "rules": rules,
        "hourly": hourly,
    }


def _http_json(url: str, method: str = "GET", body: dict | None = None) -> tuple[int, str]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=8) as resp:
        return resp.status, resp.read().decode("utf-8")


def main() -> int:
    if len(sys.argv) < 2:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": (
                        "Uso: tool_exec.py <list_devices|read_device|control_device|"
                        "intent|register_device|remove_device|read_history>"
                    ),
                }
            )
        )
        return 1

    op = sys.argv[1]
    raw_stdin = sys.stdin.read().strip()
    params = json.loads(raw_stdin) if raw_stdin else {}

    if op == "read_history":
        try:
            result = read_history(params)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result.get("ok") else 1
        except Exception as exc:
            print(json.dumps({"ok": False, "error": str(exc)}))
            return 1

    bridge_port = os.environ.get("BRIDGE_PORT", "8765")
    nr_port = os.environ.get("NODE_RED_PORT", "1880")
    bridge_base = f"http://127.0.0.1:{bridge_port}"
    nr_base = f"http://127.0.0.1:{nr_port}"

    try:
        if op == "list_devices":
            _, text = _http_json(f"{bridge_base}/catalog", "GET")
        elif op == "read_device":
            _, text = _http_json(
                f"{bridge_base}/command",
                "POST",
                {"deviceId": params["device_id"], "action": "read"},
            )
        elif op == "control_device":
            _, text = _http_json(
                f"{bridge_base}/command",
                "POST",
                {
                    "deviceId": params["device_id"],
                    "action": params["action"],
                    "value": params.get("value"),
                    "confirmed": bool(params.get("confirmed", False)),
                },
            )
        elif op == "intent":
            _, text = _http_json(
                f"{bridge_base}/intent",
                "POST",
                {"text": params["text"], "confirmed": bool(params.get("confirmed", False))},
            )
        elif op == "register_device":
            access = str(params.get("access", "read")).strip().lower().replace("_", "").replace("-", "")
            payload = {
                "id": params["id"],
                "name": params["name"],
                "location": params.get("location", ""),
                "type": params.get("type", "sensor"),
                "protocol": params.get("protocol", "mqtt"),
                "unit": params.get("unit", ""),
                "access": access,
                "stateTopic": params["state_topic"],
                "commandTopic": params.get("command_topic", ""),
                "valuePath": params.get("value_path", ""),
                "requireConfirmation": bool(params.get("require_confirmation", False)),
                "enabled": True,
            }
            _, text = _http_json(f"{nr_base}/muse/devices", "POST", payload)
        elif op == "remove_device":
            dev_id = urllib.parse.quote(str(params["device_id"]), safe="")
            _, text = _http_json(f"{nr_base}/muse/devices/{dev_id}", "DELETE")
        else:
            print(json.dumps({"ok": False, "error": f"Operacao desconhecida: {op}"}))
            return 1

        print(text)
        return 0
    except urllib.error.HTTPError as exc:
        print(exc.read().decode("utf-8", errors="replace"))
        return 1
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
