from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.contrib.auth.hashers import make_password
from django.test import Client, TestCase
from django.urls import reverse
from unittest.mock import AsyncMock

from .consumers import ChatConsumer
from .models import Message, Room


class RoomAccessTests(TestCase):
    def test_network_probe_is_public(self):
        response = self.client.get(reverse("network_probe"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"online": True})

    def test_direct_room_url_creates_public_room_without_login(self):
        response = self.client.get(reverse("chat_room", args=["umumiy_chat"]))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(Room.objects.filter(name="umumiy_chat", is_public=True).exists())
        self.assertTrue(response.context["has_access"])

    def test_create_private_room_grants_access_to_creator_session(self):
        response = self.client.post(
            reverse("create_room"),
            {
                "room_name": "maxfiy_xona",
                "room_type": "private",
                "room_password": "sirli123",
            },
            follow=True,
        )

        room = Room.objects.get(name="maxfiy_xona")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(room.is_public)
        self.assertTrue(response.context["has_access"])
        self.assertIn(room.id, self.client.session.get("allowed_private_rooms", []))

    def test_joined_rooms_and_participant_count_are_shown_on_home(self):
        room = Room.objects.create(name="suhbatxona", is_public=True, password="")
        Message.objects.create(room=room, username="ali", content="salom")
        Message.objects.create(room=room, username="vali", content="salom")
        Message.objects.create(room=room, username="ali", content="yana salom")

        self.client.get(reverse("chat_room", args=[room.name]))
        response = self.client.get(reverse("home"))

        joined_rooms = response.context["joined_rooms"]

        self.assertEqual(joined_rooms[0].id, room.id)
        self.assertEqual(joined_rooms[0].participant_count, 2)
        self.assertContains(response, "Siz kirgan xonalar")
        self.assertContains(response, "Foydalanuvchilar soni: 2")

    def test_chat_view_marks_only_own_messages_as_manageable(self):
        room = Room.objects.create(name="edit_xona", is_public=True, password="")
        self.client.get(reverse("chat_room", args=[room.name]))
        session_key = self.client.session.session_key

        own_message = Message.objects.create(
            room=room,
            username="ali",
            content="meniki",
            author_session_key=session_key,
        )
        foreign_message = Message.objects.create(
            room=room,
            username="vali",
            content="begona",
            author_session_key="other-session",
        )

        response = self.client.get(reverse("chat_room", args=[room.name]))
        message_map = {message.id: message.can_manage for message in response.context["messages"]}

        self.assertTrue(message_map[own_message.id])
        self.assertFalse(message_map[foreign_message.id])

    def test_second_guest_must_enter_private_room_password(self):
        self.client.post(
            reverse("create_room"),
            {
                "room_name": "faqat_parol",
                "room_type": "private",
                "room_password": "12345",
            },
        )

        guest = Client()
        locked_response = guest.get(reverse("chat_room", args=["faqat_parol"]))
        wrong_password_response = guest.post(
            reverse("join_room"),
            {"room_name": "faqat_parol", "room_password": "notogri"},
            follow=True,
        )
        unlocked_response = guest.post(
            reverse("join_room"),
            {"room_name": "faqat_parol", "room_password": "12345"},
            follow=True,
        )

        self.assertFalse(locked_response.context["has_access"])
        self.assertContains(wrong_password_response, "paroli noto&#x27;g&#x27;ri", html=False)
        self.assertTrue(unlocked_response.context["has_access"])

    def test_admin_can_access_private_room_without_room_password(self):
        room = Room.objects.create(
            name="admin_xonasi",
            is_public=False,
            password=make_password("maxfiy"),
        )
        admin_user = get_user_model().objects.create_user(
            username="admin",
            password="adminpass",
            is_staff=True,
        )
        self.client.force_login(admin_user)

        response = self.client.get(reverse("chat_room", args=[room.name]))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["has_access"])
        self.assertNotContains(response, "Admin kirishi")
        self.assertNotContains(response, "Agar admin")

    def test_message_owner_can_edit_and_delete_message(self):
        room = Room.objects.create(name="websocket_xona", is_public=True, password="")
        self.client.get(reverse("chat_room", args=[room.name]))
        session = self.client.session
        consumer = ChatConsumer()
        consumer.scope = {"user": AnonymousUser(), "session": session}

        created_message = async_to_sync(consumer.save_message)(
            "ali",
            room.name,
            "salom",
            None,
            session.session_key,
        )
        updated = async_to_sync(consumer.update_message)(
            created_message["message_id"],
            room.name,
            "yangilangan",
            session.session_key,
            False,
        )
        deleted = async_to_sync(consumer.delete_message)(
            created_message["message_id"],
            room.name,
            session.session_key,
            False,
        )

        self.assertTrue(updated["ok"])
        self.assertEqual(updated["message"]["message"], "yangilangan")
        self.assertTrue(updated["message"]["edited"])
        self.assertTrue(deleted["ok"])
        self.assertFalse(Message.objects.filter(id=created_message["message_id"]).exists())

    def test_other_session_cannot_edit_or_delete_message(self):
        room = Room.objects.create(name="himoya_xona", is_public=True, password="")
        message = Message.objects.create(
            room=room,
            username="ali",
            content="tegma",
            author_session_key="owner-session",
        )

        guest = Client()
        guest.get(reverse("chat_room", args=[room.name]))
        consumer = ChatConsumer()
        consumer.scope = {"user": AnonymousUser(), "session": guest.session}

        updated = async_to_sync(consumer.update_message)(
            message.id,
            room.name,
            "buzildi",
            guest.session.session_key,
            False,
        )
        deleted = async_to_sync(consumer.delete_message)(
            message.id,
            room.name,
            guest.session.session_key,
            False,
        )

        self.assertFalse(updated["ok"])
        self.assertFalse(deleted["ok"])
        self.assertTrue(Message.objects.filter(id=message.id, content="tegma").exists())

    def test_typing_event_is_broadcast_to_room(self):
        room = Room.objects.create(name="typing_xona", is_public=True, password="")
        self.client.get(reverse("chat_room", args=[room.name]))

        consumer = ChatConsumer()
        consumer.scope = {"user": AnonymousUser(), "session": self.client.session}
        consumer.room = room
        consumer.room_group_name = f"chat_{room.name}"
        consumer.channel_layer = type("Layer", (), {})()
        consumer.channel_layer.group_send = AsyncMock()

        async_to_sync(consumer.handle_typing)(
            {
                "username": "ali",
                "sender_id": "browser-1",
                "is_typing": True,
            }
        )

        consumer.channel_layer.group_send.assert_awaited_once()
        group_name, payload = consumer.channel_layer.group_send.await_args.args

        self.assertEqual(group_name, f"chat_{room.name}")
        self.assertEqual(payload["action"], "typing")
        self.assertEqual(payload["username"], "ali")
        self.assertEqual(payload["sender_id"], "browser-1")
        self.assertTrue(payload["is_typing"])
