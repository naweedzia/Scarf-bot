FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DB_PATH=/data/shop.db

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN mkdir -p /data /app/logs

# دیتابیس روی volume می‌ماند تا با هر استقرار جدید از دست نرود
VOLUME ["/data"]

# هسته ربات با polling کار می‌کند؛ نیازی به باز کردن پورت یا وبهوک نیست
CMD ["python", "bot.py"]
