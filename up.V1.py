import os
import json
import uuid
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
    await event.respond("Welcome! Forward any video or photo here to choose Cloudflare R2 or Backblaze B2.")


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
    if ":" not in raw_data or raw_data.startswith("wmod:"):
        return

    storage_key, msg_id_str = raw_data.split(":", 1)
    if storage_key not in ("r2", "b2") or not msg_id_str.isdigit():
        return

    original_msg = await bot.get_messages(event.chat_id, ids=int(msg_id_str))
    if not original_msg or not original_msg.media:
        await event.answer("মূল ফাইল পাওয়া যায়নি! আবার ফাইল পাঠান।", alert=True)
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
            download_url_link = f"https://www.desiboda.site/dl?url={urllib.parse.quote(file_url_link, safe='')}"
        else:
            bucket = b2_api.get_bucket_by_name(B2_BUCKET_NAME)
            inline_header = f'inline; filename="{unique_filename}"'
            bucket.upload_local_file(
                local_file=local_path,
                file_name=unique_filename,
                content_type=content_type,
                file_infos={'b2-content-disposition': inline_header}
            )
            file_url_link = f"https://stream.relexmovizone.online/file/{B2_BUCKET_NAME}/{unique_filename}"
            download_url_link = f"https://www.desiboda.site/dl?url={urllib.parse.quote(file_url_link, safe='')}"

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
    res = _fs_req("POST", f"{_FIRESTORE_BASE_URL}/videos", {
        "fields": {k: _fs_encode(v) for k, v in live_payload.items()}
    })
    return (res.get("name") or "").split("/")[-1]


def _patch_live_video_doc(live_doc_id, patch_dict):
    if not live_doc_id or not patch_dict:
        return
    mask = "&".join(f"updateMask.fieldPaths={urllib.parse.quote(k)}" for k in patch_dict.keys())
    _fs_req("PATCH", f"{_FIRESTORE_BASE_URL}/videos/{urllib.parse.quote(live_doc_id)}?{mask}", {
        "fields": {k: _fs_encode(v) for k, v in patch_dict.items()}
    })


def _delete_live_video_doc(live_doc_id):
    if not live_doc_id:
        return
    try:
        _fs_req("DELETE", f"{_FIRESTORE_BASE_URL}/videos/{urllib.parse.quote(live_doc_id)}")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise


def _list_live_videos_by_parent_title(parent_title, bundle_id=""):
    if not parent_title and not bundle_id:
        return []
    res = _fs_req("GET", f"{_FIRESTORE_BASE_URL}/videos?pageSize=100")
    matched_ids = []
    for d in res.get("documents", []):
        doc_id = (d.get("name") or "").split("/")[-1]
        fields = _fs_doc_dict(d)
        if doc_id and (
            (bundle_id and fields.get("bundleId") == bundle_id)
            or (parent_title and fields.get("parentTitle") == parent_title)
        ):
            matched_ids.append((doc_id, fields))
    return matched_ids


def _increment_web_creator_stat(creator_uid, field_name, creator_name="", creator_photo="", inc_by=1):
    if inc_by <= 0:
        return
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

    existing[field_name] = cur_val + int(inc_by)
    if creator_name:
        existing["creatorName"] = creator_name
    if creator_photo:
        existing["creatorPhoto"] = creator_photo

    mask = "&".join(f"updateMask.fieldPaths={urllib.parse.quote(k)}" for k in existing.keys())
    _fs_req("PATCH", f"{url}?{mask}", {
        "fields": {k: _fs_encode(v) for k, v in existing.items()}
    })


def _delete_media_from_r2_and_b2(item_obj):
    if not isinstance(item_obj, dict):
        return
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


def _find_pending_by_prefix(short_id):
    for full_id, d in _list_web_pending_docs():
        if full_id == short_id or full_id.startswith(short_id):
            return full_id, d
    return None, None


def _build_storage_choice_buttons(kind_code: str, short_doc: str, short_item: str):
    return [
        [
            Button.inline("☁️ Load to R2", f"wmod:st_r2:{kind_code}:{short_doc}:{short_item}".encode("utf-8")),
            Button.inline("📦 Load to B2", f"wmod:st_b2:{kind_code}:{short_doc}:{short_item}".encode("utf-8")),
        ],
        [
            Button.inline("↩️ Back", f"wmod:bk:{kind_code}:{short_doc}:{short_item}".encode("utf-8")),
        ],
    ]


