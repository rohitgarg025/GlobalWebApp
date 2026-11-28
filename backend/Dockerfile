# LibreDWG (dwg2dxf) for the Quantity Takeoff module, built from the GNU release
FROM python:3.11-slim AS libredwg
ARG LIBREDWG_VERSION=0.13.3
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential curl ca-certificates xz-utils texinfo \
 && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL "https://ftp.gnu.org/gnu/libredwg/libredwg-${LIBREDWG_VERSION}.tar.xz" | tar -xJ \
 && cd "libredwg-${LIBREDWG_VERSION}" \
 && ./configure --prefix=/opt/libredwg --disable-bindings --disable-static \
 && make -j"$(nproc)" \
 && make install

FROM python:3.11-slim
# ODA File Converter (free download, Open Design Alliance licence) for the BBS module's DWG → DXF,
# run headless under xvfb-run. LibreDWG below stays as the fallback. Build with
# --build-arg ODA_DEB_URL= to leave ODA out.
# The .deb bundles Qt and ICU but declares no dependencies: the system libraries it loads (GL,
# X11/xcb, xkbcommon, dbus, fontconfig, glib, krb5) are installed here, and the build fails if
# any is still missing — otherwise ODA dies at start-up and conversion silently falls back.
ARG ODA_DEB_URL="https://www.opendesign.com/guestfiles/get?filename=ODAFileConverter_QT6_lnxX64_11dll.deb"
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates xvfb xauth \
 && if [ -n "$ODA_DEB_URL" ]; then \
      apt-get install -y --no-install-recommends \
        libegl1 libopengl0 libgl1 libglx0 libxkbcommon0 libxkbcommon-x11-0 libx11-6 libx11-xcb1 \
        libxcb1 libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 \
        libxcb-render-util0 libxcb-render0 libxcb-shape0 libxcb-shm0 libxcb-sync1 libxcb-util1 \
        libxcb-xfixes0 libxcb-xkb1 libdbus-1-3 libfontconfig1 libfreetype6 libglib2.0-0t64 \
        libgssapi-krb5-2 libzstd1 zlib1g \
      && curl -fsSL -o /tmp/oda.deb "$ODA_DEB_URL" \
      && apt-get install -y --no-install-recommends /tmp/oda.deb \
      && dpkg-query -W -f='${Version}' odafileconverter > /etc/oda-version \
      && rm -f /tmp/oda.deb \
      && ODA_DIR=$(ls -d /usr/bin/ODAFileConverter_*/) \
      && missing=$(ldd "${ODA_DIR}ODAFileConverter" "${ODA_DIR}plugins/platforms/libqxcb.so" | grep "not found" || true) \
      && if [ -n "$missing" ]; then echo "ODA File Converter is missing libraries:"; echo "$missing"; exit 1; fi; \
    fi \
 && rm -rf /var/lib/apt/lists/*
ENV LANG=C.UTF-8 QT_QPA_PLATFORM=xcb
COPY --from=libredwg /opt/libredwg /opt/libredwg
ENV PATH="/opt/libredwg/bin:${PATH}" \
    LD_LIBRARY_PATH="/opt/libredwg/lib"
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# Prove DWG conversion works in this image: a real DXF → DWG → DXF round trip through ODA.
RUN if [ -f /etc/oda-version ]; then python -m app.services.bbs.convert --self-test; fi
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/api/health', timeout=4)"
CMD uvicorn app.main_api:app --host 0.0.0.0 --port ${PORT:-8000}
