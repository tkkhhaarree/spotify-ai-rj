# The web demo's backend ("the station") for Cloud Run: docker build -t ai-rj .
FROM python:3.14-slim

WORKDIR /app
COPY requirements-web.txt .
RUN pip install --no-cache-dir -r requirements-web.txt

# The voice model (KOKORO picks the file; the int8 one is smaller and wakes up faster).
ARG KOKORO=kokoro-v1.0.onnx
COPY models/${KOKORO} models/voices-v1.0.bin models/
ENV RJ_KOKORO_MODEL=${KOKORO}

# Code, songs, made-ahead openers, jingles and the lyrics already fetched.
COPY phase2.py phase3.py phase4.py ./
COPY rj/ rj/
COPY web/ web/
COPY demo/ demo/
COPY audio/jingles/ audio/jingles/
COPY cache/lyrics/ cache/lyrics/

ENV PYTHONUNBUFFERED=1 PORT=8080
CMD exec uvicorn web.server:app --host 0.0.0.0 --port ${PORT}
