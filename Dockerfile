ARG PYTHON_IMAGE=docker.io/library/python:3.14-slim-bookworm
FROM ${PYTHON_IMAGE} AS build
WORKDIR /opt/app
RUN python -m pip install --no-cache-dir uv==0.13.15
ENV UV_LINK_MODE=copy UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY src/agentos/ src/agentos/
RUN uv sync --locked --no-dev --no-editable

FROM ${PYTHON_IMAGE}
WORKDIR /opt/app
COPY --from=build /opt/app/.venv /opt/app/.venv
ENV PATH="/opt/app/.venv/bin:${PATH}" HOME=/tmp PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 AGENTOS_DEPLOYMENT_MODE=kubernetes
USER 10001:10001
ENTRYPOINT ["agentos"]
