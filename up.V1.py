import os
import json
import urllib.error
import urllib.parse
import urllib.request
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
            inline_header = f'inline; filename="{unique_filename}"'
            att_header = f'attachment; filename="{unique_filename}"'
            bucket.upload_local_file(
                local_file=local_path,
                file_name=unique_filename,
                content_type=content_type,
                file_infos={'b2-content-disposition': inline_header}
            )
            file_url_link = f"https://stream.relexmovizone.online/file/{B2_BUCKET_NAME}/{unique_filename}"
            base_b2_download = b2_api.get_download_url_for_file_name(B2_BUCKET_NAME, unique_filename)
            sep = "&" if "?" in base_b2_download else "?"
            download_url_link = f"{base_b2_download}{sep}b2contentdisposition={urllib.parse.quote(att_header)}"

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


# ==============================================================================
# --- Website Pending Uploads Moderation Bridge -> Channel: -1005834303424 ---
# ==============================================================================
WEB_MOD_CHANNEL_ID = int(os.environ.get("WEB_MOD_CHANNEL_ID", -1005834303424))
FIREBASE_PROJECT_ID = os.environ.get("FIREBASE_PROJECT_ID", "fuck-5111c")
_FIRESTORE_BASE_URL = f"https://firestore.googleapis.com/v1/projects/{FIREBASE_PROJECT_ID}/databases/(default)/documents"
_seen_pending_doc_ids = set()
_web_mod_poller_started = False


def _fs_extract(val):
    if not isinstance(val, dict):
        return val
    if "stringValue" in val:
        return val["stringValue"]
    if "integerValue" in val:
        return int(val["integerValue"])
    if "doubleValue" in val:
        return float(val["doubleValue"])
    if "booleanValue" in val:
        return bool(val["booleanValue"])
    if "nullValue" in val:
        return None
    if "arrayValue" in val:
        return [_fs_extract(v) for v in val["arrayValue"].get("values", [])]
    if "mapValue" in val:
        return {k: _fs_extract(v) for k, v in val["mapValue"].get("fields", {}).items()}
    return None


def _fs_encode(val):
    if val is None:
        return {"nullValue": None}
    if isinstance(val, bool):
        return {"booleanValue": val}
    if isinstance(val, int):
        return {"integerValue": str(val)}
    if isinstance(val, float):
        return {"doubleValue": val}
    if isinstance(val, str):
        return {"stringValue": val}
    if isinstance(val, list):
        return {"arrayValue": {"values": [_fs_encode(x) for x in val]}}
    if isinstance(val, dict):
        return {"mapValue": {"fields": {k: _fs_encode(v) for k, v in val.items()}}}
    return {"stringValue": str(val)}


def _fs_doc_dict(doc_obj):
    return {k: _fs_extract(v) for k, v in (doc_obj.get("fields") or {}).items()}


def _fs_req(method, url, payload=None):
    raw_body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=raw_body, method=method)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=15) as resp:
        txt = resp.read().decode("utf-8")
        return json.loads(txt) if txt else {}


def _list_web_pending_docs():
    res = _fs_req("GET", f"{_FIRESTORE_BASE_URL}/pending_uploads?pageSize=50")
    out = []
    for d in res.get("documents", []):
        doc_id = (d.get("name") or "").split("/")[-1]
        if doc_id:
            out.append((doc_id, _fs_doc_dict(d)))
    return out


def _get_web_pending_doc(doc_id):
    try:
        d = _fs_req("GET", f"{_FIRESTORE_BASE_URL}/pending_uploads/{urllib.parse.quote(doc_id)}")
        if "fields" in d:
            return _fs_doc_dict(d)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    return None


def _patch_web_pending_doc(doc_id, data_dict):
    mask = "&".join(f"updateMask.fieldPaths={urllib.parse.quote(k)}" for k in data_dict.keys())
    _fs_req("PATCH", f"{_FIRESTORE_BASE_URL}/pending_uploads/{urllib.parse.quote(doc_id)}?{mask}", {
        "fields": {k: _fs_encode(v) for k, v in data_dict.items()}
    })


