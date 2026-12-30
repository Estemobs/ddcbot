import asyncio
import io
import re
import time
from urllib.parse import urlsplit

import discord
import requests
from discord.ext import commands

PROVIDER_TIMEOUT = 20
# Links are fetched from inside the bot's network: only Discord's own files
IMAGE_HOSTS = {"cdn.discordapp.com", "media.discordapp.net"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024


def is_discord_file(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return (
            parts.scheme == "https" and parts.hostname in IMAGE_HOSTS
            and parts.port in (None, 443) and "@" not in parts.netloc and "\\" not in url
        )
    except ValueError:
        return False


def download_image(url: str) -> bytes:
    """Download a Discord file, without following redirects or going over the limit."""
    if not is_discord_file(url):
        raise ValueError("host not allowed")
    with requests.get(url, timeout=30, stream=True, allow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError("unexpected status")
        data = bytearray()
        for chunk in response.iter_content(64 * 1024):
            data += chunk
            if len(data) > MAX_IMAGE_BYTES:
                raise ValueError("image too large")
    return bytes(data)

#last file edit: 2024-06-17

class cmdai(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._easyocr_reader = None

    def _get_easyocr_reader(self):
        try:
            import easyocr
        except ModuleNotFoundError:
            raise

        if self._easyocr_reader is None:
            self._easyocr_reader = easyocr.Reader(["fr"], gpu=False)
        return self._easyocr_reader

    def _extract_text_from_image(self, image_bytes: bytes):
        try:
            import numpy as np
            from PIL import Image

            img = Image.open(io.BytesIO(image_bytes))
            reader = self._get_easyocr_reader()
            result = reader.readtext(np.array(img))
            return " ".join([item[1] for item in result])
        except ModuleNotFoundError:
            return "OCR manquant: pip install easyocr torch torchvision"
        except Exception:
            return "Text extraction error."

    def _improve_image_quality(self, image_source):
        try:
            import cv2
            import numpy as np
        except ModuleNotFoundError as exc:
            raise RuntimeError(f"CV2 manquant: {exc}") from exc

        if isinstance(image_source, (bytes, bytearray)):
            raw_bytes = bytes(image_source)
        else:
            raw_bytes = download_image(image_source)

        img = np.array(bytearray(raw_bytes), dtype=np.uint8)
        img = cv2.imdecode(img, cv2.IMREAD_COLOR)
        if img is None:
            raise RuntimeError("Invalid image")
        img = cv2.bilateralFilter(img, 9, 75, 75)
        _, jpeg = cv2.imencode(".jpg", img)
        return jpeg.tobytes()

    def _extract_useful_content(self, content: str) -> str | None:
        """Extract the useful content of an answer."""
        if not content or not content.strip():
            return None

        lowered = content.lower()

        # Reject obvious errors
        if any(
            x in lowered
            for x in [
                "error",
                "<!doctype",
                "<html",
                "api key",
                "403",
                "authentication",
                "[done]",
                "no .har",
            ]
        ):
            return None

        # Clean the text
        text = content.strip()

        # Remove the HTML, if any
        if "<" in text:
            text = re.sub(r"<[^>]+>", " ", text)
            text = re.sub(r"\s+", " ", text).strip()

        return text if len(text) > 20 else None

    async def _generate_ai_answer(self, prompt_text: str, on_answer_sent=None):
        try:
            from g4f.client import AsyncClient
        except ModuleNotFoundError as exc:
            raise RuntimeError(f"g4f manquant: {exc}") from exc

        messages = [{"role": "user", "content": prompt_text}]

        # Providers without an API key that work well
        models_and_providers = [
            ("gpt-4", None),  # Auto-select
            ("gpt-3.5-turbo", None),
            ("text-davinci-003", None),
            ("llama-2-7b", None),
        ]

        for model_name, _provider in models_and_providers:
            try:
                print(f"[AI] Trying {model_name}...")
                client = AsyncClient(timeout=PROVIDER_TIMEOUT)

                kwargs = {
                    "model": model_name,
                    "messages": messages,
                }

                response = await asyncio.wait_for(
                    client.chat.completions.create(**kwargs),
                    timeout=PROVIDER_TIMEOUT,
                )

                if response and response.choices:
                    content = response.choices[0].message.content
                    extracted = self._extract_useful_content(content)

                    if extracted:
                        print(f"[AI] ✓ {model_name} OK!")
                        if on_answer_sent:
                            await on_answer_sent(extracted)
                        return extracted

            except asyncio.TimeoutError:
                print(f"[AI] ⏱️ Timeout {model_name}")
                continue
            except Exception as exc:
                print(f"[AI] ✗ {model_name}: {str(exc)[:80]}")
                continue

        raise RuntimeError("No free provider worked. Try again later.")

    async def _send_markdown_chunks(self, ctx, content: str):
        """Send the content in chunks of 1900 characters."""
        char_limit = 1900
        for i in range(0, len(content), char_limit):
            chunk = content[i : i + char_limit]
            embed = discord.Embed(description=f"\n{chunk}\n", color=0x00FF00)
            await ctx.send(embed=embed)

    @commands.command()
    async def homework(self, ctx):
        """Solve a homework exercise from an image."""
        print(f"[HOMEWORK] Started by {ctx.author}")
        await ctx.send("Send an image as an attachment (or a Discord link to an image).")

        def check(msg):
            return msg.author == ctx.author and msg.channel == ctx.channel

        try:
            message = await self.bot.wait_for("message", timeout=60.0, check=check)
        except asyncio.TimeoutError:
            await ctx.send("Timeout - no image sent.")
            return

        if message.attachments:
            if message.attachments[0].size > MAX_IMAGE_BYTES:
                await ctx.send("Image too large (10 MB at most).")
                return
            image_source = await message.attachments[0].read()
        elif message.content:
            image_source = message.content.strip()
            if not is_discord_file(image_source):
                await ctx.send("Send the image as an attachment: links outside Discord are not accepted.")
                return
        else:
            await ctx.send("Invalid image or link.")
            return

        loop = asyncio.get_running_loop()

        # Improve the image
        await ctx.send("Improving the image...")
        try:
            improved_bytes = await loop.run_in_executor(
                None,
                self._improve_image_quality,
                image_source,
            )
        except Exception as exc:
            print(f"[HOMEWORK] Image refused: {exc}")
            await ctx.send("Image unreadable or unreachable.")
            return

        # OCR
        await ctx.send("Extracting the text...")
        text = await loop.run_in_executor(
            None, self._extract_text_from_image, improved_bytes
        )
        if not text or len(text.strip()) < 10:
            await ctx.send("No text detected.")
            return

        # IA
        await ctx.send("Generating the answer...")
        try:
            answer = await self._generate_ai_answer(text)
            await self._send_markdown_chunks(ctx, answer)
        except Exception as exc:
            await ctx.send(f"AI error: {exc}")

    @commands.Cog.listener()
    async def on_message(self, message):
        """Answer mentions (with a rate limit per user)."""
        if (
            message.author.bot
            or not message.guild
            or self.bot.user is None
        ):
            return

        if self.bot.user not in message.mentions:
            return

        content = re.sub(rf"<@!?{self.bot.user.id}>", "", message.content).strip()
        if not content or content.startswith(","):
            return

        now = time.time()
        last = getattr(self, "_last_ai_reply", {})
        if now - last.get(message.author.id, 0) < 10:
            return
        last[message.author.id] = now
        self._last_ai_reply = last

        await message.channel.send("Thinking...")

        async def send_answer(text: str):
            await self._send_markdown_chunks(message.channel, text)

        try:
            await self._generate_ai_answer(content, on_answer_sent=send_answer)
        except Exception as exc:
            await message.channel.send(f"Error: {exc}")


def setup(bot):
    bot.add_cog(cmdai(bot))
