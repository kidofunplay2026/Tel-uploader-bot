import threading
from firebase_admin import firestore
from telebot import types

db = firestore.client()


def build_pending_markup(pending_doc_id: str, data: dict) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup(row_width=2)

    for p in data.get("parts") or []:
        pid = str(p.get("partId") or f"part_{p.get('partNumber', 1)}")[:24]
        p_label = str(p.get("title") or f"Part {p.get('partNumber', 1)}")[:22]
        markup.row(
            types.InlineKeyboardButton(f"✅ {p_label}", callback_data=f"web_ap_p|{pending_doc_id}|{pid}"),
            types.InlineKeyboardButton(f"❌ Del {p_label}", callback_data=f"web_rj_p|{pending_doc_id}|{pid}"),
        )

    for pic in data.get("photos") or []:
        pic_id = str(pic.get("picId") or f"pic_{pic.get('picNumber', 1)}")[:24]
        pic_label = f"Pic {pic.get('picNumber', 1)}"
        markup.row(
            types.InlineKeyboardButton(f"✅ {pic_label}", callback_data=f"web_ap_i|{pending_doc_id}|{pic_id}"),
            types.InlineKeyboardButton(f"❌ Del {pic_label}", callback_data=f"web_rj_i|{pending_doc_id}|{pic_id}"),
        )

    return markup


def send_pending_to_bot(bot, admin_chat_id, pending_doc_id: str, data: dict):
    title = data.get("title", "Untitled")
    creator = data.get("uploaderName", "Creator")
    uid = data.get("uploaderUid", "-")
    category = data.get("category", "General")
    tags = ", ".join(data.get("tags") or []) or "-"
    parts_count = len(data.get("parts") or [])
    pics_count = len(data.get("photos") or [])

    text = (
        f"🌐 *Website Upload Pending*\n"
        f"• *Title:* {title}\n"
        f"• *Creator:* {creator} (`{uid}`)\n"
        f"• *Category:* {category}\n"
        f"• *Tags:* {tags}\n"
        f"• *Parts:* {parts_count} | *Pics:* {pics_count}"
    )
    bot.send_message(
        admin_chat_id,
        text,
        parse_mode="Markdown",
        reply_markup=build_pending_markup(pending_doc_id, data),
    )


