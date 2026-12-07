"""
Bot de Telegram para Qwen Image Edit en RunPod Serverless.

Uso: enviar una foto (1 a 3, como álbum) con un texto en el caption
describiendo la edición. El bot responde con la imagen editada.

Dependencias:
    pip install "python-telegram-bot>=21" requests pillow

Variables de entorno:
    TELEGRAM_TOKEN      token de @BotFather
    RUNPOD_API_KEY      API key de RunPod
    RUNPOD_ENDPOINT_ID  ID del endpoint serverless
"""
import asyncio
import base64
import io
import logging
import os
import random
import time

import requests
from PIL import Image
from telegram import Update
from telegram.ext import Application, ContextTypes, MessageHandler, filters

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
RUNPOD_API_KEY = os.environ["RUNPOD_API_KEY"]
ENDPOINT_ID = os.environ["RUNPOD_ENDPOINT_ID"]

BASE_URL = f"https://api.runpod.ai/v2/{ENDPOINT_ID}"
HEADERS = {"Authorization": f"Bearer {RUNPOD_API_KEY}", "Content-Type": "application/json"}
MAX_SIDE = 1024          # lado máximo de salida
TIMEOUT_S = 600          # espera máxima por job (incluye cold start)

logging.basicConfig(level=logging.INFO)


def best_size(img_bytes: bytes) -> tuple[int, int]:
    """Mantiene la proporción de la imagen, máx. MAX_SIDE, múltiplo de 16."""
    w, h = Image.open(io.BytesIO(img_bytes)).size
    scale = min(MAX_SIDE / max(w, h), 1.0)
    w, h = int(w * scale), int(h * scale)
    return max(256, w // 16 * 16), max(256, h // 16 * 16)


def run_job(prompt: str, images: list[bytes]) -> bytes:
    """Bloqueante: envía el job, espera y devuelve los bytes de la imagen."""
    width, height = best_size(images[0])
    payload = {
        "input": {
            "prompt": prompt,
            "seed": random.randint(0, 2**31 - 1),
            "width": width,
            "height": height,
        }
    }
    # El handler acepta image_base64, image_base64_2, image_base64_3
    for i, img in enumerate(images[:3], start=1):
        key = "image_base64" if i == 1 else f"image_base64_{i}"
        payload["input"][key] = base64.b64encode(img).decode()

    r = requests.post(f"{BASE_URL}/run", json=payload, headers=HEADERS, timeout=60)
    r.raise_for_status()
    job_id = r.json()["id"]

    start = time.time()
    while time.time() - start < TIMEOUT_S:
        s = requests.get(f"{BASE_URL}/status/{job_id}", headers=HEADERS, timeout=30)
        s.raise_for_status()
        data = s.json()
        status = data.get("status")
        if status == "COMPLETED":
            out = data.get("output") or {}
            if "error" in out:
                raise RuntimeError(out["error"])
            return base64.b64decode(out["image"])
        if status in ("FAILED", "CANCELLED", "TIMED_OUT"):
            raise RuntimeError(f"Job {status}: {data.get('error', '')}")
        time.sleep(3)
    raise TimeoutError("El job tardó demasiado")


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    prompt = (msg.caption or "").strip()
    if not prompt:
        await msg.reply_text("Envía la foto con un texto (caption) que describa la edición.")
        return

    await msg.reply_text("Editando… la primera vez puede tardar por el cold start ⏳")
    try:
        # Mayor resolución disponible de la foto
        file = await msg.photo[-1].get_file()
        img_bytes = bytes(await file.download_as_bytearray())

        result = await asyncio.to_thread(run_job, prompt, [img_bytes])
        await msg.reply_photo(photo=io.BytesIO(result))
    except Exception as e:
        logging.exception("Error")
        await msg.reply_text(f"Error: {e}")


def main():
    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.run_polling()


if __name__ == "__main__":
    main()
