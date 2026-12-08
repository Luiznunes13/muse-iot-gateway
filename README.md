# Gateway Agêntico Local IoT (Meta Muse + Node-RED)

MVP local de um gateway IoT desacoplado que integra o **Meta Muse (Muse Gadgets / Linux Device SDK)** a um pacote customizado no **Node-RED** (`node-red-contrib-meta-muse`), permitindo descobrir, cadastrar, monitorar e acionar dispositivos MQTT e LoRaWAN (ChirpStack) por painel visual (FlowFuse Dashboard 2.0) e linguagem natural.

---

## Arquitetura (4 Camadas Desacopladas)

```mermaid
flowchart LR
  subgraph Campo["1. Campo & Mensageria"]
    SIM["Simuladores Python<br/>(Medidor LoRaWAN + Relé MQTT)"]
    CS["ChirpStack / WisGate / ESP32<br/>(Opcional)"]
    MQTT["Eclipse Mosquitto<br/>:1883"]
    SIM --> MQTT
    CS --> MQTT
  end

  subgraph Orquestracao["2. Orquestração & Nó Customizado"]
    HUB["muse-hub-config<br/>(Registro JSON + Tradução Semântica)"]
    DEV["muse-device<br/>(Telemetria / Comandos / Alarmes)"]
    SB["Sidebar Plugin<br/>(Cadastro & Catálogo)"]
    HUB --- DEV
    HUB --- SB
  end

  subgraph Agente["3. Camada Agêntica"]
    BR["muse-sdk-bridge<br/>(:8765 WS/HTTP)"]
    SDK["Meta Muse Linux SDK<br/>(ou modo Mock local)"]
    BR --- SDK
  end

  subgraph Painel["4. Observabilidade"]
    DASH["FlowFuse Dashboard 2.0<br/>(:1880/dashboard)"]
  end

  MQTT <-->|"MQTT"| HUB
  HUB <-->|"WebSocket IPC (/ws)"| BR
  DEV --> DASH
  DASH --> DEV
```

---

## Pré-requisitos

- **Docker** e **Docker Compose v2** (`docker compose`)
- **Portas livres locais:** `1883` (Mosquitto, apenas no modo standalone), `1880` (Node-RED), `8765` (Muse SDK Bridge)
- *(Opcional, apenas para modo SDK real)* Token gerado em `gadgets.muse.ai` e adaptador Bluetooth LE (BLE) em host Linux

---

## Subindo o MVP (2 Modos de Implantação)

### 1. Copie as variáveis de ambiente
```bash
cp .env.example .env
```
Por padrão (`BRIDGE_MODE=auto` e `MUSE_SDK_TOKEN=` vazio), a ponte agêntica inicia em **modo mock**, permitindo validar toda a arquitetura sem hardware BLE ou token da Meta.

### 2. Escolha o modo de execução

#### Modo A — Standalone (PC, Raspberry Pi limpo, NVIDIA Jetson, Arduino VENTUNO Q)
Sobe o broker `mosquitto`, `simulators`, `node-red` e `muse-sdk-bridge`:
```bash
docker compose up -d --build
```

#### Modo B — Integrado a um ChirpStack v4 já existente no host (ex.: RAK Pi OS / CM4)
Quando a placa já roda `chirpstack-v4` com o broker `mosquitto` na porta `1883` e rede Docker `chirpstack-v4_default`, use o arquivo dedicado que evita duplicar o Mosquitto e conecta os serviços diretamente à rede do ChirpStack:
```bash
docker compose -f docker-compose.chirpstack.yml up -d --build
```

### 3. Acesse as interfaces
- **Editor Node-RED:** `http://<IP_DA_PLACA>:1880`
- **Painel Operacional (Dashboard 2.0):** `http://<IP_DA_PLACA>:1880/dashboard`
- **Healthcheck da Ponte Agêntica:** `http://<IP_DA_PLACA>:8765/health`

