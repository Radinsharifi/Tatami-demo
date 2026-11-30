from django.urls import path

from . import views

app_name = 'quiz'

urlpatterns = [
	# Static paths first: `<str:slug>` would otherwise swallow `history`.
	path('', views.quiz_list, name='list'),
	path('history/', views.attempt_history, name='history'),
	path('attempts/<int:pk>/result/', views.attempt_result, name='result'),
	path('<str:slug>/', views.quiz_detail, name='detail'),
	path('<str:slug>/start/', views.quiz_start, name='start'),
	path('<str:slug>/take/', views.quiz_take, name='take'),
	path('<str:slug>/submit/', views.quiz_submit, name='submit'),
]
