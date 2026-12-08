FROM nodered/node-red:4.0

COPY --chown=node-red:node-red node-red-contrib-meta-muse /tmp/node-red-contrib-meta-muse
RUN npm install --no-fund --no-update-notifier --install-links @flowfuse/node-red-dashboard /tmp/node-red-contrib-meta-muse

COPY --chown=node-red:node-red node-red/flows.json /data/flows.json
