FROM node:22-bookworm-slim AS node

FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates ffmpeg libatomic1 libstdc++6 tzdata \
    && rm -rf /var/lib/apt/lists \
    && groupadd --gid 10001 gyulus \
    && useradd --uid 10001 --gid 10001 --create-home gyulus

COPY --from=node /usr/local/bin/node /usr/local/bin/node

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && node --version \
    && python -m yt_dlp --version \
    && python -c "import ctypes.util, discord.opus; discord.opus.load_opus(ctypes.util.find_library('opus'))"

COPY main.py storage.py downloader.py ai.py ./
COPY cogs/ ./cogs/

USER 10001:10001
CMD ["python", "main.py"]
