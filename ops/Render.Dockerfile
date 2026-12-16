FROM ghcr.io/ggml-org/llama.cpp:server@sha256:d7bc6cb6d0c55b20fa7e61fc2dc1398190b89e8911b9cac146fe2aee7a9efcbe
RUN apt-get update && apt-get install -y --no-install-recommends redis-server libgomp1 curl && rm -rf /var/lib/apt/lists/*
ENTRYPOINT []
ENV LD_LIBRARY_PATH=/app
RUN /app/llama-server --version
RUN curl -fsSL --retry 2 --max-time 180 https://huggingface.co/bartowski/SmolLM2-135M-Instruct-GGUF/resolve/09816acd5d99df7be770d85ea30822623dab342c/SmolLM2-135M-Instruct-Q4_K_M.gguf -o /model.gguf && echo '2e8040ceae7815abe0dcb3540b9995eaa1fa0d2ca9e797d0a635ae4433c68c2d  /model.gguf' | sha256sum -c -
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /usr/local/bin/uv
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN uv sync --python /usr/bin/python3 --frozen --no-dev --no-install-project
COPY gateway gateway
COPY ops/demo.sh ops/supabase-ca.crt ./
USER 10001
CMD ["sh","demo.sh"]