def _build_bundle_all_accept_buttons(short_doc: str):
    return [
        [
            Button.inline("✅ All Accept → R2 (1 Bundle)", f"wmod:accall_r2:{short_doc}:all".encode("utf-8")),
            Button.inline("✅ All Accept → B2 (1 Bundle)", f"wmod:accall_b2:{short_doc}:all".encode("utf-8")),
        ],
        [
            Button.inline("🗑️ All Delete (Web + R2 + B2)", f"wmod:delall:{short_doc}:all".encode("utf-8")),
        ],
    ]


def _build_item_default_buttons(kind_code: str, short_doc: str, short_item: str):
    app_code = "app" if kind_code == "v" else "api"
    del_code = "rjp" if kind_code == "v" else "rji"
    return [[
        Button.inline("✅ Accept Live", f"wmod:{app_code}:{short_doc}:{short_item}".encode("utf-8")),
        Button.inline("❌ Delete", f"wmod:{del_code}:{short_doc}:{short_item}".encode("utf-8")),
    ]]


def _resolve_bundle_id(data, fallback_doc_id=""):
    existing_bundle_id = str(data.get("bundleId") or "").strip()
    if existing_bundle_id:
        return existing_bundle_id
    clean_prefix = "".join(ch for ch in str(fallback_doc_id or "") if ch.isalnum())[:12] or uuid.uuid4().hex[:8]
    return f"bundle_{clean_prefix}"


def _build_single_bundle_live_payload(
    data: dict,
    doc_id: str,
    selected_parts: list,
    selected_photos: list,
    storage_name: str,
    storage_bucket: str
):
    bundle_title = str(data.get("title") or "Untitled Bundle").strip() or "Untitled Bundle"
    bundle_id = _resolve_bundle_id(data, doc_id)
    creator_uid = str(data.get("uploaderUid") or data.get("uploaderEmail") or "official_creator").strip()
    creator_name = str(data.get("uploaderName") or "Creator").strip()
    creator_photo = str(data.get("uploaderPhoto") or "").strip()

    normalized_parts = []
    for idx, p in enumerate(selected_parts):
        if not isinstance(p, dict):
            continue
        p_copy = dict(p)
        p_copy["partNumber"] = p_copy.get("partNumber") or (idx + 1)
        p_copy["title"] = p_copy.get("title") or f"Part {p_copy['partNumber']}"
        p_copy["storageType"] = storage_name
        p_copy["storageBucket"] = storage_bucket
        normalized_parts.append(p_copy)

    normalized_photos = []
    for idx, pic in enumerate(selected_photos):
        if not isinstance(pic, dict):
            continue
        pic_copy = dict(pic)
        pic_copy["picNumber"] = pic_copy.get("picNumber") or (idx + 1)
        pic_copy["title"] = pic_copy.get("title") or f"Pic {pic_copy['picNumber']}"
        pic_copy["storageType"] = storage_name
        pic_copy["storageBucket"] = storage_bucket
        normalized_photos.append(pic_copy)

    thumb_poster_url = str(data.get("thumbnailUrl") or data.get("poster") or "").strip()
    first_pic_url = normalized_photos[0].get("url", "") if normalized_photos else ""
    first_video_url = normalized_parts[0].get("videoUrl", "") if normalized_parts else ""

    resolved_poster = (
        thumb_poster_url
        if thumb_poster_url and thumb_poster_url != "icon-192.png"
        else (first_pic_url or "icon-192.png")
    )

    gallery_urls = [
        x.get("url") for x in normalized_photos
        if isinstance(x, dict) and x.get("url")
    ]

    primary_media_url = first_video_url or first_pic_url or resolved_poster
    primary_storage_key = (
        (normalized_parts[0].get("storageKey") if normalized_parts else "")
        or (normalized_photos[0].get("storageKey") if normalized_photos else "")
        or str(data.get("thumbnailStorageKey") or "")
    )

    first_dims = normalized_parts[0] if normalized_parts else (normalized_photos[0] if normalized_photos else {})

    return {
        "title": bundle_title,
        "bundleTitle": bundle_title,
        "parentTitle": bundle_title,
        "bundleId": bundle_id,
        "isBundle": True,
        "description": data.get("description", ""),
        "category": data.get("category", "General"),
        "tags": data.get("tags") or [],
        "width": int(first_dims.get("width") or 0),
        "height": int(first_dims.get("height") or 0),
        "aspectRatio": first_dims.get("aspectRatio") or "auto",
        "year": data.get("year", ""),
        "poster": resolved_poster,
        "thumbnailUrl": resolved_poster,
        "defaultUrl": first_video_url or primary_media_url,
        "videoUrl": primary_media_url,
        "storageKey": primary_storage_key,
        "storageType": storage_name,
        "storageBucket": storage_bucket,
        "mediaType": "bundle",
        "parts": normalized_parts,
        "photos": normalized_photos,
        "videoCount": len(normalized_parts),
        "photoCount": len(normalized_photos),
        "galleryPosters": gallery_urls,
        "views": 0,
        "liveViews": 0,
        "isPinned": False,
        "isTrending": str(data.get("category", "")).lower() == "trending",
        "uploaderUid": creator_uid,
        "uploaderName": creator_name,
        "uploaderEmail": data.get("uploaderEmail", ""),
        "uploaderPhoto": creator_photo,
        "emailVerified": True,
        "isVerifiedUser": True,
    }


