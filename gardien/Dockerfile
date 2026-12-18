# Gardien SparksLyse : pair fixe, relais et sauvegarde du run.
# Construire depuis la racine du dépôt :
#   docker build -f gardien/Dockerfile -t sparkslyse-gardien .
FROM python:3.11-slim

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv

WORKDIR /app
COPY worker/ worker/
COPY run.toml run.toml

# Le gardien n'entraîne pas : PyTorch CPU suffit.
RUN uv pip install --system --torch-backend cpu ./worker \
 && rm -rf /root/.cache

VOLUME /data
EXPOSE 31337/tcp 31337/udp 8080/tcp

ENTRYPOINT ["sparkslyse-gardien", "--config", "/app/run.toml", "--data-dir", "/data", "--port", "31337"]
