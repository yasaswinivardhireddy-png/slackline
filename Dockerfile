# The complete tool environment with pinned versions. Engineers, CI, Jenkins and the workers all use this image, so a
# result does not depend on the machine that produced it.
#   docker build -t slackline .

FROM ubuntu:24.04 AS opensta
ARG OPENSTA_COMMIT=7a85a23c854195bb807d25c48780316973a08e06
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    ca-certificates git wget cmake g++ make tcl-dev swig bison flex automake autotools-dev libeigen3-dev libfmt-dev zlib1g-dev
RUN wget -q https://github.com/davidkebo/cudd/releases/download/v3.0.0/cudd-3.0.0.tar.gz -O - | tar -xz -C /tmp \
    && cd /tmp/cudd-3.0.0 && ./configure --quiet && make -s -j"$(nproc)" && make -s install
RUN git clone -q https://github.com/parallaxsw/OpenSTA /src && git -C /src checkout -q "$OPENSTA_COMMIT" \
    && cmake -S /src -B /build -DCMAKE_BUILD_TYPE=Release -DUSE_TCL_READLINE=OFF && cmake --build /build -j"$(nproc)" \
    && install -s "$(find /build /src/app /src/build -name sta -type f -perm -u+x 2>/dev/null | head -1)" /usr/local/bin/sta

FROM ubuntu:24.04 AS suite
ARG OSS_CAD=2026-12-24
ARG TARGETARCH=amd64
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl
RUN arch=$([ "$TARGETARCH" = arm64 ] && echo arm64 || echo x64) \
    && curl -fsSL "https://github.com/YosysHQ/oss-cad-suite-build/releases/download/$OSS_CAD/oss-cad-suite-linux-$arch-$(echo $OSS_CAD | tr -d -).tgz" \
     | tar -xz -C /opt \
    && rm -rf /opt/oss-cad-suite/examples /opt/oss-cad-suite/share/nextpnr /opt/oss-cad-suite/share/trellis /opt/oss-cad-suite/share/gowin*

FROM ubuntu:24.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    ca-certificates git make g++ perl python3 python3-venv libtcl8.6 libfmt9 zlib1g && rm -rf /var/lib/apt/lists/*
COPY --from=opensta /usr/local/bin/sta /usr/local/bin/sta
COPY --from=suite /opt/oss-cad-suite /opt/oss-cad-suite
WORKDIR /slackline
COPY pyproject.toml README.md ./
COPY tools tools
RUN python3 -m venv /opt/venv && python3 tools/fetch_pdk.py /opt/pdk/asap7_rvt_tt.lib
COPY src src
RUN /opt/venv/bin/pip install --no-cache-dir -e ".[server,dev]"
COPY . .
ENV PATH=/opt/venv/bin:$PATH SLACKLINE_TOOLS=/opt/oss-cad-suite SLACKLINE_LIBERTY=/opt/pdk/asap7_rvt_tt.lib SLACKLINE_ROOT=/slackline
RUN useradd --create-home engineer && chown -R engineer /slackline
USER engineer
CMD ["slackline", "serve", "--host", "0.0.0.0"]
