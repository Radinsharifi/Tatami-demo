from django.urls import path

from . import views

app_name = 'providers'

urlpatterns = [
	path('', views.directory, name='directory'),
	path('<int:provider_id>/', views.detail, name='detail'),
	path('<int:provider_id>/request/', views.request_contact, name='request_contact'),
]
