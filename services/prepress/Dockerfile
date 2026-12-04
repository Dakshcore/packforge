FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends ghostscript && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY pyproject.toml .
RUN pip install --no-cache-dir "fastapi>=0.110" "uvicorn>=0.29" "python-multipart>=0.0.9" "pikepdf>=8"
COPY app/ app/
COPY icc/ /icc/
ENV PREPRESS_ICC_DIR=/icc
EXPOSE 8100
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8100"]
