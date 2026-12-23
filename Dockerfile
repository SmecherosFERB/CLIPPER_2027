# Debian „forky” aduce ultima serie ffmpeg (9.x) și Python 3.14 din pachete semnate, nu din arhive luate de pe alte site-uri.
FROM debian:forky-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg python3 python3-venv ca-certificates \
 && rm -rf /var/lib/apt/lists/*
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
