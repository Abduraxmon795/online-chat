import re

from django.contrib import messages
from django.contrib.auth.hashers import check_password, make_password
from django.db.models import Count
from django.http import Http404
from django.http import JsonResponse
from django.shortcuts import redirect, render

from .models import Message, Room


ROOM_ACCESS_SESSION_KEY = "allowed_private_rooms"
JOINED_ROOMS_SESSION_KEY = "joined_room_ids"
ROOM_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_-]{3,50}$")


def home(request):
    rooms = _room_queryset()
    accessible_room_ids = request.session.get(ROOM_ACCESS_SESSION_KEY, [])
    joined_room_ids = request.session.get(JOINED_ROOMS_SESSION_KEY, [])
    joined_room_lookup = {room.id: room for room in rooms.filter(id__in=joined_room_ids)}
    joined_rooms = [joined_room_lookup[room_id] for room_id in joined_room_ids if room_id in joined_room_lookup]

    return render(
        request,
        "home.html",
        {
            "rooms": rooms,
            "joined_rooms": joined_rooms,
            "accessible_room_ids": accessible_room_ids,
            "is_admin": _is_admin(request),
        },
    )


def network_probe(request):
    return JsonResponse({"online": True})


def create_room(request):
    if request.method != "POST":
        return redirect("home")

    room_name = _normalize_room_name(request.POST.get("room_name", ""))
    room_type = request.POST.get("room_type", "public")
    room_password = request.POST.get("room_password", "").strip()

    if not room_name:
        messages.error(
            request,
            "Xona nomi 3-50 ta belgidan iborat bo'lsin va faqat harf, raqam, _ yoki - ishlating.",
        )
        return redirect("home")

    is_public = room_type != "private"
    if not is_public and not room_password:
        messages.error(request, "Yopiq xona yaratish uchun parol kiriting.")
        return redirect("home")

    existing_room = Room.objects.filter(name__iexact=room_name).first()
    if existing_room:
        if existing_room.is_public != is_public:
            messages.error(
                request,
                "Bu nomdagi xona allaqachon mavjud. Boshqa nom tanlang yoki shu xonaga kiring.",
            )
            return redirect("home")

        if existing_room.is_public or _can_access_room(request, existing_room, room_password):
            if not existing_room.is_public:
                _grant_room_access(request, existing_room)
            messages.info(request, "Bu xona avval yaratilgan, mavjud xonaga yo'naltirildingiz.")
            return redirect("chat_room", room_name=existing_room.name)

        messages.error(request, "Bu yopiq xona allaqachon mavjud va parol noto'g'ri.")
        return redirect("home")

    room = Room.objects.create(
        name=room_name,
        is_public=is_public,
        password="" if is_public else make_password(room_password),
    )

    if not room.is_public:
        _grant_room_access(request, room)

    messages.success(
        request,
        "Ochiq xona yaratildi." if room.is_public else "Yopiq xona yaratildi va sizga ochildi.",
    )
    return redirect("chat_room", room_name=room.name)


def join_room(request):
    if request.method != "POST":
        return redirect("home")

    room_name = _normalize_room_name(request.POST.get("room_name", ""))
    room_password = request.POST.get("room_password", "").strip()

    if not room_name:
        messages.error(request, "Avval to'g'ri xona nomini kiriting.")
        return redirect("home")

    room = Room.objects.filter(name__iexact=room_name).first()
    if not room:
        messages.error(request, "Bunday xona topilmadi.")
        return redirect("home")

    if room.is_public or _can_access_room(request, room, room_password):
        if not room.is_public:
            _grant_room_access(request, room)
        return redirect("chat_room", room_name=room.name)

    messages.error(request, "Yopiq xona paroli noto'g'ri.")
    return redirect("home")


def chat_room(request, room_name):
    normalized_room_name = _normalize_room_name(room_name)
    if not normalized_room_name:
        raise Http404("Xona nomi noto'g'ri.")

    room = Room.objects.filter(name__iexact=normalized_room_name).first()
    if not room:
        room = Room.objects.create(name=normalized_room_name, is_public=True, password="")

    unlock_error = None

    if request.method == "POST" and not _can_access_room(request, room):
        room_password = request.POST.get("room_password", "").strip()
        if _can_access_room(request, room, room_password):
            _grant_room_access(request, room)
            messages.success(request, "Yopiq xona ochildi.")
            return redirect("chat_room", room_name=room.name)
        unlock_error = "Parol noto'g'ri. Qayta urinib ko'ring."

    has_access = _can_access_room(request, room)
    current_session_key = ""
    room_messages = []
    participant_count = (
        Message.objects.filter(room=room)
        .values("username")
        .exclude(username="")
        .distinct()
        .count()
    )

    if has_access:
        current_session_key = _ensure_session_key(request)
        _remember_joined_room(request, room)
        room_messages = list(Message.objects.filter(room=room).order_by("timestamp"))
        for msg in room_messages:
            msg.can_manage = _can_manage_message(request, msg, current_session_key)

    return render(
        request,
        "chat.html",
        {
            "room": room,
            "messages": room_messages,
            "room_name": room.name,
            "has_access": has_access,
            "unlock_error": unlock_error,
            "participant_count": participant_count,
            "can_moderate_messages": _is_admin(request),
            "is_admin": _is_admin(request),
        },
    )


def _normalize_room_name(raw_name):
    room_name = raw_name.strip()
    if not ROOM_NAME_PATTERN.fullmatch(room_name):
        return None
    return room_name


def _is_admin(request):
    user = getattr(request, "user", None)
    return bool(user and user.is_authenticated and (user.is_staff or user.is_superuser))


def _grant_room_access(request, room):
    _ensure_session_key(request)
    room_ids = set(request.session.get(ROOM_ACCESS_SESSION_KEY, []))
    room_ids.add(room.id)
    request.session[ROOM_ACCESS_SESSION_KEY] = list(room_ids)
    request.session.modified = True


def _remember_joined_room(request, room):
    _ensure_session_key(request)
    room_ids = [room_id for room_id in request.session.get(JOINED_ROOMS_SESSION_KEY, []) if room_id != room.id]
    room_ids.insert(0, room.id)
    request.session[JOINED_ROOMS_SESSION_KEY] = room_ids[:20]
    request.session.modified = True


def _can_access_room(request, room, supplied_password=""):
    if room.is_public or _is_admin(request):
        return True

    room_ids = set(request.session.get(ROOM_ACCESS_SESSION_KEY, []))
    if room.id in room_ids:
        return True

    if supplied_password and _password_matches(room.password, supplied_password):
        return True

    return False


def _password_matches(stored_password, supplied_password):
    if not stored_password or not supplied_password:
        return False

    try:
        return check_password(supplied_password, stored_password) or supplied_password == stored_password
    except ValueError:
        return supplied_password == stored_password


def _can_manage_message(request, message, session_key=""):
    session_key = session_key or request.session.session_key or ""
    return bool(_is_admin(request) or (session_key and message.author_session_key == session_key))


def _ensure_session_key(request):
    if not request.session.session_key:
        request.session.save()
    return request.session.session_key


def _room_queryset():
    return Room.objects.annotate(
        participant_count=Count("message__username", distinct=True),
    ).order_by("-is_public", "name")
