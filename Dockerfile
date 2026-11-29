FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements-web.txt .
RUN pip install --no-cache-dir -r requirements-web.txt

COPY pipeline/__init__.py pipeline/__init__.py
COPY pipeline/config.py pipeline/config.py
COPY backend/ backend/
COPY frontend/ frontend/
COPY data/processed/borodianka_2022/ data/processed/borodianka_2022/
COPY data/processed/kharkiv_saltivka_2022/ data/processed/kharkiv_saltivka_2022/

EXPOSE 7860

CMD ["sh", "-c", "uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-7860}"]

