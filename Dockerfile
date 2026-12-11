# The "demo" container: ansible-core + this collection + the probe, so `docker compose run demo`
# plays the whole story against the mock fleet without touching your machine.
FROM python:3.12-slim
RUN pip install --no-cache-dir "ansible-core>=2.15" && useradd -r -m -u 10002 ansible
WORKDIR /work
COPY ansible_collections /work/ansible_collections
COPY probe /work/probe
COPY demo /work/demo
ENV ANSIBLE_COLLECTIONS_PATH=/work ANSIBLE_FORCE_COLOR=true ANSIBLE_LOCALHOST_WARNING=false
USER ansible
CMD ["sh", "/work/demo/run.sh"]
