# Agent-Core (Glazed vertical) image. Build context: ../agent-core/Core (git submodule) (see infra/docker-compose.yml).
FROM python:3.12-slim
WORKDIR /app/Core

# Layer 1 (cached): third-party dependencies only, read from pyproject.toml.
COPY pyproject.toml ./
RUN python - <<'PY' > /tmp/requirements.txt
import tomllib
print("\n".join(tomllib.load(open("pyproject.toml", "rb"))["project"]["dependencies"]))
PY
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# Layer 2: the code. Editable so the package finds profiles/, policy/ and skills/ next to src/.
COPY src ./src
COPY profiles ./profiles
COPY policy ./policy
COPY skills ./skills
COPY scripts ./scripts
RUN pip install --no-cache-dir --no-deps -e .

# The profile's `model:` line is the only source of truth for the provider, so the image pins it at build time
# instead of editing the submodule: Command Code is OpenAI-compatible, hence the litellm `openai/` prefix.
#
# Every profile in profiles/ must resolve, not only the glazed vertical: `serve` runs a preflight over the model
# of EVERY loaded profile and refuses to start when one has no credential. The four base-product profiles still
# name minimax/MiniMax-M3, so they are pinned to the same model, and the build fails if any MiniMax model is left.
RUN python scripts/set_glazed_model.py openai/deepseek/deepseek-v4.1-flash \
 && sed -i -E 's#^model:[[:space:]]*minimax/.*$#model: openai/deepseek/deepseek-v4.1-flash#' profiles/*.yaml \
 && ! grep -l '^model:[[:space:]]*minimax/' profiles/*.yaml

ENV AGENT_CORE_HTTP_HOST=0.0.0.0 AGENT_CORE_HTTP_PORT=8000
EXPOSE 8000
CMD ["python", "-m", "agent_core", "serve"]
