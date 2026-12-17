FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8080
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt -i https://mirrors.huaweicloud.com/repository/pypi/simple \
    && useradd --system --uid 10001 review \
    && install -d -m 0700 -o review /app/data
COPY main.py ./
COPY app ./app

USER review
EXPOSE 8080
CMD ["python", "main.py"]
