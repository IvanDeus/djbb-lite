from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path

from board import views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', views.post_list, name='post_list'),
    path('post/<int:pk>/', views.post_detail, name='post_detail'),
    path('user/<str:username>/', views.user_detail, name='user_detail'),
    path('members/', views.member_list, name='member_list'),
    path('members/<int:pk>/role/', views.member_role, name='member_role'),
    path('sections/', views.section_list, name='section_list'),
    path('sections/new/', views.section_create, name='section_create'),
    path('sections/<int:pk>/edit/', views.section_update, name='section_update'),
    path('sections/<int:pk>/move/', views.section_move, name='section_move'),
    path('sections/<int:pk>/delete/', views.section_delete, name='section_delete'),
    path('post/new/', views.post_create, name='post_create'),
    path('post/<int:pk>/edit/', views.post_update, name='post_update'),
    path('post/<int:pk>/delete/', views.post_delete, name='post_delete'),
    path('post/<int:pk>/thank/', views.post_thank, name='post_thank'),
    path('login/', auth_views.LoginView.as_view(template_name='registration/login.html'), name='login'),
    path('signup/', views.signup, name='signup'),
    path('profile/', views.profile, name='profile'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
]
