FROM python:3.12-slim
RUN pip install --no-cache-dir "cryptography>=42"
WORKDIR /mock
COPY atalla_mock.py .
EXPOSE 7000 7001 7080
HEALTHCHECK --interval=3s --timeout=2s --retries=20 \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:7080/mock/health',timeout=2)"
CMD ["python3", "atalla_mock.py"]
