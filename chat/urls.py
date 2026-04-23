from django.urls import path
from . import views

urlpatterns = [
    # Bu xona nomini URLdan qabul qiladi, masalan: /chat/python_guru/
    path('<str:room_name>/', views.chat_room, name='chat_room'),
]