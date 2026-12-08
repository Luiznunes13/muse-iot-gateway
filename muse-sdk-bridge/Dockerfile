FROM debian:bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-pip python3-dbus python3-gi gir1.2-glib-2.0 git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -s /bin/sh muse

WORKDIR /app
COPY requirements.txt .
RUN pip3 install --break-system-packages --no-cache-dir -r requirements.txt

COPY main.py tool_exec.py ./
RUN chmod +x /app/tool_exec.py

EXPOSE 8765
CMD ["python3", "-u", "main.py"]
