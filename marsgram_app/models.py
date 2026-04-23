from django.db import models


class Room(models.Model):
    name = models.CharField(max_length=255)
    password = models.CharField(max_length=128, blank=True, null=True)
    is_public = models.BooleanField(default=True)

    def __str__(self):
        room_type = "Ochiq" if self.is_public else "Yopiq"
        return f"{self.name} ({room_type})"

class Message(models.Model):
    room = models.ForeignKey(Room, on_delete=models.CASCADE)
    username = models.CharField(max_length=150)
    author_session_key = models.CharField(max_length=40, blank=True, db_index=True)
    content = models.TextField(blank=True)
    image = models.ImageField(upload_to='chat_images/', blank=True, null=True)
    is_read = models.BooleanField(default=False)
    edited_at = models.DateTimeField(blank=True, null=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.username} @ {self.room.name}"
