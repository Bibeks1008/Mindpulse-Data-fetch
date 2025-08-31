FROM python:3.13

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
# FastAPI CLI runs Uvicorn under the hood; great for dev/staging.
# For prod you can use `uvicorn` directly or gunicorn+uvicorn workers.
CMD ["fastapi", "run", "app/main.py", "--host", "0.0.0.0", "--port", "8000"]
