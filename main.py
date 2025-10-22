# word_letter_bot_with_yt_fixed.py
import asyncio
import os
import re
import tempfile
import shutil
import traceback
from pathlib import Path
from typing import Optional

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
import yt_dlp
import subprocess

# Tokenni o'zgartiring
BOT_TOKEN = "8237544826:AAEVDL3lHbySFeU3T2FOv9JXxuz1DMQ8gQE"

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# YouTube URL uchun aniqroq regex (youtube.com/watch?v=... va youtu.be/...)
YOUTUBE_REGEX = re.compile(
    r"(https?://(?:www\.)?(?:youtube\.com/watch\?v=[\w\-\_]+(?:&[\w\-\_=%]*)*|youtu\.be/[\w\-\_]+))(?:\S*)",
    flags=re.IGNORECASE
)

# Telegram fayl limit (taxminan)
TELEGRAM_MAX_BYTES = 49 * 1024 * 1024  # 49 MB

# ffmpeg mavjudligini tekshirish
FFMPEG_PATH = shutil.which("ffmpeg")

# YTDLP opsiyalar (ko'proq tolerant)
YTDL_OPTS = {
    "format": "bestvideo+bestaudio/best",
    "outtmpl": "%(title).200s.%(ext)s",
    "merge_output_format": "mp4",
    "noplaylist": True,
    "quiet": True,
    "no_warnings": True,
    "ignoreerrors": False,
    # agar xohlasangiz 'logger' funksiyasini qo'shishingiz mumkin
}


def safe_cleanup_dir(path):
    try:
        if os.path.exists(path):
            shutil.rmtree(path)
    except Exception:
        pass


def download_video_sync(url: str, out_dir: str) -> str:
    """
    Synchronously download video with yt_dlp into out_dir.
    Returns full path to the downloaded file.
    Raises exception on error (so caller can catch and send trace).
    """
    opts = dict(YTDL_OPTS)
    opts["outtmpl"] = os.path.join(out_dir, opts["outtmpl"])
    # make yt-dlp more verbose in exceptions by not swallowing output (quiet True stays)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)  # may raise
        # Try to find saved filepath:
        # 1) check requested_downloads
        if info and isinstance(info, dict):
            if "requested_downloads" in info and info["requested_downloads"]:
                fp = info["requested_downloads"][-1].get("filepath")
                if fp and os.path.exists(fp):
                    return fp
            # 2) fallback by title/ext
            title = info.get("title")
            ext = info.get("ext", "mp4")
            if title:
                candidate = os.path.join(out_dir, f"{title}.{ext}")
                if os.path.exists(candidate):
                    return candidate
        # 3) as last resort, get most recent file in out_dir
        files = sorted(Path(out_dir).glob("*"), key=os.path.getmtime, reverse=True)
        if files:
            return str(files[0])
    raise RuntimeError("Video yuklanmadi (yt_dlp info topilmadi).")


async def download_video(url: str) -> str:
    tmpdir = tempfile.mkdtemp(prefix="yt_")
    try:
        filepath = await asyncio.to_thread(download_video_sync, url, tmpdir)
        return filepath
    except Exception as e:
        # Clean up and re-raise with full traceback
        tb = traceback.format_exc()
        safe_cleanup_dir(tmpdir)
        raise RuntimeError(f"{e}\n\nTraceback:\n{tb}") from e


def transcode_sync(input_path: str, output_path: str, height: int, crf: int = 23) -> None:
    if FFMPEG_PATH is None:
        raise RuntimeError("ffmpeg tizimda topilmadi. Iltimos ffmpeg o'rnating.")
    cmd = [
        FFMPEG_PATH, "-y",
        "-i", input_path,
        "-vf", f"scale=-2:{height}",
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", str(crf),
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        output_path
    ]
    subprocess.check_call(cmd)


async def transcode_async(input_path: str, height: int, crf: int = 23) -> str:
    out_dir = tempfile.mkdtemp(prefix="yt_trans_")
    safe_name = Path(input_path).stem[:150]
    out_path = os.path.join(out_dir, f"{safe_name}_{height}p.mp4")
    try:
        await asyncio.to_thread(transcode_sync, input_path, out_path, height, crf)
        return out_path
    except Exception as e:
        # keep temp dir for debugging if you want, but attempt cleanup
        raise


@dp.message(Command(commands=["start"]))
async def start_handler(message: types.Message):
    await message.answer(
        "👋 Salom! YouTube havolasi yuboring yoki oddiy matn yuboring.\n"
        "Agar havola yuborsangiz, men videoni yuklab olaman va agar kerak bo'lsa 720p/480p ga kichraytiraman.\n"
        "⚠️ Mualliflik huquqiga e'tibor bering."
    )


