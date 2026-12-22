FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt && useradd --system --uid 10001 app
COPY client.py server.py mcp_runtime.py public_fetch.py ./
USER 10001
# Fail the build when a module is missing from the image.
RUN python -c "import server"
ENV PYTHONUNBUFFERED=1 PORT=8000
EXPOSE 8000
CMD ["python", "server.py"]
