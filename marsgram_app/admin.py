from django.contrib import admin
from .models import Message, Room


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ("name", "is_public")
    list_filter = ("is_public",)
    search_fields = ("name",)


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = ("room", "username", "timestamp", "is_read")
    list_filter = ("room", "is_read", "timestamp")
    search_fields = ("room__name", "username", "content")
