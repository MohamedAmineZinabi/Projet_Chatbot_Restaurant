FROM python:3.12-slim AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 FASTEMBED_CACHE_PATH=/models
WORKDIR /app
COPY requirements.txt .
RUN pip install --root-user-action=ignore -r requirements.txt
# Modèle d'embeddings inclus dans l'image : démarrage rapide et sans réseau.
COPY config.py download_model.py ./
RUN python download_model.py && useradd --create-home app && chown -R app /models

FROM base AS test
COPY requirements-dev.txt .
RUN pip install --root-user-action=ignore -r requirements-dev.txt
COPY . .
USER app
CMD ["pytest"]

FROM base AS runtime
COPY *.py chatbot_snack.json ./
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --start-interval=2s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"]
# Un seul worker : la limitation de débit et les WebSockets vivent en mémoire.
# Le port n'est joignable que par nginx et localhost, d'où --forwarded-allow-ips '*'.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-server-header", "--proxy-headers", "--forwarded-allow-ips", "*"]
