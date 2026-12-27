FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY scripts scripts
RUN useradd --create-home appuser && mkdir /data && chown appuser:appuser /data
USER appuser
ENV DB_PATH=/data/tomato.db PYTHONUNBUFFERED=1 PORT=8000
EXPOSE 8000
VOLUME ["/data"]
CMD ["sh","-c","exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --no-access-log"]
