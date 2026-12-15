# Home-Assistant-App "Surf-Log". Supervisor übergibt BUILD_FROM, wir nutzen
# bewusst ein schlankes Python-Image (kein s6 nötig, init: false).
FROM python:3.12-alpine

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SURF_DB=/data/surf.db TZ=Europe/Berlin
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app

EXPOSE 8099
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8099", "--proxy-headers", "--forwarded-allow-ips", "*"]