async def _publish_or_merge_into_single_bundle(
    doc_id: str,
    data: dict,
    added_parts: list,
    added_photos: list,
    storage_name: str,
    storage_bucket: str
):
    bundle_id = _resolve_bundle_id(data, doc_id)
    bundle_title = str(data.get("title") or "Untitled Bundle").strip()
    published_live_refs = list(data.get("publishedLiveItems") or [])

    existing_live_doc_id = ""
    for ref in published_live_refs:
        if isinstance(ref, dict) and ref.get("id"):
            existing_live_doc_id = str(ref["id"])
            break

    if not existing_live_doc_id:
        matched = await asyncio.to_thread(_list_live_videos_by_parent_title, bundle_title, bundle_id)
        if matched:
            existing_live_doc_id = matched[0][0]

    if existing_live_doc_id:
        try:
            cur_live = _fs_doc_dict(
                await asyncio.to_thread(
                    _fs_req,
                    "GET",
                    f"{_FIRESTORE_BASE_URL}/videos/{urllib.parse.quote(existing_live_doc_id)}"
                )
            )
        except Exception:
            cur_live = {}

        merged_parts = list(cur_live.get("parts") or []) + list(added_parts or [])
        merged_photos = list(cur_live.get("photos") or []) + list(added_photos or [])
        merged_data = dict(data)
        merged_data["bundleId"] = bundle_id

        updated_payload = _build_single_bundle_live_payload(
            merged_data,
            doc_id,
            merged_parts,
            merged_photos,
            storage_name,
            storage_bucket
        )
        await asyncio.to_thread(_patch_live_video_doc, existing_live_doc_id, updated_payload)
        return existing_live_doc_id, bundle_id

    live_payload = _build_single_bundle_live_payload(
        data,
        doc_id,
        added_parts,
        added_photos,
        storage_name,
        storage_bucket
    )
    created_id = await asyncio.to_thread(_publish_live_video_item, live_payload)
    if created_id:
        published_live_refs.append({
            "id": created_id,
            "bundleId": bundle_id,
            "storageKey": live_payload.get("storageKey", "")
        })
        await asyncio.to_thread(_patch_web_pending_doc, doc_id, {
            "bundleId": bundle_id,
            "publishedLiveItems": published_live_refs
        })
    return created_id, bundle_id


def _download_remote_video_to_temp(v_url: str, temp_path: str):
    req = urllib.request.Request(v_url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=45) as resp, open(temp_path, "wb") as out:
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)


