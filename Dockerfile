# Imagem com Node 20 (para a CLI do Claude) + Python 3 (para o servidor) + git.
FROM node:20-bookworm-slim

# Dependências de sistema: git (clona os repos openfootball) e Python 3.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git python3 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# CLI do Claude Code — autentica via CLAUDE_CODE_OAUTH_TOKEN (assinatura).
RUN npm install -g @anthropic-ai/claude-code

WORKDIR /app
COPY . .

ENV PYTHONUNBUFFERED=1

# O servidor lê a porta de $PORT (injetada pelo Railway) e roda a sincronização
# dos repositórios em uma thread de fundo ao iniciar.
CMD ["python3", "copa2026_server.py"]