def _delete_web_pending_doc(doc_id):
    try:
        _fs_req("DELETE", f"{_FIRESTORE_BASE_URL}/pending_uploads/{urllib.parse.quote(doc_id)}")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise


def _publish_live_video_item(live_payload):
    _fs_req("POST", f"{_FIRESTORE_BASE_URL}/videos", {
        "fields": {k: _fs_encode(v) for k, v in live_payload.items()}
    })


def _increment_web_creator_stat(creator_uid, field_name, creator_name="", creator_photo=""):
    safe_uid = urllib.parse.quote(creator_uid)
    url = f"{_FIRESTORE_BASE_URL}/creator_stats/{safe_uid}"
    existing = {}
    cur_val = 0
    try:
        doc = _fs_req("GET", url)
        if "fields" in doc:
            existing = _fs_doc_dict(doc)
            cur_val = int(existing.get(field_name) or 0)
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise

    existing[field_name] = cur_val + 1
    if creator_name:
        existing["creatorName"] = creator_name
    if creator_photo:
        existing["creatorPhoto"] = creator_photo

    mask = "&".join(f"updateMask.fieldPaths={urllib.parse.quote(k)}" for k in existing.keys())
    _fs_req("PATCH", f"{url}?{mask}", {
        "fields": {k: _fs_encode(v) for k, v in existing.items()}
    })


def _delete_media_from_r2_and_b2(item_obj):
    storage_key = (item_obj.get("storageKey") or "").strip()
    if not storage_key:
        return

    try:
        r2_client.delete_object(Bucket=R2_BUCKET_NAME, Key=storage_key)
    except Exception as e:
        print(f"[WebMod] R2 delete error ({storage_key}): {e}")

    try:
        b2_bkt = b2_api.get_bucket_by_name(B2_BUCKET_NAME)
        versions = b2_bkt.list_file_versions(storage_key, fetch_count=10)
        for fv in versions.files:
            b2_bkt.delete_file_version(fv.id_, fv.file_name)
    except Exception as e:
        print(f"[WebMod] B2 delete error ({storage_key}): {e}")


def _build_web_mod_buttons(doc_id, data):
    buttons = []
    for p in data.get("parts") or []:
        pid = str(p.get("partId") or f"part_{p.get('partNumber', 1)}")[:20]
        label = str(p.get("title") or f"Part {p.get('partNumber', 1)}")[:20]
        buttons.append([
            Button.inline(f"✅ {label}", f"wmod:app:{doc_id[:16]}:{pid}".encode("utf-8")),
            Button.inline(f"❌ Del {label}", f"wmod:rjp:{doc_id[:16]}:{pid}".encode("utf-8")),
        ])

    for pic in data.get("photos") or []:
        pic_id = str(pic.get("picId") or f"pic_{pic.get('picNumber', 1)}")[:20]
        label = f"Pic {pic.get('picNumber', 1)}"
        buttons.append([
            Button.inline(f"✅ {label}", f"wmod:api:{doc_id[:16]}:{pic_id}".encode("utf-8")),
            Button.inline(f"❌ Del {label}", f"wmod:rji:{doc_id[:16]}:{pic_id}".encode("utf-8")),
        ])
    return buttons


def _find_pending_by_prefix(short_id):
    for full_id, d in _list_web_pending_docs():
        if full_id == short_id or full_id.startswith(short_id):
            return full_id, d
    return None, None