> Dica: ao transferir arquivos via `scp` a partir do Windows, garanta permissões de leitura para containers non-root (`chmod -R a+rX ~/muse-iot-gateway`). O [node-red/Dockerfile](node-red/Dockerfile) já utiliza `COPY --chown=node-red:node-red` para evitar erro `EACCES` durante o `npm install`.

---

## Usando a Sidebar no Editor Node-RED

1. Abra `http://<IP_DA_PLACA>:1880` e clique na aba lateral **Muse** (ícone de microchip).
2. Os dois dispositivos simulados já iniciam pré-cadastrados em `muse-registry.json`:
   - `medidor-pulso-01` — **Medidor de Vazão** (LoRaWAN simulado, somente leitura, `L/min`)
   - `relay-01` — **Relé da Bomba** (MQTT, leitura/escrita, confirmação exigida)
3. Pela sidebar é possível:
   - Acompanhar o indicador **Online/Offline** e a última leitura semântica em tempo real;
   - Clicar em **Novo** ou **Editar** para cadastrar sensores e atuadores reais;
   - Testar atuação direta com os botões **Ligar** e **Desligar**;
   - Clicar em **Exportar catálogo** para inspecionar ou baixar (`catalogo-muse.json`) as ferramentas geradas dinamicamente para o agente.

---

## Testando Comandos em Linguagem Natural (`/intent`)

Sem confirmação (`relay-01` possui `requireConfirmation: true`):
```bash
curl -s -X POST http://localhost:8765/intent \
  -H "Content-Type: application/json" \
  -d '{"text":"ligar o relé da bomba"}'
```
Resposta esperada: `needsConfirmation: true` solicitando confirmação antes de acionar a bomba.

Com confirmação explícita:
```bash
curl -s -X POST http://localhost:8765/intent \
  -H "Content-Type: application/json" \
  -d '{"text":"ligar o relé da bomba","confirmed":true}'
```

Consultando leitura de telemetria:
```bash
curl -s -X POST http://localhost:8765/intent \
  -H "Content-Type: application/json" \
  -d '{"text":"qual a vazão da entrada de água"}'
```

---

## Contrato de Tópicos MQTT

| Dispositivo | Direção | Tópico | Payload |
|---|---|---|---|
| Medidor LoRaWAN | Uplink (leitura) | `application/<app_id>/device/<devEui>/event/up` | JSON padrão ChirpStack v4 (`object.flow_lpm`, `rxInfo[0].rssi`, `object.battery`) |
| Relé MQTT | Estado (leitura) | `gateway/devices/<id>/state` | `{"state": "on" \| "off"}` |
| Relé MQTT | Comando (escrita) | `gateway/devices/<id>/set` | `{"state": "on" \| "off"}` |

---

## Adicionando Dispositivos Reais (ChirpStack, Payload Binário & ESP32)

### Integração com ChirpStack (payload já decodificado em JSON)
1. No ChirpStack, configure a **MQTT Integration** apontando para o Mosquitto na porta `1883` com `json=true`.
2. Cadastre o dispositivo na aba lateral **Muse** usando:
   - **Protocolo:** `lorawan`
   - **Tópico estado:** `application/<applicationId>/device/<devEui>/event/up`
   - **Caminho valor:** `object.<campo_decodificado>` (ex.: `object.temperature`, `object.flow_lpm`)
   - **Tópico comando** *(se houver downlink)*: `application/<applicationId>/device/<devEui>/command/down`

### Sensores LoRaWAN com payload binário customizado (ex.: Albacore INT410 e Milesight VS135)
Quando o gateway externo (ex.: WisGateOS / ChirpStack sem codec JS) publica bytes brutos em `data` (Base64 ou hex) no tópico `application/<app>/device/<devEui>/rx`:
1. No Node-RED, conecte um nó `mqtt in` do broker externo → nó `function` decodificador → nó `mqtt out` publicando o JSON decodificado (com `retain: true`) em `gateway/devices/<id>/state` no Mosquitto local.
2. Cadastre o dispositivo na aba lateral **Muse** (ou via `POST /muse/devices` / ferramenta `iot.register_device`) apontando `stateTopic` para `gateway/devices/<id>/state` e `valuePath` para o campo desejado.
3. Arraste um nó `muse-device` ligado ao `ui-text` / `ui-chart` do Dashboard 2.0 para exibir e expor o sensor ao agente Muse.

