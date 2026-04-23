import base64
import json

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.core.files.base import ContentFile
from django.utils import timezone

from .models import Message, Room


class ChatConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.room_name = self.scope["url_route"]["kwargs"]["room_name"]
        self.room_group_name = f"chat_{self.room_name}"
        self.room = await self.get_room(self.room_name)
        self.typing_username = ""
        self.typing_sender_id = ""

        if not self.room or not self._can_access_room():
            await self.close(code=4001)
            return

        await self.channel_layer.group_add(self.room_group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        await self.clear_typing_state()
        await self.channel_layer.group_discard(self.room_group_name, self.channel_name)

    async def receive(self, text_data):
        data = json.loads(text_data)
        action = data.get("action", "create")

        if action == "create":
            await self.handle_create(data)
            return

        if action == "edit":
            await self.handle_edit(data)
            return

        if action == "delete":
            await self.handle_delete(data)
            return

        if action == "typing":
            await self.handle_typing(data)
            return

        await self.send_error("Noma'lum amal yuborildi.")

    async def handle_create(self, data):
        message = data.get("message", "").strip()
        username = data.get("username", "").strip()
        image_data = data.get("image")
        request_id = data.get("request_id")

        if not username or (not message and not image_data):
            return

        await self.clear_typing_state()

        image_file = None
        if image_data:
            format_name, imgstr = image_data.split(";base64,")
            ext = format_name.split("/")[-1]
            image_file = ContentFile(
                base64.b64decode(imgstr),
                name=f"{username}_{self.room_name}.{ext}",
            )

        payload = await self.save_message(
            username,
            self.room_name,
            message,
            image_file,
            self._session_key(),
        )

        payload["action"] = "created"
        payload["request_id"] = request_id

        await self.channel_layer.group_send(
            self.room_group_name,
            {
                "type": "chat_message",
                **payload,
            },
        )

    async def handle_typing(self, data):
        current_typing_username = getattr(self, "typing_username", "")
        current_typing_sender_id = getattr(self, "typing_sender_id", "")
        username = data.get("username", "").strip()
        sender_id = data.get("sender_id", "").strip()
        is_typing = bool(data.get("is_typing"))

        if current_typing_sender_id and (
            not is_typing
            or current_typing_sender_id != sender_id
            or current_typing_username != username
        ):
            await self.broadcast_typing(current_typing_username, current_typing_sender_id, False)
            self.typing_username = ""
            self.typing_sender_id = ""

        if not is_typing or not username or not sender_id:
            return

        self.typing_username = username
        self.typing_sender_id = sender_id
        await self.broadcast_typing(username, sender_id, True)

    async def handle_edit(self, data):
        message_id = data.get("message_id")
        message = data.get("message", "").strip()

        if not message_id:
            await self.send_error("Tahrirlash uchun xabar topilmadi.")
            return

        result = await self.update_message(
            message_id,
            self.room_name,
            message,
            self._session_key(),
            self._is_admin(),
        )

        if not result["ok"]:
            await self.send_error(result["error"])
            return

        await self.channel_layer.group_send(
            self.room_group_name,
            {
                "type": "chat_message",
                "action": "updated",
                **result["message"],
            },
        )

    async def handle_delete(self, data):
        message_id = data.get("message_id")

        if not message_id:
            await self.send_error("O'chirish uchun xabar topilmadi.")
            return

        result = await self.delete_message(
            message_id,
            self.room_name,
            self._session_key(),
            self._is_admin(),
        )

        if not result["ok"]:
            await self.send_error(result["error"])
            return

        await self.channel_layer.group_send(
            self.room_group_name,
            {
                "type": "chat_message",
                "action": "deleted",
                "message_id": result["message_id"],
            },
        )

    async def chat_message(self, event):
        await self.send(text_data=json.dumps(event))

    async def broadcast_typing(self, username, sender_id, is_typing):
        if not username or not sender_id:
            return

        await self.channel_layer.group_send(
            self.room_group_name,
            {
                "type": "chat_message",
                "action": "typing",
                "username": username,
                "sender_id": sender_id,
                "is_typing": is_typing,
            },
        )

    async def clear_typing_state(self):
        current_typing_username = getattr(self, "typing_username", "")
        current_typing_sender_id = getattr(self, "typing_sender_id", "")

        if current_typing_username and current_typing_sender_id:
            await self.broadcast_typing(current_typing_username, current_typing_sender_id, False)
            self.typing_username = ""
            self.typing_sender_id = ""

    async def send_error(self, error_message):
        await self.send(text_data=json.dumps({
            "action": "error",
            "message": error_message,
        }))

    @database_sync_to_async
    def get_room(self, room_name):
        return Room.objects.filter(name__iexact=room_name).first()

    @database_sync_to_async
    def save_message(self, username, room_name, message, image_file, session_key):
        room = Room.objects.filter(name__iexact=room_name).first()
        msg = Message.objects.create(
            username=username,
            room=room,
            content=message,
            image=image_file,
            author_session_key=session_key or "",
        )
        return self.serialize_message(msg)

    @database_sync_to_async
    def update_message(self, message_id, room_name, message, session_key, is_admin):
        msg = Message.objects.filter(id=message_id, room__name__iexact=room_name).first()
        if not msg:
            return {"ok": False, "error": "Xabar topilmadi."}

        if not self._can_manage_message(msg, session_key, is_admin):
            return {"ok": False, "error": "Bu xabarni tahrirlash mumkin emas."}

        if not message and not msg.image:
            return {"ok": False, "error": "Xabar matni bo'sh bo'lmasin."}

        msg.content = message
        msg.edited_at = timezone.now()
        msg.save(update_fields=["content", "edited_at"])
        return {"ok": True, "message": self.serialize_message(msg)}

    @database_sync_to_async
    def delete_message(self, message_id, room_name, session_key, is_admin):
        msg = Message.objects.filter(id=message_id, room__name__iexact=room_name).first()
        if not msg:
            return {"ok": False, "error": "Xabar topilmadi."}

        if not self._can_manage_message(msg, session_key, is_admin):
            return {"ok": False, "error": "Bu xabarni o'chirish mumkin emas."}

        if msg.image:
            msg.image.delete(save=False)

        deleted_id = msg.id
        msg.delete()
        return {"ok": True, "message_id": deleted_id}

    def serialize_message(self, msg):
        return {
            "message_id": msg.id,
            "message": msg.content,
            "username": msg.username,
            "image": msg.image.url if msg.image else None,
            "timestamp": timezone.localtime(msg.timestamp).strftime("%H:%M"),
            "edited": bool(msg.edited_at),
        }

    def _can_access_room(self):
        if self.room.is_public:
            return True

        if self._is_admin():
            return True

        session = self.scope.get("session")
        if not session:
            return False

        allowed_room_ids = set(session.get("allowed_private_rooms", []))
        return self.room.id in allowed_room_ids

    def _can_manage_message(self, message, session_key, is_admin):
        return bool(is_admin or (session_key and message.author_session_key == session_key))

    def _is_admin(self):
        user = self.scope.get("user")
        return bool(user and user.is_authenticated and (user.is_staff or user.is_superuser))

    def _session_key(self):
        session = self.scope.get("session")
        return session.session_key if session else ""