async def _send_video_part_to_channel(v_url: str, caption: str, btns):
    clean_url = str(v_url or "").strip()
    if not clean_url:
        return

    if clean_url.lower().startswith("blob:"):
        await bot.send_message(
            WEB_MOD_CHANNEL_ID,
            f"{caption}\n⚠️ **ভিডিওটি ব্রাউজার `blob:` লিংকে আছে, সরাসরি ডাউনলোড করা যাচ্ছে না:**\n`{clean_url}`",
            buttons=btns
        )
        return

    parsed = urllib.parse.urlparse(clean_url)
    ext = os.path.splitext(parsed.path)[1].lower()
    if ext not in (".mp4", ".mkv", ".webm", ".mov", ".avi"):
        ext = ".mp4"
    temp_vid_path = f"temp_mod_vid_{uuid.uuid4().hex[:10]}{ext}"

    try:
        await asyncio.to_thread(_download_remote_video_to_temp, clean_url, temp_vid_path)
        if os.path.exists(temp_vid_path) and os.path.getsize(temp_vid_path) > 0:
            await bot.send_file(
                WEB_MOD_CHANNEL_ID,
                temp_vid_path,
                caption=caption,
                buttons=btns,
                supports_streaming=True
            )
            return
    except Exception as e:
        print(f"[WebMod] video download/send_file error ({clean_url}): {e}")
    finally:
        if os.path.exists(temp_vid_path):
            try:
                os.remove(temp_vid_path)
            except Exception:
                pass

    try:
        await bot.send_file(
            WEB_MOD_CHANNEL_ID,
            clean_url,
            caption=caption,
            buttons=btns,
            supports_streaming=True
        )
    except Exception as e2:
        print(f"[WebMod] direct URL send_file fallback error ({clean_url}): {e2}")
        await bot.send_message(
            WEB_MOD_CHANNEL_ID,
            f"{caption}\n⚠️ সরাসরি ভিডিও প্লেয়ারে লোড হয়নি (`{e2}`):\n`{clean_url}`",
            buttons=btns
        )


async def _send_pending_to_channel(doc_id, data):
    title = data.get("title", "Untitled")
    creator = data.get("uploaderName", "Creator")
    category = data.get("category", "General")
    tags = ", ".join(data.get("tags") or []) or "-"
    short_doc = str(doc_id)[:16]
    total_vids = len(data.get("parts") or [])
    total_pics = len(data.get("photos") or [])

    header_text = (
        f"🌐 **Website Upload Pending (1 Bundle)**\n"
        f"• **Title:** {title}\n"
        f"• **Creator:** {creator}\n"
        f"• **Bundle Media:** {total_vids} Videos • {total_pics} Pics\n"
        f"• **Category:** {category} | **Tags:** {tags}"
    )
    await bot.send_message(WEB_MOD_CHANNEL_ID, header_text)

    thumb_url = (data.get("thumbnailUrl") or data.get("poster") or "").strip()
    if thumb_url and thumb_url != "icon-192.png":
        try:
            await bot.send_file(
                WEB_MOD_CHANNEL_ID,
                thumb_url,
                caption=f"🖼️ **16:9 Thumbnail** ({title})"
            )
        except Exception as e:
            print(f"[WebMod] send_file thumbnail error: {e}")

    for idx, p in enumerate(data.get("parts") or []):
        v_url = p.get("videoUrl")
        if not v_url:
            continue
        pid = str(p.get("partId") or f"part_{p.get('partNumber', idx + 1)}")[:20]
        p_title = str(p.get("title") or f"Part {p.get('partNumber', idx + 1)}")
        btns = _build_item_default_buttons("v", short_doc, pid)
        caption = f"🎬 **{p_title}** ({title})"
        await _send_video_part_to_channel(v_url, caption, btns)

    for idx, pic in enumerate(data.get("photos") or []):
        pic_url = pic.get("url")
        if not pic_url:
            continue
        pic_id = str(pic.get("picId") or f"pic_{pic.get('picNumber', idx + 1)}")[:20]
        pic_label = f"Pic {pic.get('picNumber', idx + 1)}"
        btns = _build_item_default_buttons("i", short_doc, pic_id)
        caption = f"🖼️ **{pic_label}** ({title})"
        try:
            await bot.send_file(WEB_MOD_CHANNEL_ID, pic_url, caption=caption, buttons=btns)
        except Exception as e:
            print(f"[WebMod] send_file photo error: {e}")
            await bot.send_message(WEB_MOD_CHANNEL_ID, f"{caption}\n`{pic_url}`", buttons=btns)

    await bot.send_message(
        WEB_MOD_CHANNEL_ID,
        f"📦 **পুরো বান্ডেল কন্ট্রোল** ({title})\nসব ভিডিও ও পিক **একটিমাত্র বান্ডেল** হিসেবে লাইভ করতে **All Accept** চাপুন, অথবা সব ডিলিট করতে **All Delete** চাপুন।",
        buttons=_build_bundle_all_accept_buttons(short_doc)
    )


