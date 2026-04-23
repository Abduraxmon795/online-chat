from django.urls import path
from . import views

urlpatterns = [
    path('', views.home, name='home'),
    path('probe/', views.network_probe, name='network_probe'),
    path('create/', views.create_room, name='create_room'),
    path('join/', views.join_room, name='join_room'),
    path('<str:room_name>/', views.chat_room, name='chat_room'),
]
