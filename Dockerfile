FROM node:24-slim AS ekran
WORKDIR /ekran
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend ./
RUN npm run -s build

FROM python:3.15-slim
WORKDIR /uygulama/backend
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
COPY sql ../sql
COPY veri ../veri
COPY --from=ekran /ekran/dist ../frontend/dist
RUN useradd --no-create-home ucus
USER ucus
ENV PYTHONUNBUFFERED=1
EXPOSE 8010
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8010/api/saglik', timeout=4)"]
# Tabloları kurar, veri yoksa üretir (varsa app.veri kendisi vazgeçer), uygulamayı açar
CMD ["sh", "-c", "python -m app.kur && { python -m app.veri || true; } && exec uvicorn app.main:app --host 0.0.0.0 --port 8010 --log-level warning"]