@dp.message(F.text)
async def handler_all_text(message: types.Message):
    text = message.text.strip()
    # 1) URLni topamiz
    m = YOUTUBE_REGEX.search(text)
    if not m:
        # Agar youtube URL bo'lmasa — oddiy matnni qayta ishlaymiz (so'z/harf counter)
        # (Sizning eski funksiya bu yerga qo'shiladi)
        words = len([w for w in text.split() if w.strip() != ""])
        letters = sum(1 for c in text if c.isalpha())
        await message.answer(f"📊 Matn statistikasi:\n🔹 So'zlar: {words}\n🔹 Harflar: {letters}")
        return

    url = m.group(1)
    status = await message.answer("📥 YouTube havolasi topildi. Yuklanmoqda...")
    try:
        # 2) Yuklash
        filepath = await download_video(url)
    except Exception as e:
        # yuborilgan to'liq tracebackni foydalanuvchiga jo'nating (katta bo'lishi mumkin)
        err_text = str(e)
        # Cheklov: juda uzun xabarlarni kesamiz
        if len(err_text) > 3500:
            err_short = err_text[:3500] + "\n\n... (qisqartirildi)"
        else:
            err_short = err_text
        await status.edit_text(f"❌ Video yuklanmadi. Xato:\n{err_short}\n\nIltimos, agar yana xato bo'lsa, to'liq xatolikni (serverdagi traceback) menga yuborish uchun so'rang.")
        return

    # 3) Agar yuklandi, tekshir
    try:
        file_size = os.path.getsize(filepath)
    except Exception as e:
        await status.edit_text(f"❌ Yuklangan fayl topilmadi: {e}")
        safe_cleanup_dir(Path(filepath).parent)
        return

    # 4) Agar Telegram limitiga sig'adigan bo'lsa, yuboramiz
    if file_size <= TELEGRAM_MAX_BYTES:
        await status.edit_text("📤 Video tayyor — yuborilmoqda...")
        try:
            with open(filepath, "rb") as f:
                await message.answer_video(f, caption="📺 YouTube dan yuklangan video.")
            await status.delete()
        except Exception as e:
            await status.edit_text(f"❌ Video yuborishda xato: {e}")
        finally:
            safe_cleanup_dir(Path(filepath).parent)
        return

    # 5) Agar katta bo'lsa — transcode jarayoni
    if FFMPEG_PATH is None:
        await status.edit_text(
            f"⚠️ Yuklangan fayl katta ({file_size/(1024*1024):.1f} MB) va ffmpeg tizimda topilmadi, "
            "shuning uchun uni kichrayta olmayman. Iltimos ffmpeg o'rnating yoki qisqaroq video yuboring."
        )
        safe_cleanup_dir(Path(filepath).parent)
        return

    # 6) 720p ga transkod
    await status.edit_text("🔧 Fayl katta, avval 720p ga kodlashga urinilmoqda...")
    try:
        out_720 = await transcode_async(filepath, height=720, crf=23)
        size_720 = os.path.getsize(out_720)
        if size_720 <= TELEGRAM_MAX_BYTES:
            await status.edit_text("📤 720p video tayyor. Yuborilmoqda...")
            with open(out_720, "rb") as f:
                await message.answer_video(f, caption="📺 Video (720p ga kichraytirildi).")
            await status.delete()
            safe_cleanup_dir(Path(filepath).parent)
            safe_cleanup_dir(Path(out_720).parent)
            return
        else:
            # 480p ga urinamiz
            await status.edit_text("🔧 720p ham katta, endi 480p ga kodlanmoqda...")
            out_480 = await transcode_async(filepath, height=480, crf=24)
            size_480 = os.path.getsize(out_480)
            if size_480 <= TELEGRAM_MAX_BYTES:
                await status.edit_text("📤 480p video tayyor. Yuborilmoqda...")
                with open(out_480, "rb") as f:
                    await message.answer_video(f, caption="📺 Video (480p ga kichraytirildi).")
                await status.delete()
                safe_cleanup_dir(Path(filepath).parent)
                safe_cleanup_dir(Path(out_480).parent)
                return
            else:
                await status.edit_text(
                    "❌ Afsus, 480p ham juda katta bo'lib qoldi. Iltimos qisqaroq video yuboring yoki faylni tashqi hostingga yuklab link yuboring."
                )
                safe_cleanup_dir(Path(filepath).parent)
                safe_cleanup_dir(Path(out_480).parent)
                return
    except subprocess.CalledProcessError as e:
        await status.edit_text(f"❌ ffmpeg ishlaganda xato: {e}")
        safe_cleanup_dir(Path(filepath).parent)
        return
    except Exception as e:
        tb = traceback.format_exc()
        # kesilgan, uzun bo'lmasligi uchun qisqartiramiz
        err = tb if len(tb) < 3000 else tb[:3000] + "\n... (kesildi)"
        await status.edit_text(f"❌ Transcode jarayonida umumiy xato:\n{err}")
        safe_cleanup_dir(Path(filepath).parent)
        return


async def main():
    print("✅ Bot ishga tushdi...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
