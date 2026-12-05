FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app

COPY testbed/workload_service/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# The service imports testbed.workload_service.profiles, so ship the package, not just main.py.
COPY testbed/__init__.py /app/testbed/__init__.py
COPY testbed/workload_service/ /app/testbed/workload_service/
# Lab-only certificates (never production key material). In Kubernetes they are mounted from a Secret.
COPY testbed/certs/ca.crt testbed/certs/server.crt testbed/certs/server.key /app/testbed/certs/

EXPOSE 8080

CMD ["python", "-m", "testbed.workload_service.main"]
