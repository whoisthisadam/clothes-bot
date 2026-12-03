FROM python:3.12-slim
WORKDIR /app
COPY bot.py .
ENV STATE_FILE=/data/state.json PYTHONUNBUFFERED=1
CMD ["python", "bot.py"]
