from django.urls import path
from .views import AdminReviewCreateView

urlpatterns = [
    path('incidents/<int:pk>/review/', AdminReviewCreateView.as_view(), name='admin-review-create'),
]
