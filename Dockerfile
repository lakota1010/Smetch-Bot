FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt ./
COPY app/modules/ccl/requirements.txt ./ccl-requirements.txt
RUN pip install --no-cache-dir -r requirements.txt -r ccl-requirements.txt \
    && groupadd --gid 10001 smetch \
    && useradd --uid 10001 --gid smetch --no-create-home smetch \
    && mkdir -p /app/data \
    && chown smetch:smetch /app/data
COPY app ./app
USER 10001:10001
CMD ["python", "-m", "app.main"]
