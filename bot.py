"""
Telegram Mashup Bot
آهنگ‌ها رو می‌گیره، کورس هر کدوم رو پیدا می‌کنه و یه mashup می‌سازه
"""

import os
import logging
import asyncio
from pathlib import Path
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)
from audio_processor import AudioProcessor

# --- تنظیمات ---
BOT_TOKEN = os.environ.get("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
DOWNLOAD_DIR = Path("downloads")
OUTPUT_DIR = Path("outputs")
DOWNLOAD_DIR.mkdir(exist_ok=True)
OUTPUT_DIR.mkdir(exist_ok=True)

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

processor = AudioProcessor()

# نگه‌داری وضعیت هر کاربر
user_sessions: dict[int, dict] = {}


def get_session(user_id: int) -> dict:
    if user_id not in user_sessions:
        user_sessions[user_id] = {"tracks": [], "waiting": False}
    return user_sessions[user_id]


# ─── هندلرها ───────────────────────────────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "🎵 *ربات Mashup خوش اومدی!*\n\n"
        "کارکرد ربات:\n"
        "1️⃣ آهنگ‌هاتو (MP3/WAV) یکی یکی بفرست\n"
        "2️⃣ وقتی همه رو فرستادی /make بزن\n"
        "3️⃣ ربات کورس هر آهنگ رو پیدا می‌کنه و یه mashup می‌سازه\n\n"
        "دستورات:\n"
        "/start - شروع\n"
        "/list - لیست آهنگ‌های اضافه‌شده\n"
        "/clear - پاک کردن لیست\n"
        "/make - ساختن mashup\n"
        "/help - راهنما"
    )
    await update.message.reply_text(text, parse_mode="Markdown")


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "📖 *راهنما*\n\n"
        "*چطور کار می‌کنه؟*\n"
        "ربات با `librosa` کورس هر آهنگ رو تشخیص می‌ده "
        "(بخشی که انرژی و تکرار بالاست). "
        "بعد از ۴ ثانیه قبل از کورس شروع می‌کنه و تا آخر کورس می‌بره، "
        "همه رو با یه crossfade 2 ثانیه‌ای به هم وصل می‌کنه.\n\n"
        "*نکات:*\n"
        "• حداکثر ۱۰ آهنگ در هر mashup\n"
        "• فایل‌ها باید MP3 یا WAV باشن\n"
        "• حجم هر فایل max 50MB (محدودیت تلگرام)\n"
        "• پردازش بسته به تعداد آهنگ‌ها ۱-۳ دقیقه طول می‌کشه"
    )
    await update.message.reply_text(text, parse_mode="Markdown")


async def list_tracks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    session = get_session(update.effective_user.id)
    tracks = session["tracks"]
    if not tracks:
        await update.message.reply_text("📭 هنوز هیچ آهنگی اضافه نکردی.\nفایل صوتی بفرست!")
        return
    lines = [f"🎵 *آهنگ‌های آماده ({len(tracks)}/10):*\n"]
    for i, t in enumerate(tracks, 1):
        lines.append(f"{i}. {t['name']}")
    lines.append("\nبرای ساخت mashup /make بزن")
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def clear_tracks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    session = get_session(uid)
    # پاک کردن فایل‌های دانلودشده
    for t in session["tracks"]:
        try:
            Path(t["path"]).unlink(missing_ok=True)
        except Exception:
            pass
    user_sessions[uid] = {"tracks": [], "waiting": False}
    await update.message.reply_text("🗑️ لیست آهنگ‌ها پاک شد.")


