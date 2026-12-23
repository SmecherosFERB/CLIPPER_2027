# ffmpeg 9 vine din Debian „forky”, dar numai el, cu bibliotecile lui. Restul rămâne pe Debian stabil:
# Python-ul din forky se blochează la instalare pe unele servere.
FROM debian:forky-slim AS ffmpeg
# „forky” se schimbă zilnic: dacă azi nu se poate instala, construirea merge mai departe cu ffmpeg din Debian stabil
RUN mkdir -p /opt/ffmpeg/bin /opt/ffmpeg/lib; \
 ( apt-get -o Acquire::Retries=5 update && apt-get -o Acquire::Retries=5 install -y --no-install-recommends ffmpeg \
 && cp /usr/bin/ffmpeg /usr/bin/ffprobe /opt/ffmpeg/bin/ \
 && ldd /usr/bin/ffmpeg /usr/bin/ffprobe | grep -o '/[^ :]*\.so[^ :]*' | sort -u | xargs -I{} cp -L {} /opt/ffmpeg/lib/ \
 && for b in ffmpeg ffprobe; do \
      printf '#!/bin/sh\nexec /opt/ffmpeg/lib/ld-linux-*.so.* --library-path /opt/ffmpeg/lib /opt/ffmpeg/bin/%s "$@"\n' $b > /opt/ffmpeg/$b; \
    done && chmod +x /opt/ffmpeg/ffmpeg /opt/ffmpeg/ffprobe ) || echo "ffmpeg 9 nu s-a putut instala"

FROM debian:trixie-slim
COPY --from=ffmpeg /opt/ffmpeg /opt/ffmpeg
RUN echo 'Acquire::Retries "5";' > /etc/apt/apt.conf.d/80-retries \
 && apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates fontconfig-config \
 && ln -s /opt/ffmpeg/ffmpeg /opt/ffmpeg/ffprobe /usr/local/bin/ \
 && if ! [ -x /opt/ffmpeg/ffmpeg ] || ! ffmpeg -v error -f lavfi -i testsrc2=d=0.2 -f lavfi -i sine=d=0.2 -c:v libx264 -c:a aac -f mp4 -y /tmp/t.mp4 || ! ffprobe -v error /tmp/t.mp4; then \
      echo "ffmpeg 9 nu merge aici: folosesc versiunea din Debian stabil"; \
      rm -rf /opt/ffmpeg /usr/local/bin/ffmpeg /usr/local/bin/ffprobe; \
      apt-get install -y --no-install-recommends ffmpeg; \
    fi \
 && rm -rf /tmp/t.mp4 /var/lib/apt/lists/*
RUN useradd -m clipper && mkdir /data /opt/venv && chown clipper /data /opt/venv
WORKDIR /app
USER clipper
RUN python3 -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
# exact versiunile cu care a fost testată aplicația: ce apare nou pe internet nu strică următoarea construire
COPY requirements.lock ./
RUN pip install --no-cache-dir --disable-pip-version-check --retries 10 --timeout 60 -r requirements.lock
COPY clipper ./clipper
# proba instalării: ce nu merge pe acest procesor se vede acum, nu la primul video
RUN CLIPPER_DATA=/tmp/proba python -m clipper --check && rm -rf /tmp/proba
# yt-dlp se actualizează singur: YouTube se schimbă mai des decât imaginea
ENV CLIPPER_DATA=/data CLIPPER_AUTO_UPDATE=1 PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8027
HEALTHCHECK --start-period=60s --timeout=10s CMD python -c "import http.client as h, sys; c = h.HTTPConnection('127.0.0.1', 8027, timeout=8); c.request('GET', '/api/health'); sys.exit(c.getresponse().status >= 500)"
CMD ["python", "-m", "clipper", "--host", "0.0.0.0", "--no-browser"]