**Dispositivos reais validados em campo (`WisGateOS 192.168.151.102`, AU915 Sub-banda 1, canais 0–7):**
- **Albacore INT410 (`int410-01`):** aplicação `Albacore`, leitura de pulsos de água em `channels.ch5`, histórico persistido em `/data/int410/banco.csv`, regras de vazamento em `/data/int410/regras.json` e alertas enviados via `msg.alarm` no `muse-device`.
- **Milesight VS135-915M (`vs135-01`):** contador de pessoas (`DevEUI 24e124767f436277`, aplicação `Albacore_2`, OTAA, Class C, fPort 85), com fluxo Node-RED e histórico `/data/vs135/banco.csv` implantados pela própria Muse no Cenário 2.

### Bridges Seriais / ESP32
Publique telemetria JSON no tópico `gateway/devices/<id>/state` e assine comandos em `gateway/devices/<id>/set` (ex.: `{"state":"on"}`). Depois cadastre o `<id>` na aba lateral **Muse** com protocolo `mqtt`.

---

## Comandos Agênticos (`commands.d`) e Modos do Meta Muse SDK

O `muse-sdk-bridge` registra 7 ferramentas `iot.*` compatíveis com o formato drop-in (`commands.d`) do `musegadget`:

| Comando | Ação |
|---|---|
| `iot.list_devices` | Lista dispositivos e ferramentas no catálogo local |
| `iot.read_device` | Lê a telemetria atual de um dispositivo pelo `device_id` |
| `iot.control_device` | Envia comando (`on`, `off`, `set`) com suporte a `confirmed` |
| `iot.intent` | Executa intenção em linguagem natural no gateway |
| `iot.register_device` | Cadastra/atualiza dispositivo MQTT ou LoRaWAN via `POST /muse/devices` |
| `iot.remove_device` | Remove dispositivo via `DELETE /muse/devices/<id>` |
| `iot.read_history` | Lê `/data/node-red/int410/banco.csv` (hora a hora ou bruto) e `regras.json` |

### Ativando o Meta Muse Linux Device SDK Real

1. Gere um token em `gadgets.muse.ai` e preencha `MUSE_SDK_TOKEN` no arquivo `.env` (nunca grave o token no `.env.example`).
2. Escolha o modelo de execução:
   - **Cenário 1 — Container Docker isolado (padrão em `docker-compose.chirpstack.yml`):**
     O [muse-sdk-bridge/Dockerfile](muse-sdk-bridge/Dockerfile) usa `debian:bookworm-slim` com `python3-dbus`, `python3-gi`, usuário dedicado `muse` (`/home/muse`), `network_mode: host`, `/var/run/dbus:/var/run/dbus` e `node-red-data:/data/node-red:ro`. Após subir os containers, abra o pareamento BLE com:
     ```bash
     docker exec -e MUSEGADGET_STATE_DIR=/data/musegadget muse-sdk-bridge musegadget pair --timeout 600
     ```
   - **Cenário 2 — Host nativo Linux (`systemd`) com acesso completo ao host:**
     Mantenha o container `muse-sdk-bridge` com `BRIDGE_MODE=mock` (apenas ponte IPC com o Node-RED) e instale o `musegadget` nativo via [scripts/install_host_musegadget.sh](scripts/install_host_musegadget.sh) (`sudo bash ~/muse-iot-gateway/install_host_musegadget.sh`), migrando o pareamento salvo para `/var/lib/musegadget` e rodando `musegadget.service` como usuário real do host (`--run-as rak`).
3. No aplicativo móvel **Muse** (celular ou tablet), ative **Settings > Devices > Developer Mode**, adicione o dispositivo `MuseGadgetXXXXXX` via Bluetooth e selecione **`Use current connection`** na etapa de Wi-Fi.

### Troubleshooting BLE & TLS (Raspberry Pi CM4 / Debian 11)

