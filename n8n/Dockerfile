FROM n8nio/n8n:2.44.6

USER root
RUN mkdir -p /home/node/workflows && chown -R node:node /home/node/workflows
USER node

COPY --chown=node:node ./artifacts/*.json /home/node/workflows/
COPY --chown=node:node ./artifacts/logo-fluire.png /home/node/.n8n-files/

ENTRYPOINT ["sh", "-c", "n8n import:workflow --separate --input=/home/node/workflows || true; exec n8n start"]