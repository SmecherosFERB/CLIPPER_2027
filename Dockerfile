# ffmpeg 9 vine din Debian „forky”, dar numai el, cu bibliotecile lui. Restul rămâne pe Debian stabil:
# Python-ul din forky se blochează la instalare pe unele servere.
FROM debian:forky-slim AS ffmpeg
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg
RUN mkdir -p /opt/ffmpeg/bin /opt/ffmpeg/lib \
 && cp /usr/bin/ffmpeg /usr/bin/ffprobe /opt/ffmpeg/bin/ \
 && ldd /usr/bin/ffmpeg /usr/bin/ffprobe | grep -o '/[^ :]*\.so[^ :]*' | sort -u | xargs -I{} cp -L {} /opt/ffmpeg/lib/ \
 && for b in ffmpeg ffprobe; do \
      printf '#!/bin/sh\nexec /opt/ffmpeg/lib/ld-linux-*.so.* --library-path /opt/ffmpeg/lib /opt/ffmpeg/bin/%s "$@"\n' $b > /opt/ffmpeg/$b; \
    done && chmod +x /opt/ffmpeg/ffmpeg /opt/ffmpeg/ffprobe

FROM debian:trixie-slim
COPY --from=ffmpeg /opt/ffmpeg /opt/ffmpeg
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates fontconfig-config \
 && ln -s /opt/ffmpeg/ffmpeg /opt/ffmpeg/ffprobe /usr/local/bin/ \
 && if ! ffmpeg -v error -f lavfi -i testsrc2=d=0.2 -f lavfi -i sine=d=0.2 -c:v libx264 -c:a aac -f mp4 -y /tmp/t.mp4 || ! ffprobe -v error /tmp/t.mp4; then \
      echo "ffmpeg 9 nu pornește pe acest server: folosesc versiunea din Debian stabil"; \
      rm -rf /opt/ffmpeg /usr/local/bin/ffmpeg /usr/local/bin/ffprobe; \
      apt-get install -y --no-install-recommends ffmpeg; \
    fi \
 && rm -rf /tmp/t.mp4 /var/lib/apt/lists/*
RUN useradd -m clipper && mkdir /data /opt/venv && chown clipper /data /opt/venv
WORKDIR /app
USER clipper
RUN python3 -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY pyproject.toml ./
# dependențele separat de cod: o modificare în aplicație nu le reinstalează
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']))" > /tmp/req.txt \
 && pip install --no-cache-dir -U pip \
 && pip install --no-cache-dir -r /tmp/req.txt
COPY clipper ./clipper
# yt-dlp se actualizează singur la pornire: YouTube se schimbă mai des decât imaginea
ENV CLIPPER_DATA=/data CLIPPER_AUTO_UPDATE=1 PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8027
HEALTHCHECK --start-period=120s CMD python -c "import socket; socket.create_connection(('127.0.0.1', 8027), 3)"
CMD ["python", "-m", "clipper", "--host", "0.0.0.0", "--no-browser"]