async def receive_audio(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    session = get_session(uid)

    if len(session["tracks"]) >= 10:
        await update.message.reply_text(
            "⚠️ حداکثر ۱۰ آهنگ مجازه. برای ساخت mashup /make بزن یا با /clear پاک کن."
        )
        return

    audio = update.message.audio or update.message.document
    if not audio:
        return

    # بررسی نوع فایل
    fname = getattr(audio, "file_name", None) or "audio.mp3"
    if not fname.lower().endswith((".mp3", ".wav", ".ogg", ".m4a", ".flac")):
        await update.message.reply_text("⚠️ لطفاً فایل MP3 یا WAV بفرست.")
        return

    msg = await update.message.reply_text(f"⬇️ دارم دانلود می‌کنم: *{fname}*...", parse_mode="Markdown")

    try:
        file = await context.bot.get_file(audio.file_id)
        save_path = DOWNLOAD_DIR / f"{uid}_{len(session['tracks'])}_{fname}"
        await file.download_to_drive(str(save_path))

        session["tracks"].append({"name": fname, "path": str(save_path)})
        count = len(session["tracks"])

        keyboard = []
        if count >= 2:
            keyboard.append([InlineKeyboardButton("🎛️ بساز Mashup!", callback_data="make_mashup")])

        reply_markup = InlineKeyboardMarkup(keyboard) if keyboard else None
        await msg.edit_text(
            f"✅ *{fname}* اضافه شد! ({count}/10)\n\n"
            + ("آهنگ بعدی رو بفرست یا /make بزن." if count < 10 else "لیست پر شد! /make بزن."),
            parse_mode="Markdown",
            reply_markup=reply_markup,
        )
    except Exception as e:
        logger.error(f"Download error: {e}")
        await msg.edit_text("❌ خطا در دانلود. دوباره امتحان کن.")


async def make_mashup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """شروع پردازش mashup"""
    uid = update.effective_user.id
    session = get_session(uid)

    # اگر از callback button اومده
    if update.callback_query:
        await update.callback_query.answer()
        send_msg = update.callback_query.message.reply_text
    else:
        send_msg = update.message.reply_text

    tracks = session["tracks"]
    if len(tracks) < 2:
        await send_msg("⚠️ حداقل ۲ آهنگ لازمه. بفرست!")
        return

    if session.get("processing"):
        await send_msg("⏳ یه mashup داره پردازش می‌شه، صبر کن...")
        return

    session["processing"] = True
    status_msg = await send_msg(
        f"🎛️ شروع کردم! {len(tracks)} آهنگ رو پردازش می‌کنم...\n\n"
        "⏳ این کار ۱-۳ دقیقه طول می‌کشه."
    )

    async def progress_update():
        steps = [
            "🔍 دارم کورس‌ها رو پیدا می‌کنم...",
            "✂️ دارم برش می‌زنم...",
            "🎚️ دارم صداها رو تنظیم می‌کنم...",
            "🔗 دارم وصل می‌کنم...",
            "💾 دارم ذخیره می‌کنم...",
        ]
        for step in steps:
            await asyncio.sleep(15)
            try:
                await status_msg.edit_text(f"🎛️ {step}")
            except Exception:
                pass

    # پردازش در background
    loop = asyncio.get_event_loop()
    progress_task = loop.create_task(progress_update())

    try:
        track_paths = [t["path"] for t in tracks]
        track_names = [t["name"] for t in tracks]

        output_path = OUTPUT_DIR / f"mashup_{uid}.mp3"

        # پردازش در thread pool (چون librosa sync هست)
        result = await loop.run_in_executor(
            None,
            processor.create_mashup,
            track_paths,
            str(output_path),
        )

        progress_task.cancel()

        if result["success"]:
            caption = _build_caption(track_names, result["segments"])
            await status_msg.edit_text("✅ mashup آماده‌ست! دارم می‌فرستم...")
            with open(output_path, "rb") as f:
                await context.bot.send_audio(
                    chat_id=update.effective_chat.id,
                    audio=f,
                    filename="mashup.mp3",
                    caption=caption,
                    parse_mode="Markdown",
                )
            await status_msg.delete()
        else:
            await status_msg.edit_text(f"❌ خطا در پردازش:\n{result['error']}")

    except Exception as e:
        progress_task.cancel()
        logger.error(f"Mashup error: {e}", exc_info=True)
        await status_msg.edit_text(f"❌ خطا: {e}")
    finally:
        session["processing"] = False
        # پاک کردن فایل‌های موقت
        try:
            output_path.unlink(missing_ok=True)
        except Exception:
            pass


def _build_caption(names: list, segments: list) -> str:
    lines = ["🎛️ *Mashup آماده‌ست!*\n"]
    for i, (name, seg) in enumerate(zip(names, segments), 1):
        start = seg.get("start", 0)
        end = seg.get("end", 0)
        lines.append(f"{i}. {name[:30]} `[{start:.0f}s - {end:.0f}s]`")
    lines.append("\n_ساخته‌شده با Mashup Bot_")
    return "\n".join(lines)


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query.data == "make_mashup":
        await make_mashup(update, context)


# ─── اجرا ───────────────────────────────────────────────────────────────────

def main():
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("list", list_tracks))
    app.add_handler(CommandHandler("clear", clear_tracks))
    app.add_handler(CommandHandler("make", make_mashup))
    app.add_handler(MessageHandler(filters.AUDIO | filters.Document.AUDIO, receive_audio))
    app.add_handler(CallbackQueryHandler(button_handler))

    logger.info("Bot started!")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
