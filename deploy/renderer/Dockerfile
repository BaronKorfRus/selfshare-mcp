FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends chromium-headless-shell fonts-liberation fonts-dejavu-core poppler-utils python3 python3-pil && rm -rf /var/lib/apt/lists/*
RUN mkdir /socket && chown 10001 /socket
ENV HOME=/tmp
USER 10001
COPY render.py /render.py
CMD ["python3","/render.py"]