def attach_website_upload_to_existing_bot(bot, admin_chat_id, delete_r2_fn=None, delete_b2_fn=None):
    """
    bot: আপনার চলমান TeleBot অবজেক্ট
    admin_chat_id: যে চ্যাট/গ্রুপে বাটনসহ মেসেজ যাবে
    delete_r2_fn: আপনার পুরনো কোডের R2 ডিলিট ফাংশন (key) -> None
    delete_b2_fn: আপনার পুরনো কোডের B2 ডিলিট ফাংশন (key) -> None
    """

    def delete_media_file(item: dict):
        key = (item.get("storageKey") or "").strip()
        if not key:
            return
        if callable(delete_r2_fn):
            try:
                delete_r2_fn(key)
            except Exception as e:
                print("R2 delete error:", e)
        if callable(delete_b2_fn):
            try:
                delete_b2_fn(key)
            except Exception as e:
                print("B2 delete error:", e)

    def handle_action(action: str, pending_doc_id: str, item_id: str):
        pending_ref = db.collection("pending_uploads").document(pending_doc_id)
        snap = pending_ref.get()
        if not snap.exists:
            return False, "ডকুমেন্ট পাওয়া যায়নি বা আগেই শেষ হয়েছে।"

        data = snap.to_dict() or {}
        uploader_uid = str(data.get("uploaderUid") or data.get("uploaderEmail") or "official_creator").strip()
        stat_ref = db.collection("creator_stats").document(uploader_uid)

        parts = list(data.get("parts") or [])
        photos = list(data.get("photos") or [])

        if action in ("web_ap_p", "web_rj_p"):
            target = next(
                (x for x in parts if str(x.get("partId") or f"part_{x.get('partNumber')}")[:24] == item_id),
                None,
            )
            if not target:
                return False, "এই পার্টটি আগেই প্রসেস হয়েছে।"

            parts = [x for x in parts if str(x.get("partId") or f"part_{x.get('partNumber')}")[:24] != item_id]

            if action == "web_rj_p":
                delete_media_file(target)
                pending_ref.update({"parts": parts})
                return True, f"{target.get('title')} ডিলিট হয়েছে (R2/B2 থেকে রিমুভড)"

            db.collection("videos").add({
                "title": target.get("title") or data.get("title", "Untitled"),
                "parentTitle": data.get("title", ""),
                "description": data.get("description", ""),
                "category": data.get("category", "General"),
                "tags": data.get("tags", []),
                "width": target.get("width", 0),
                "height": target.get("height", 0),
                "aspectRatio": target.get("aspectRatio", "auto"),
                "year": data.get("year", ""),
                "poster": (photos[0]["url"] if photos else data.get("poster", "icon-192.png")),
                "videoUrl": target.get("videoUrl", ""),
                "storageKey": target.get("storageKey", ""),
                "mediaType": "video",
                "parts": [target],
                "views": 0,
                "liveViews": 0,
                "isPinned": False,
                "isTrending": str(data.get("category", "")).lower() == "trending",
                "uploaderUid": uploader_uid,
                "uploaderName": data.get("uploaderName", "Creator"),
                "uploaderEmail": data.get("uploaderEmail", ""),
                "uploaderPhoto": data.get("uploaderPhoto", ""),
                "createdAt": firestore.SERVER_TIMESTAMP,
            })
            stat_ref.set({
                "creatorName": data.get("uploaderName", "Creator"),
                "creatorPhoto": data.get("uploaderPhoto", ""),
                "totalVideos": firestore.Increment(1),
            }, merge=True)
            pending_ref.update({"parts": parts})
            return True, f"{target.get('title')} Approve হয়ে লাইভ হয়েছে!"

        elif action in ("web_ap_i", "web_rj_i"):
            target = next(
                (x for x in photos if str(x.get("picId") or f"pic_{x.get('picNumber')}")[:24] == item_id),
                None,
            )
            if not target:
                return False, "এই পিকটি আগেই প্রসেস হয়েছে।"

            photos = [x for x in photos if str(x.get("picId") or f"pic_{x.get('picNumber')}")[:24] != item_id]

            if action == "web_rj_i":
                delete_media_file(target)
                pending_ref.update({"photos": photos})
                return True, f"{target.get('title')} ডিলিট হয়েছে (R2/B2 থেকে রিমুভড)"

            db.collection("videos").add({
                "title": target.get("title") or data.get("title", "Untitled Pic"),
                "parentTitle": data.get("title", ""),
                "description": data.get("description", ""),
                "category": data.get("category", "General"),
                "tags": data.get("tags", []),
                "width": target.get("width", 0),
                "height": target.get("height", 0),
                "aspectRatio": target.get("aspectRatio", "auto"),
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
                "uploaderUid": uploader_uid,
                "uploaderName": data.get("uploaderName", "Creator"),
                "uploaderEmail": data.get("uploaderEmail", ""),
                "uploaderPhoto": data.get("uploaderPhoto", ""),
                "createdAt": firestore.SERVER_TIMESTAMP,
            })
            stat_ref.set({
                "creatorName": data.get("uploaderName", "Creator"),
                "creatorPhoto": data.get("uploaderPhoto", ""),
                "totalPhotos": firestore.Increment(1),
            }, merge=True)
            pending_ref.update({"photos": photos})
            return True, f"{target.get('title')} Approve হয়ে লাইভ হয়েছে!"

        return False, "অজানা অ্যাকশন।"

    @bot.callback_query_handler(func=lambda call: bool(call.data) and call.data.startswith("web_"))
    def on_web_moderation_callback(call):
        try:
            parts_cb = call.data.split("|", 2)
            if len(parts_cb) != 3:
                bot.answer_callback_query(call.id, "Invalid callback", show_alert=True)
                return
            action, doc_id, item_id = parts_cb
            ok, msg = handle_action(action, doc_id, item_id)
            bot.answer_callback_query(call.id, msg, show_alert=not ok)

            if ok:
                updated = db.collection("pending_uploads").document(doc_id).get()
                if updated.exists:
                    u_data = updated.to_dict() or {}
                    if not (u_data.get("parts") or u_data.get("photos")):
                        db.collection("pending_uploads").document(doc_id).delete()
                        bot.edit_message_reply_markup(call.message.chat.id, call.message.message_id, reply_markup=None)
                    else:
                        bot.edit_message_reply_markup(
                            call.message.chat.id,
                            call.message.message_id,
                            reply_markup=build_pending_markup(doc_id, u_data),
                        )
                else:
                    bot.edit_message_reply_markup(call.message.chat.id, call.message.message_id, reply_markup=None)
        except Exception as e:
            print("Web callback error:", e)
            try:
                bot.answer_callback_query(call.id, "Error processing request", show_alert=True)
            except Exception:
                pass

    def watch_pending():
        seen = set()

        def on_snapshot(col_snapshot, changes, read_time):
            for change in changes:
                if change.type.name == "ADDED":
                    doc_id = change.document.id
                    if doc_id in seen:
                        continue
                    seen.add(doc_id)
                    d = change.document.to_dict() or {}
                    if d.get("status") == "pending" and admin_chat_id:
                        try:
                            send_pending_to_bot(bot, admin_chat_id, doc_id, d)
                        except Exception as e:
                            print("Error sending pending upload to admin:", e)

        db.collection("pending_uploads").on_snapshot(on_snapshot)

    threading.Thread(target=watch_pending, daemon=True).start()
