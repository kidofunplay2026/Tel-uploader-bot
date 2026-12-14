import os
import pymongo
from telethon import TelegramClient, events, Button
from telethon.tl.types import DocumentAttributeFilename
from datetime import datetime, timezone
import boto3
from http.server import HTTPServer, BaseHTTPRequestHandler
import threading
import asyncio

# --- B2SDK Native Import ---
from b2sdk.v2 import InMemoryAccountInfo, B2Api

# --- Credentials (প্রয়োজনে Environment Variable ব্যবহার করুন) ---
API_ID = int(os.environ.get("API_ID", 30908660))
API_HASH = os.environ.get("API_HASH", "ee861ae49daea1486f10d3a45a1b3ea9")
BOT_TOKEN = os.environ.get("BOT_TOKEN", "8955533459:AAFzfwKN6bhynCF5fJ4s5x6RQcbfpFk_lZ0")

# --- Cloudflare R2 Setup ---
R2_ENDPOINT = os.environ.get("R2_ENDPOINT", "https://1d019a88777f3e5ea2f04de9974f028d.r2.cloudflarestorage.com")
R2_ACCESS_KEY_ID = os.environ.get("R2_ACCESS_KEY_ID", "ae9ff2ee5a83fd4f6d3db75297c0a76b")
R2_SECRET_ACCESS_KEY = os.environ.get("R2_SECRET_ACCESS_KEY", "4b27c68e8e1599885cffe25e7d41217d2fae82e85a41aa02f0756d574d79ee87")
R2_BUCKET_NAME = os.environ.get("R2_BUCKET_NAME", "relax-movizone-bucket")
R2_PUBLIC_DOMAIN = os.environ.get("R2_PUBLIC_DOMAIN", "https://pub-ee66f5d697d3475a99079f1a9c567f66.r2.dev")

r2_client = boto3.client(
    's3',
    endpoint_url=R2_ENDPOINT,
    aws_access_key_id=R2_ACCESS_KEY_ID,
    aws_secret_access_key=R2_SECRET_ACCESS_KEY,
    region_name='auto'
)

# --- Backblaze B2 Native Setup ---
B2_KEY_ID = os.environ.get("B2_KEY_ID", "29877a5de96a")
B2_APPLICATION_KEY = os.environ.get("B2_APPLICATION_KEY", "005a048d4b285a1f41fbbbaca9045b256939f298dc")
B2_BUCKET_NAME = os.environ.get("B2_BUCKET_NAME", "relex-movi-zone-Bucket")

info = InMemoryAccountInfo()
b2_api = B2Api(info)
b2_api.authorize_account("production", B2_KEY_ID, B2_APPLICATION_KEY)

# --- MongoDB Setup ---
MONGODB_URI = os.environ.get(
    'MONGODB_URI',
    "mongodb+srv://tafsiralam2023_db_user:CUoWA0xoA8lzlXJQ@cluster0.k0uslgi.mongodb.net/"
)

client = pymongo.MongoClient(MONGODB_URI)
db = client['uploader_bot_db']
files_collection = db['files']
counters_collection = db['counters']

bot = TelegramClient('bot_session', API_ID, API_HASH).start(bot_token=BOT_TOKEN)


def get_next_sequence_value(sequence_name: str) -> int:
    sequence_document = counters_collection.find_one_and_update(
        {'_id': sequence_name},
        {'$inc': {'sequence_value': 1}},
        return_document=pymongo.ReturnDocument.AFTER,
        upsert=True
    )
    return sequence_document['sequence_value']


def get_file_extension_and_mime(message) -> tuple[str, str]:
    """ফাইল, ছবি বা ভিডিও থেকে সঠিক এক্সটেনশন এবং Content-Type বের করে।"""
    ext = ""
    mime_type = ""

    # সরাসরি পাঠানো Photo হলে
    if getattr(message, "photo", None):
        return ".jpg", "image/jpeg"

    doc = getattr(message.media, "document", None)
    if doc:
        mime_type = getattr(doc, "mime_type", "") or ""
        if doc.attributes:
            for attr in doc.attributes:
                if isinstance(attr, DocumentAttributeFilename) and attr.file_name:
                    detected_ext = os.path.splitext(attr.file_name)[1].strip()
                    if detected_ext:
                        ext = detected_ext
                        break

    # এক্সটেনশন না পাওয়া গেলে mime_type থেকে নির্ধারণ
    if not ext and mime_type:
        m = mime_type.lower()
        if "jpeg" in m or "jpg" in m:
            ext = ".jpg"
        elif "png" in m:
            ext = ".png"
        elif "webp" in m:
            ext = ".webp"
        elif "gif" in m:
            ext = ".gif"
        elif "matroska" in m or "x-matroska" in m:
            ext = ".mkv"
        elif "mp4" in m:
            ext = ".mp4"
        elif "webm" in m:
            ext = ".webm"
        elif "quicktime" in m:
            ext = ".mov"
        elif "x-msvideo" in m or "avi" in m:
            ext = ".avi"

    # শেষ ফলব্যাক হিসেবে .mp4
    if not ext:
        ext = ".mp4"

    ext_lower = ext.lower()
    if ext_lower in (".jpg", ".jpeg"):
        content_type = "image/jpeg"
    elif ext_lower == ".png":
        content_type = "image/png"
    elif ext_lower == ".webp":
        content_type = "image/webp"
    elif ext_lower == ".gif":
        content_type = "image/gif"
    elif ext_lower == ".mkv":
        content_type = "video/x-matroska"
    elif ext_lower == ".webm":
        content_type = "video/webm"
    elif ext_lower == ".mov":
        content_type = "video/quicktime"
    elif ext_lower == ".avi":
        content_type = "video/x-msvideo"
    else:
        content_type = mime_type if mime_type else "video/mp4"

    return ext, content_type