- **Reativar Bluetooth onboard em placas RAK:** se `/boot/config.txt` contiver `dtoverlay=disable-bt` (UART reservada para GPS) e você não for usar GPS, comente `dtoverlay=disable-bt`, adicione `dtparam=krnbt=on` ao `/boot/config.txt`, remova `console=serial0,115200` de `/boot/cmdline.txt`, habilite `hciuart` e `bluetooth` e reinicie a placa.
- **Erro `"Não foi possível se conectar"` no app Android na tela `Use current connection`:** o app Muse Android falha quando o BlueZ negocia `ATT MTU 517` acima de 512 bytes. Fixe `ExchangeMTU = 256` na seção `[GATT]` de `/etc/bluetooth/main.conf`, execute o `bluetoothd` com `--noplugin=battery` via drop-in systemd e reinicie o serviço `bluetooth`.
- **Erro `exit 78/CONFIG` por CAs aposentadas no Debian 11:** o `musegadget` recusa conectar se o sistema ainda confiar em raízes aposentadas pela Mozilla (`Comodo AAA Services root`, `emSign ECC Root CA - G3`). Desmarque essas entradas com `!` em `/etc/ca-certificates.conf` e execute `sudo update-ca-certificates`.

> **Nota:** o adaptador `SdkAdapter` em [muse-sdk-bridge/main.py](muse-sdk-bridge/main.py) faz fallback seguro para `modo=mock` caso o `MUSE_SDK_TOKEN` não esteja configurado.

---

## Migração e Replicação em ARM64 (Raspberry Pi, NVIDIA Jetson, Arduino VENTUNO Q)

Todas as imagens base usadas (`eclipse-mosquitto:2`, `debian:bookworm-slim` para o `muse-sdk-bridge`, `nodered/node-red:4.0`) possuem manifestos multi-arquitetura (`linux/amd64` e `linux/arm64`), e o pacote `node-red-contrib-meta-muse` usa persistência em JSON puro (sem dependências nativas C/C++).

### Checklist de campo para placas SBC (CM4 / Pi 5 / Jetson / VENTUNO Q)
- **Alimentação e refrigeração:** utilize fonte dedicada de **5 V / 3 A** (mínimo 15 W) e dissipador térmico durante o `docker compose build`. Portas USB de PC ou fontes fracas causam queda de tensão e reinícios durante o `npm install` ou extração de imagens. Em Raspberry Pi, valide após o build com:
  ```bash
  vcgencmd get_throttled   # esperado: throttled=0x0
  vcgencmd measure_temp
  ```
- **Primeiro build via Ethernet:** em placas sem antena Wi-Fi externa (como CM4 com conector U.FL), faça o pull/build inicial conectado via cabo Ethernet para evitar quedas de rede.
- **Raspberry Pi CM4 vs Pi 5 / Jetson / VENTUNO Q:** o SoC BCM2711 do CM4 não possui instruções ARMv8 AES por hardware; por isso servidores remotos de IDE compilados exigindo AES (ex.: Open SSH Host) falham com `SIGILL`. Opere a placa normalmente via SSH + Docker no host, que rodam nativamente em `aarch64`.

Para rodar diretamente em qualquer placa ARM64:
```bash
git clone <url-do-repo> && cd muse-iot-gateway
cp .env.example .env
docker compose up -d --build
```

Para cross-build opcional a partir de um PC x86_64:
```bash
docker buildx build --platform linux/arm64 -f node-red/Dockerfile -t muse-node-red:arm64 .
docker buildx build --platform linux/arm64 -t muse-sdk-bridge:arm64 ./muse-sdk-bridge
```

---

## Executando os Testes Locais

```bash
# Testes do pacote Node-RED (registro, semântica, comandos, catálogo)
cd node-red-contrib-meta-muse
npm install
npm test

# Testes da ponte agêntica (normalização e parser de intenções)
python -m unittest discover -s muse-sdk-bridge -v

# Testes dos simuladores virtuais
python -m unittest discover -s simulators -v
```
