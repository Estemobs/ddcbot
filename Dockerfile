FROM python:3.14-slim

# git is needed at runtime for the automatic changelog feature (cogs/changelog.py)
RUN apt-get update \
    && apt-get install -y --no-install-recommends git libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# CPU-only torch/torchvision (official PyTorch index): avoids installing the
# whole nvidia-CUDA stack (several GB), useless for easyocr (gpu=False), which
# only bloats the image and fills the disk.
RUN pip install --no-cache-dir torch torchvision \
    --index-url https://download.pytorch.org/whl/cpu

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

CMD ["python", "-u", "main.py"]