@bot.on(events.NewMessage(pattern='/start'))
async def start_handler(event):
    await event.respond("Welcome! Forward any large movie/video here to upload to Cloudflare R2 or Backblaze B2.")


@bot.on(events.NewMessage(incoming=True))
async def media_handler(event):
    if not event.media:
        return

    msg_id = event.message.id
    buttons = [
        [
            Button.inline("☁️ Cloudflare R2", f"r2:{msg_id}".encode("utf-8")),
            Button.inline("📦 Backblaze B2", f"b2:{msg_id}".encode("utf-8")),
        ]
    ]

    await event.respond(
        "📥 **ফাইল পাওয়া গেছে!** কোথায় আপলোড করবেন সিলেক্ট করুন:",
        buttons=buttons,
        reply_to=msg_id
    )


@bot.on(events.CallbackQuery)
async def callback_handler(event):
    raw_data = event.data.decode("utf-8", errors="ignore")
    if ":" not in raw_data:
        return

    storage_key, msg_id_str = raw_data.split(":", 1)
    if storage_key not in ("r2", "b2") or not msg_id_str.isdigit():
        return

    original_msg = await bot.get_messages(event.chat_id, ids=int(msg_id_str))
    if not original_msg or not original_msg.media:
        await event.answer("মূল ফাইল পাওয়া যায়নি! আবার ভিডিও ফরোয়ার্ড করুন।", alert=True)
        return

    storage_name = "Cloudflare R2" if storage_key == "r2" else "Backblaze B2"
    status_msg = await event.edit(
        f"🚀 ব্যাকগ্রাউন্ডে ফাইল ডাউনলোড ও **{storage_name}**-এ আপলোড শুরু হয়েছে..."
    )

    asyncio.create_task(
        process_upload_task(original_msg, storage_key, storage_name, event.chat_id, status_msg.id)
    )


async def process_upload_task(original_msg, storage_key: str, storage_name: str, chat_id: int, message_id: int):
    local_path = None
    try:
        global_file_id = get_next_sequence_value('global_file_id')
        file_extension, content_type = get_file_extension_and_mime(original_msg)

        unique_filename = f"movie_{global_file_id}{file_extension}"
        local_path = f"temp_{unique_filename}"

        # চংক আকারে টেলিগ্রাম থেকে ফাইল ডাউনলোড
        with open(local_path, 'wb') as f:
            async for chunk in bot.iter_download(original_msg.media, chunk_size=256 * 1024):
                f.write(chunk)

        if storage_key == "r2":
            extra_args = {
                'ContentType': content_type,
                'ContentDisposition': 'inline'
            }
            r2_client.upload_file(local_path, R2_BUCKET_NAME, unique_filename, ExtraArgs=extra_args)
            file_url_link = f"{R2_PUBLIC_DOMAIN.rstrip('/')}/{unique_filename}"
            download_url_link = f"{file_url_link}?download=1"
        else:
            bucket = b2_api.get_bucket_by_name(B2_BUCKET_NAME)
            bucket.upload_local_file(
                local_file=local_path,
                file_name=unique_filename,
                content_type=content_type,
                file_infos={'b2-content-disposition': f'attachment; filename="{unique_filename}"'}
            )
            file_url_link = f"https://stream.relexmovizone.online/file/{B2_BUCKET_NAME}/{unique_filename}"
            download_url_link = b2_api.get_download_url_for_file_name(B2_BUCKET_NAME, unique_filename)

        files_collection.insert_one({
            '_id': global_file_id,
            'file_name': unique_filename,
            'content_type': content_type,
            'storage_type': storage_name,
            'file_url': file_url_link,
            'download_url': download_url_link,
            'created_at': datetime.now(timezone.utc)
        })

        await bot.edit_message(
            chat_id,
            message_id,
            f"✅ **Uploaded to {storage_name}!**\n\n🆔 **ID:** `{global_file_id}`\n🔗 **Link:**\n`{file_url_link}`\n\n⬇️ **Download Link:**\n`{download_url_link}`"
        )
    except Exception as e:
        print(f"Error: {e}")
        try:
            await bot.edit_message(chat_id, message_id, f"❌ আপলোড ব্যর্থ: {e}")
        except Exception:
            pass
    finally:
        if local_path and os.path.exists(local_path):
            try:
                os.remove(local_path)
            except Exception:
                pass


class SimpleHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is running!")

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))

    def run_server():
        server = HTTPServer(('0.0.0.0', port), SimpleHandler)
        server.serve_forever()

    threading.Thread(target=run_server, daemon=True).start()
    print(f"HTTP Server started on port {port}")
    print("Bot is starting...")
    bot.run_until_disconnected()
