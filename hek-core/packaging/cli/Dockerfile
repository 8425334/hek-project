# Standalone HEK CLI container (Python Core only; no Node/OpenSpec bundled).
# Build from the repository root after `python scripts/build_release.py`:
#   docker build -f hek-core/packaging/cli/Dockerfile -t hek-cli:<version> .
FROM python:3.11-slim
WORKDIR /opt/hek
COPY dist/SHA256SUMS /opt/hek/SHA256SUMS
COPY dist/hek_core-*.whl /opt/hek/
# Verify the wheel against the release manifest checksum before installing.
RUN cd /opt/hek && grep "hek_core-.*\\.whl" SHA256SUMS | sha256sum -c - \
    && python -m pip install --no-cache-dir --no-deps /opt/hek/hek_core-*.whl \
    && hek --version --json
# Node >= 20.19 and OpenSpec 1.12 remain external prerequisites for lifecycle
# commands; mount or install them in a derived image if needed.
ENTRYPOINT ["hek"]
