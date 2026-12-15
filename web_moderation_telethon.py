import asyncio
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from telethon import events, Button


def _extract_firestore_value(val):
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
        return [_extract_firestore_value(v) for v in val["arrayValue"].get("values", [])]
    if "mapValue" in val:
        fields = val["mapValue"].get("fields", {})
        return {k: _extract_firestore_value(v) for k, v in fields.items()}
    return None


def _to_firestore_value(val):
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
        return {"arrayValue": {"values": [_to_firestore_value(x) for x in val]}}
    if isinstance(val, dict):
        return {"mapValue": {"fields": {k: _to_firestore_value(v) for k, v in val.items()}}}
    return {"stringValue": str(val)}


def _doc_to_dict(doc_obj):
    fields = doc_obj.get("fields", {})
    out = {}
    for k, v in fields.items():
        out[k] = _extract_firestore_value(v)
    return out


class WebUploadBridge:
    def __init__(self, bot, project_id, admin_chat_id, r2_client=None, r2_bucket="", b2_api=None, b2_bucket=""):
        self.bot = bot
        self.project_id = project_id
        self.admin_chat_id = int(admin_chat_id) if str(admin_chat_id).lstrip("-").isdigit() else admin_chat_id
        self.r2_client = r2_client
        self.r2_bucket = r2_bucket
        self.b2_api = b2_api
        self.b2_bucket = b2_bucket
        self.base_url = f"https://firestore.googleapis.com/v1/projects/{project_id}/databases/(default)/documents"
        self.seen_docs = set()

    def _http_request(self, method, url, payload=None):
        data_bytes = None
        if payload is not None:
            data_bytes = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data_bytes, method=method)
        req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}

    def list_pending_uploads(self):
        url = f"{self.base_url}/pending_uploads?pageSize=50"
        res = self._http_request("GET", url)
        items = []
        for doc in res.get("documents", []):
            name = doc.get("name", "")
            doc_id = name.split("/")[-1] if name else ""
            if doc_id:
                items.append((doc_id, _doc_to_dict(doc)))
        return items

    def get_pending_doc(self, doc_id):
        url = f"{self.base_url}/pending_uploads/{urllib.parse.quote(doc_id)}"
        try:
            doc = self._http_request("GET", url)
            if "fields" in doc:
                return _doc_to_dict(doc)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise
        return None

    def patch_pending_doc(self, doc_id, data_dict):
        mask_paths = [f"updateMask.fieldPaths={urllib.parse.quote(k)}" for k in data_dict.keys()]
        qs = "&".join(mask_paths)
        url = f"{self.base_url}/pending_uploads/{urllib.parse.quote(doc_id)}?{qs}"
        body = {"fields": {k: _to_firestore_value(v) for k, v in data_dict.items()}}
        return self._http_request("PATCH", url, body)

    def delete_pending_doc(self, doc_id):
        url = f"{self.base_url}/pending_uploads/{urllib.parse.quote(doc_id)}"
        try:
            self._http_request("DELETE", url)
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise

    def create_live_video_doc(self, live_payload):
        url = f"{self.base_url}/videos"
        body = {"fields": {k: _to_firestore_value(v) for k, v in live_payload.items()}}
        return self._http_request("POST", url, body)

    def increment_creator_stat(self, creator_uid, field_name, creator_name="", creator_photo=""):
        safe_id = urllib.parse.quote(creator_uid)
        url = f"{self.base_url}/creator_stats/{safe_id}"
        current_val = 0
        existing = {}
        try:
            doc = self._http_request("GET", url)
            if "fields" in doc:
                existing = _doc_to_dict(doc)
                current_val = int(existing.get(field_name) or 0)
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise

        existing[field_name] = current_val + 1
        if creator_name:
            existing["creatorName"] = creator_name
        if creator_photo:
            existing["creatorPhoto"] = creator_photo

        paths = [f"updateMask.fieldPaths={urllib.parse.quote(k)}" for k in existing.keys()]
        patch_url = f"{url}?{'&'.join(paths)}"
        body = {"fields": {k: _to_firestore_value(v) for k, v in existing.items()}}
        return self._http_request("PATCH", patch_url, body)

    def delete_from_r2_and_b2(self, item_dict):
        storage_key = (item_dict.get("storageKey") or "").strip()
        if not storage_key:
            return

        # Cloudflare R2 Delete
        if self.r2_client and self.r2_bucket:
            try:
                self.r2_client.delete_object(Bucket=self.r2_bucket, Key=storage_key)
            except Exception as e:
                print(f"[WebMod] R2 delete error ({storage_key}): {e}")

        # Backblaze B2 Delete
        if self.b2_api and self.b2_bucket:
            try:
                b2_bkt = self.b2_api.get_bucket_by_name(self.b2_bucket)
                versions = b2_bkt.list_file_versions(storage_key, fetch_count=10)
                for fv in versions.files:
                    b2_bkt.delete_file_version(fv.id_, fv.file_name)
            except Exception as e:
                print(f"[WebMod] B2 delete error ({storage_key}): {e}")

    def build_buttons(self, doc_id, data):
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

    def _find_doc_by_prefix(self, short_id):
        for full_id, d in self.list_pending_uploads():
            if full_id == short_id or full_id.startswith(short_id):
                return full_id, d
        return None, None

    async def send_pending_card(self, doc_id, data):
        if not self.admin_chat_id:
            return
        title = data.get("title", "Untitled")
        creator = data.get("uploaderName", "Creator")
        category = data.get("category", "General")
        tags = ", ".join(data.get("tags") or []) or "-"
        parts_cnt = len(data.get("parts") or [])
        pics_cnt = len(data.get("photos") or [])

        msg_text = (
            f"🌐 **Website Upload Pending**\n"
            f"• **Title:** {title}\n"
            f"• **Creator:** {creator}\n"
            f"• **Category:** {category} | **Tags:** {tags}\n"
            f"• **Parts:** {parts_cnt} | **Pics:** {pics_cnt}"
        )
        btns = self.build_buttons(doc_id, data)
        await self.bot.send_message(self.admin_chat_id, msg_text, buttons=btns if btns else None)

    async def handle_callback(self, event):
        raw = event.data.decode("utf-8", errors="ignore")
        if not raw.startswith("wmod:"):
            return

        parts_cb = raw.split(":", 3)
        if len(parts_cb) != 4:
            await event.answer("Invalid action", alert=True)
            return

        _, action, short_doc_id, short_item_id = parts_cb
        doc_id, data = await asyncio.to_thread(self._find_doc_by_prefix, short_doc_id)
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
                await asyncio.to_thread(self.delete_from_r2_and_b2, target)
                await asyncio.to_thread(self.patch_pending_doc, doc_id, {"parts": vid_parts})
                reply_txt = f"❌ {target.get('title')} ডিলিট হয়েছে (R2/B2 থেকে রিমুভড)"
            else:
                live_doc = {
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
                }
                await asyncio.to_thread(self.create_live_video_doc, live_doc)
                await asyncio.to_thread(self.increment_creator_stat, creator_uid, "totalVideos", creator_name, creator_photo)
                await asyncio.to_thread(self.patch_pending_doc, doc_id, {"parts": vid_parts})
                reply_txt = f"✅ {target.get('title')} Approve হয়ে লাইভ হয়েছে!"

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
                await asyncio.to_thread(self.delete_from_r2_and_b2, target)
                await asyncio.to_thread(self.patch_pending_doc, doc_id, {"photos": pic_items})
                reply_txt = f"❌ {target.get('title')} ডিলিট হয়েছে (R2/B2 থেকে রিমুভড)"
            else:
                live_doc = {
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
                }
                await asyncio.to_thread(self.create_live_video_doc, live_doc)
                await asyncio.to_thread(self.increment_creator_stat, creator_uid, "totalPhotos", creator_name, creator_photo)
                await asyncio.to_thread(self.patch_pending_doc, doc_id, {"photos": pic_items})
                reply_txt = f"✅ {target.get('title')} Approve হয়ে লাইভ হয়েছে!"
        else:
            await event.answer("Unknown action", alert=True)
            return

        await event.answer(reply_txt, alert=False)

        refreshed = await asyncio.to_thread(self.get_pending_doc, doc_id)
        if not refreshed or (not (refreshed.get("parts") or refreshed.get("photos"))):
            await asyncio.to_thread(self.delete_pending_doc, doc_id)
            try:
                await event.edit(buttons=None)
            except Exception:
                pass
        else:
            try:
                new_btns = self.build_buttons(doc_id, refreshed)
                await event.edit(buttons=new_btns if new_btns else None)
            except Exception:
                pass

    async def poll_loop(self):
        # প্রথমবার চালু হলে বিদ্যমান পেন্ডিংগুলো মার্ক করে রাখবে যাতে পুরনো সব মেসেজ বন্যার মতো না আসে
        try:
            initial = await asyncio.to_thread(self.list_pending_uploads)
            for doc_id, _ in initial:
                self.seen_docs.add(doc_id)
        except Exception as e:
            print(f"[WebMod] Initial poll error: {e}")

        while True:
            await asyncio.sleep(4)
            try:
                current = await asyncio.to_thread(self.list_pending_uploads)
                for doc_id, d in current:
                    if doc_id not in self.seen_docs:
                        self.seen_docs.add(doc_id)
                        if d.get("status") == "pending":
                            await self.send_pending_card(doc_id, d)
            except Exception as e:
                print(f"[WebMod] Poll error: {e}")


def attach_web_moderation(bot, project_id, admin_chat_id, r2_client=None, r2_bucket="", b2_api=None, b2_bucket=""):
    bridge = WebUploadBridge(
        bot=bot,
        project_id=project_id,
        admin_chat_id=admin_chat_id,
        r2_client=r2_client,
        r2_bucket=r2_bucket,
        b2_api=b2_api,
        b2_bucket=b2_bucket,
    )

    @bot.on(events.CallbackQuery(pattern=b"^wmod:"))
    async def _on_wmod_cb(event):
        await bridge.handle_callback(event)

    @bot.on(events.NewMessage(incoming=True))
    async def _ensure_poller_started(event):
        if not getattr(bot, "_wmod_poller_task", None):
            bot._wmod_poller_task = asyncio.create_task(bridge.poll_loop())

    return bridge