async def _send_pending_to_channel(doc_id, data):
    title = data.get("title", "Untitled")
    creator = data.get("uploaderName", "Creator")
    category = data.get("category", "General")
    tags = ", ".join(data.get("tags") or []) or "-"
    parts_cnt = len(data.get("parts") or [])
    pics_cnt = len(data.get("photos") or [])

    lines = [
        "🌐 **Website Upload Pending**",
        f"• **Title:** {title}",
        f"• **Creator:** {creator}",
        f"• **Category:** {category} | **Tags:** {tags}",
        f"• **Parts:** {parts_cnt} | **Pics:** {pics_cnt}",
    ]
    for p in data.get("parts") or []:
        if p.get("videoUrl"):
            lines.append(f"🎬 {p.get('title')}: `{p.get('videoUrl')}`")
    for pic in data.get("photos") or []:
        if pic.get("url"):
            lines.append(f"🖼️ Pic {pic.get('picNumber', 1)} ({pic.get('aspectRatio', 'auto')}): `{pic.get('url')}`")

    btns = _build_web_mod_buttons(doc_id, data)
    await bot.send_message(WEB_MOD_CHANNEL_ID, "\n".join(lines), buttons=btns if btns else None)


@bot.on(events.CallbackQuery(pattern=b"^wmod:"))
async def web_moderation_callback_handler(event):
    raw = event.data.decode("utf-8", errors="ignore")
    parts_cb = raw.split(":", 3)
    if len(parts_cb) != 4:
        await event.answer("Invalid callback", alert=True)
        return

    _, action, short_doc_id, short_item_id = parts_cb
    doc_id, data = await asyncio.to_thread(_find_pending_by_prefix, short_doc_id)
    if not doc_id or not data:
        await event.answer("এই আপলোডটি আগেই শেষ হয়েছে বা পাওয়া যায়নি।", alert=True)
        return

    creator_uid = str(data.get("uploaderUid") or data.get("uploaderEmail") or "official_creator").strip()
    creator_name = str(data.get("uploaderName") or "Creator").strip()
    creator_photo = str(data.get("uploaderPhoto") or "").strip()
    vid_parts = list(data.get("parts") or [])
    pic_items = list(data.get("photos") or [])

    if action in ("app", "rjp"):
        target = next(
            (x for x in vid_parts if str(x.get("partId") or f"part_{x.get('partNumber')}")[:20] == short_item_id),
            None,
        )
        if not target:
            await event.answer("এই পার্টটি আগেই প্রসেস হয়েছে।", alert=True)
            return

        vid_parts = [x for x in vid_parts if str(x.get("partId") or f"part_{x.get('partNumber')}")[:20] != short_item_id]

        if action == "rjp":
            await asyncio.to_thread(_delete_media_from_r2_and_b2, target)
            await asyncio.to_thread(_patch_web_pending_doc, doc_id, {"parts": vid_parts})
            feedback = f"❌ {target.get('title')} ডিলিট হয়েছে (R2/B2 থেকে রিমুভড)"
        else:
            await asyncio.to_thread(_publish_live_video_item, {
                "title": target.get("title") or data.get("title", "Untitled"),
                "parentTitle": data.get("title", ""),
                "description": data.get("description", ""),
                "category": data.get("category", "General"),
                "tags": data.get("tags") or [],
                "width": int(target.get("width") or 0),
                "height": int(target.get("height") or 0),
                "aspectRatio": target.get("aspectRatio") or "auto",
                "year": data.get("year", ""),
                "poster": (pic_items[0]["url"] if pic_items else data.get("poster", "icon-192.png")),
                "videoUrl": target.get("videoUrl", ""),
                "storageKey": target.get("storageKey", ""),
                "mediaType": "video",
                "parts": [target],
                "views": 0,
                "liveViews": 0,
                "isPinned": False,
                "isTrending": str(data.get("category", "")).lower() == "trending",
                "uploaderUid": creator_uid,
                "uploaderName": creator_name,
                "uploaderEmail": data.get("uploaderEmail", ""),
                "uploaderPhoto": creator_photo,
            })
            await asyncio.to_thread(_increment_web_creator_stat, creator_uid, "totalVideos", creator_name, creator_photo)
            await asyncio.to_thread(_patch_web_pending_doc, doc_id, {"parts": vid_parts})
            feedback = f"✅ {target.get('title')} Approve হয়ে লাইভ হয়েছে!"

    elif action in ("api", "rji"):
        target = next(
            (x for x in pic_items if str(x.get("picId") or f"pic_{x.get('picNumber')}")[:20] == short_item_id),
            None,
        )
        if not target:
            await event.answer("এই পিকটি আগেই প্রসেস হয়েছে।", alert=True)
            return

        pic_items = [x for x in pic_items if str(x.get("picId") or f"pic_{x.get('picNumber')}")[:20] != short_item_id]

        if action == "rji":
            await asyncio.to_thread(_delete_media_from_r2_and_b2, target)
            await asyncio.to_thread(_patch_web_pending_doc, doc_id, {"photos": pic_items})
            feedback = f"❌ {target.get('title')} ডিলিট হয়েছে (R2/B2 থেকে রিমুভড)"
        else:
            await asyncio.to_thread(_publish_live_video_item, {
                "title": target.get("title") or data.get("title", "Untitled Pic"),
                "parentTitle": data.get("title", ""),
                "description": data.get("description", ""),
                "category": data.get("category", "General"),
                "tags": data.get("tags") or [],
                "width": int(target.get("width") or 0),
                "height": int(target.get("height") or 0),
                "aspectRatio": target.get("aspectRatio") or "auto",
                "year": data.get("year", ""),
                "poster": target.get("url", "icon-192.png"),
                "videoUrl": target.get("url", ""),
                "storageKey": target.get("storageKey", ""),
                "mediaType": "photo",
                "parts": [],
                "views": 0,
                "liveViews": 0,
                "isPinned": False,
                "isTrending": str(data.get("category", "")).lower() == "trending",
                "uploaderUid": creator_uid,
                "uploaderName": creator_name,
                "uploaderEmail": data.get("uploaderEmail", ""),
                "uploaderPhoto": creator_photo,
            })
            await asyncio.to_thread(_increment_web_creator_stat, creator_uid, "totalPhotos", creator_name, creator_photo)
            await asyncio.to_thread(_patch_web_pending_doc, doc_id, {"photos": pic_items})
            feedback = f"✅ {target.get('title')} Approve হয়ে লাইভ হয়েছে!"
    else:
        await event.answer("Unknown action", alert=True)
        return

    await event.answer(feedback, alert=False)

    refreshed = await asyncio.to_thread(_get_web_pending_doc, doc_id)
    if not refreshed or (not (refreshed.get("parts") or refreshed.get("photos"))):
        await asyncio.to_thread(_delete_web_pending_doc, doc_id)
        try:
            await event.edit(buttons=None)
        except Exception:
            pass
    else:
        try:
            new_btns = _build_web_mod_buttons(doc_id, refreshed)
            await event.edit(buttons=new_btns if new_btns else None)
        except Exception:
            pass


async def _poll_web_pending_uploads():
    try:
        initial = await asyncio.to_thread(_list_web_pending_docs)
        for doc_id, _ in initial:
            _seen_pending_doc_ids.add(doc_id)
    except Exception as e:
        print(f"[WebMod] Initial poll error: {e}")

    while True:
        await asyncio.sleep(4)
        try:
            current = await asyncio.to_thread(_list_web_pending_docs)
            for doc_id, d in current:
                if doc_id not in _seen_pending_doc_ids:
                    _seen_pending_doc_ids.add(doc_id)
                    if d.get("status") == "pending":
                        await _send_pending_to_channel(doc_id, d)
        except Exception as e:
            print(f"[WebMod] Poll error: {e}")


@bot.on(events.NewMessage(incoming=True))
async def _start_web_mod_poller_on_activity(event):
    global _web_mod_poller_started
    if not _web_mod_poller_started:
        _web_mod_poller_started = True
        asyncio.create_task(_poll_web_pending_uploads())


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
    bot.loop.create_task(_poll_web_pending_uploads())
    _web_mod_poller_started = True
    bot.run_until_disconnected()
