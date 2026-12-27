FROM debian:13-slim AS runtime
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    python3 python3-aiohttp ffmpeg openssl ca-certificates qrencode util-linux \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 doorglance && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin doorglance \
    && install -d -m 0700 -o 10001 -g 10001 /var/lib/doorglance
COPY gateway.py configure.py check.py pair.py entrypoint.sh VERSION /opt/doorglance/
RUN chmod 0755 /opt/doorglance/entrypoint.sh \
    && ln -s /opt/doorglance/entrypoint.sh /usr/local/bin/doorglance
ENV DOORGLANCE_DATA_DIR=/var/lib/doorglance DOORGLANCE_LISTEN_PORT=8443 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
LABEL org.opencontainers.image.title="DoorGlance Gateway" \
      org.opencontainers.image.version="1.2.0" \
      org.opencontainers.image.source="https://github.com/Vattun/DoorGlance-server" \
      org.opencontainers.image.description="Self-hosted authenticated UniFi Protect doorbell relay"
USER 10001:10001
EXPOSE 8443/tcp
VOLUME ["/var/lib/doorglance"]
ENTRYPOINT ["/opt/doorglance/entrypoint.sh"]
CMD ["run"]

# CI-only stage: test the actual runtime on both CPU architectures. Published
# images use --target runtime, so the test code is never shipped.
FROM runtime AS test
WORKDIR /opt/doorglance
COPY test_gateway.py test_setup_pairing.py test_qr.py test_startup.py /opt/doorglance/
RUN python3 -m unittest -v test_setup_pairing test_qr test_startup && python3 test_gateway.py

# The default build is the production image, not the test image.
FROM runtime AS release
