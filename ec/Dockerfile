FROM python:3.11-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PIP_TRUSTED_HOST=pypi.tuna.tsinghua.edu.cn
COPY server/requirements*.txt /app/
RUN python -m pip config set global.index-url "$PIP_INDEX_URL" \
    && python -m pip config set global.trusted-host "$PIP_TRUSTED_HOST" \
    && pip install --no-cache-dir -r /app/requirements-factor.txt
COPY . /app/electric_carbon
RUN mkdir -p /app/electric_carbon/config /app/electric_carbon/server/data /app/electric_carbon/server/uploads
RUN chmod +x /app/electric_carbon/docker/start.sh
ENV EC_CONFIG_FILE=/app/electric_carbon/config/app-config.json
ENV SERVER_PORT=18082
ENV CLIENT_PORT=13729
EXPOSE 18082 13729
CMD ["/bin/sh","/app/electric_carbon/docker/start.sh"]
