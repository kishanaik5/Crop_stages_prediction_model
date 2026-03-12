# UPDATED: Changed to 3.13 because 'conflux' requires python >= 3.13 
FROM python:3.13-slim AS build

COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1

WORKDIR /src

# 1. Install SharedBackend requirements (Cached layer)
COPY SharedBackend/requirements.txt shared_requirements.txt
RUN uv pip install --system --no-cache -r shared_requirements.txt


COPY pyproject.toml .

RUN uv pip install --system --no-cache -r pyproject.toml

# --- Runtime Stage ---
FROM python:3.13-slim AS runtime

WORKDIR /src

# Copy installed packages from build stage
COPY --from=build /usr/local/lib/python3.13/site-packages /usr/local/lib/python3.13/site-packages
COPY --from=build /usr/local/bin /usr/local/bin

# Copy Application Code
COPY app app
COPY SharedBackend SharedBackend


# PYTHONPATH: Added conflux to path just in case, though installation usually handles it.
ENV PYTHONPATH=/src/app/:/src/SharedBackend/src/

EXPOSE 8000

CMD ["uvicorn", "app.app:app", "--host", "0.0.0.0", "--port", "8000"]