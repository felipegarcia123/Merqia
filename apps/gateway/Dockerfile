FROM python:3.12-slim
WORKDIR /workspace/gateway
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY comprefacil_gateway ./comprefacil_gateway
USER 65532:65532
CMD ["uvicorn", "comprefacil_gateway.app:app", "--host", "0.0.0.0", "--port", "8080"]