async def _execute_all_delete(doc_id, data):
    parent_title = str(data.get("title") or "").strip()
    bundle_id = str(data.get("bundleId") or "").strip()

    for p in (data.get("parts") or []):
        await asyncio.to_thread(_delete_media_from_r2_and_b2, p)

    for pic in (data.get("photos") or []):
        await asyncio.to_thread(_delete_media_from_r2_and_b2, pic)

    thumb_key = str(data.get("thumbnailStorageKey") or "").strip()
    if thumb_key:
        await asyncio.to_thread(_delete_media_from_r2_and_b2, {"storageKey": thumb_key})

    for live_doc_id, live_fields in (data.get("publishedLiveItems") or []):
        if isinstance(live_fields, dict):
            await asyncio.to_thread(_delete_media_from_r2_and_b2, live_fields)
        if live_doc_id:
            await asyncio.to_thread(_delete_live_video_doc, live_doc_id)

    matched_live = await asyncio.to_thread(_list_live_videos_by_parent_title, parent_title, bundle_id)
    for live_doc_id, live_fields in matched_live:
        await asyncio.to_thread(_delete_media_from_r2_and_b2, live_fields)
        await asyncio.to_thread(_delete_live_video_doc, live_doc_id)

    await asyncio.to_thread(_delete_web_pending_doc, doc_id)


