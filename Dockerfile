FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=7860

RUN useradd -m -u 1000 user
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

COPY backend.py frontend.py start.sh ./
RUN sed -i 's/\r$//' start.sh \
    && chmod +x start.sh \
    && chown -R user:user /app

USER user
EXPOSE 7860

CMD ["./start.sh"]
