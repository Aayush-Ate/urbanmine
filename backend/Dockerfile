# Production image. Photos are analysed by the hosted multimodal model, so the
# local YOLO/CLIP stack is not installed here -- that stack is what made the
# image 2.43 GB and filled Vercel's 10 GB Functions/Images storage.
#
# The heavy image still exists as Dockerfile.full for local work, demos and any
# host that wants the offline fallback:
#     docker build -f Dockerfile.full -t urbanmine:full .
FROM python:3.11-slim

WORKDIR /app

# No libgl1/libglib: those were only for OpenCV, which only ultralytics pulls.
COPY requirements-slim.txt .
RUN pip install --no-cache-dir -r requirements-slim.txt

COPY . .

# Uploads are ephemeral on Vercel, Spaces, Render, and Fly.
ENV UPLOAD_DIR=/tmp/uploads

# Vercel and Spaces route to the port in PORT. Local default is 7860.
EXPOSE 7860
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860} --no-proxy-headers"]