@bot.on(events.CallbackQuery(pattern=b"^wmod:"))
async def web_moderation_callback_handler(event):
    raw = event.data.decode("utf-8", errors="ignore")
    parts_cb = raw.split(":")
    if len(parts_cb) < 4:
        await event.answer("Invalid callback", alert=True)
        return

    action = parts_cb[1]
    if action == "done":
        await event.answer("প্রসেস সম্পন্ন হয়েছে।", alert=False)
        return

    if action in ("accall_r2", "accall_b2"):
        chosen_storage_key = "r2" if action == "accall_r2" else "b2"
        chosen_storage_name = "Cloudflare R2" if chosen_storage_key == "r2" else "Backblaze B2"
        chosen_bucket = R2_BUCKET_NAME if chosen_storage_key == "r2" else B2_BUCKET_NAME
        short_doc_id = parts_cb[2]

        doc_id, data = await asyncio.to_thread(_find_pending_by_prefix, short_doc_id)
        if not doc_id or not data:
            await event.answer("এই বান্ডেলটি আগেই প্রসেস হয়েছে।", alert=True)
            return

        all_parts = list(data.get("parts") or [])
        all_photos = list(data.get("photos") or [])
        if not all_parts and not all_photos:
            await asyncio.to_thread(_delete_web_pending_doc, doc_id)
            await event.answer("বান্ডেলে কোনো ফাইল অবশিষ্ট নেই।", alert=True)
            return

        bundle_title = str(data.get("title") or "Untitled Bundle").strip() or "Untitled Bundle"
        creator_uid = str(data.get("uploaderUid") or data.get("uploaderEmail") or "official_creator").strip()
        creator_name = str(data.get("uploaderName") or "Creator").strip()
        creator_photo = str(data.get("uploaderPhoto") or "").strip()

        live_id, b_id = await _publish_or_merge_into_single_bundle(
            doc_id,
            data,
            all_parts,
            all_photos,
            chosen_storage_name,
            chosen_bucket
        )

        if all_parts:
            await asyncio.to_thread(_increment_web_creator_stat, creator_uid, "totalVideos", creator_name, creator_photo, len(all_parts))
        if all_photos:
            await asyncio.to_thread(_increment_web_creator_stat, creator_uid, "totalPhotos", creator_name, creator_photo, len(all_photos))

        await asyncio.to_thread(_patch_web_pending_doc, doc_id, {
            "parts": [],
            "photos": [],
            "status": "approved",
            "bundleId": b_id
        })
        await asyncio.to_thread(_delete_web_pending_doc, doc_id)

        await event.answer(
            f"✅ ১টি বান্ডেল হিসেবে ({len(all_parts)} Video, {len(all_photos)} Pic) লাইভ হয়েছে!",
            alert=True
        )
        try:
            detailed_status_msg = (
                f"🎉 **Congratulations! বান্ডেল সফলভাবে লাইভ হয়েছে!**\n\n"
                f"⚠️ **Attention:** নিচের আপডেটগুলো ওয়েবসাইট ডাটাবেজে (Firestore) সংযুক্ত হয়েছে:\n"
                f"• **Bundle Title:** {bundle_title}\n"
                f"• **Creator:** {creator_name}\n"
                f"• **Storage Selected:** {chosen_storage_name} (`{chosen_bucket}`)\n"
                f"• **Bundle Structure:** ১টি Single Bundle (`isBundle: True`)\n"
                f"• **Included Media:** 🎬 **{len(all_parts)}** Videos • 🖼️ **{len(all_photos)}** Pics\n"
                f"• **Bundle ID:** `{b_id}`\n"
                f"• **Live Doc ID:** `{live_id}`\n"
                f"• **Pending Queue:** `pending_uploads` থেকে ক্লিয়ার করা হয়েছে"
            )
            await event.edit(
                detailed_status_msg,
                buttons=[[Button.inline(f"✅ লাইভ সম্পন্ন ({chosen_storage_name})", b"wmod:done")]]
            )
        except Exception:
            pass
        return

    if action == "delall":
        short_doc_id = parts_cb[2]
        doc_id, data = await asyncio.to_thread(_find_pending_by_prefix, short_doc_id)
        if not doc_id or not data:
            await event.answer("এই ফাইলটি আগেই ডিলিট হয়েছে।", alert=True)
            return

        await _execute_all_delete(doc_id, data)
        await event.answer("🗑️ সব ভিডিও, থাম্বনেইল ও পিক একসাথে ডিলিট হয়েছে!", alert=True)
        try:
            await event.edit("🗑️ **সব ফাইল (ভিডিও, থাম্বনেইল ও সাধারণ পিক) ওয়েবসাইট, R2 ও B2 থেকে ডিলিট করা হয়েছে!**", buttons=[])
        except Exception:
            pass
        return

    if action in ("app", "api"):
        kind_code = "v" if action == "app" else "i"
        short_doc_id = parts_cb[2]
        short_item_id = parts_cb[3]
        await event.answer("নির্দেশনা: ফাইলটি R2 নাকি B2-এ লোড দেবেন সিলেক্ট করুন।", alert=False)
        try:
            await event.edit(
                buttons=_build_storage_choice_buttons(kind_code, short_doc_id, short_item_id)
            )
        except Exception:
            pass
        return

    if action == "bk":
        kind_code = parts_cb[2]
        short_doc_id = parts_cb[3]
        short_item_id = parts_cb[4] if len(parts_cb) > 4 else ""
        await event.answer("ফিরে আসা হয়েছে।", alert=False)
        try:
            await event.edit(
                buttons=_build_item_default_buttons(kind_code, short_doc_id, short_item_id)
            )
        except Exception:
            pass
        return

    if action in ("st_r2", "st_b2") and len(parts_cb) >= 5:
        chosen_storage_key = "r2" if action == "st_r2" else "b2"
        chosen_storage_name = "Cloudflare R2" if chosen_storage_key == "r2" else "Backblaze B2"
        chosen_bucket = R2_BUCKET_NAME if chosen_storage_key == "r2" else B2_BUCKET_NAME
        kind_code = parts_cb[2]
        short_doc_id = parts_cb[3]
        short_item_id = parts_cb[4]
        effective_action = "app" if kind_code == "v" else "api"
    else:
        effective_action = action
        short_doc_id = parts_cb[2]
        short_item_id = parts_cb[3]
        chosen_storage_key = ""
        chosen_storage_name = ""
        chosen_bucket = ""

    doc_id, data = await asyncio.to_thread(_find_pending_by_prefix, short_doc_id)
    if not doc_id or not data:
        await event.answer("এই আইটেমটি আগেই প্রসেস হয়েছে বা পাওয়া যায়নি।", alert=True)
        return

    creator_uid = str(data.get("uploaderUid") or data.get("uploaderEmail") or "official_creator").strip()
    creator_name = str(data.get("uploaderName") or "Creator").strip()
    creator_photo = str(data.get("uploaderPhoto") or "").strip()
    vid_parts = list(data.get("parts") or [])
    pic_items = list(data.get("photos") or [])

    if effective_action in ("app", "rjp"):
        target = next(
            (x for x in vid_parts if str(x.get("partId") or f"part_{x.get('partNumber')}")[:20] == short_item_id),
            None,
        )
        if not target:
            await event.answer("এই পার্টটি আগেই প্রসেস হয়েছে।", alert=True)
            return

        vid_parts = [x for x in vid_parts if str(x.get("partId") or f"part_{x.get('partNumber')}")[:20] != short_item_id]

        if effective_action == "rjp":
            await asyncio.to_thread(_delete_media_from_r2_and_b2, target)
            await asyncio.to_thread(_patch_web_pending_doc, doc_id, {"parts": vid_parts})
            feedback = f"❌ {target.get('title')} ডিলিট হয়েছে!"
        else:
            _, b_id = await _publish_or_merge_into_single_bundle(
                doc_id,
                data,
                [target],
                [],
                chosen_storage_name,
                chosen_bucket
            )
            await asyncio.to_thread(_increment_web_creator_stat, creator_uid, "totalVideos", creator_name, creator_photo, 1)
            await asyncio.to_thread(_patch_web_pending_doc, doc_id, {
                "parts": vid_parts,
                "bundleId": b_id
            })
            feedback = f"✅ {target.get('title')} [{chosen_storage_name}] বান্ডেলে যুক্ত হয়ে লাইভ হয়েছে!"

    elif effective_action in ("api", "rji"):
        target = next(
            (x for x in pic_items if str(x.get("picId") or f"pic_{x.get('picNumber')}")[:20] == short_item_id),
            None,
        )
        if not target:
            await event.answer("এই পিকটি আগেই প্রসেস হয়েছে।", alert=True)
            return

        pic_items = [x for x in pic_items if str(x.get("picId") or f"pic_{x.get('picNumber')}")[:20] != short_item_id]

        if effective_action == "rji":
            await asyncio.to_thread(_delete_media_from_r2_and_b2, target)
            await asyncio.to_thread(_patch_web_pending_doc, doc_id, {"photos": pic_items})
            feedback = f"❌ {target.get('title') or 'Pic'} ডিলিট হয়েছে!"
        else:
            _, b_id = await _publish_or_merge_into_single_bundle(
                doc_id,
                data,
                [],
                [target],
                chosen_storage_name,
                chosen_bucket
            )
            await asyncio.to_thread(_increment_web_creator_stat, creator_uid, "totalPhotos", creator_name, creator_photo, 1)
            await asyncio.to_thread(_patch_web_pending_doc, doc_id, {
                "photos": pic_items,
                "bundleId": b_id
            })
            feedback = f"✅ {target.get('title') or 'Pic'} [{chosen_storage_name}] বান্ডেলে যুক্ত হয়ে লাইভ হয়েছে!"
    else:
        await event.answer("Unknown action", alert=True)
        return

    await event.answer(feedback, alert=False)

    try:
        if effective_action in ("app", "api"):
            done_label = f"✅ বান্ডেলে লাইভ ({chosen_storage_name})"
        else:
            done_label = "❌ ডিলিট করা হয়েছে"
        await event.edit(buttons=[[Button.inline(done_label, b"wmod:done")]])
    except Exception:
        pass

    refreshed = await asyncio.to_thread(_get_web_pending_doc, doc_id)
    if not refreshed or (not (refreshed.get("parts") or refreshed.get("photos"))):
        await asyncio.to_thread(_delete_web_pending_doc, doc_id)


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
