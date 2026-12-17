from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import UserToken
from .permissions import IsManagement
from .serializers import CreateUserSerializer, LoginSerializer, UserSummarySerializer

User = get_user_model()


class LoginView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        serializer = LoginSerializer(data=request.data, context={'request': request})
        if not serializer.is_valid():
            return Response(
                {'detail': 'Invalid credentials.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = serializer.validated_data['user']
        token = UserToken.objects.create(user=user)

        return Response(
            {
                'token': token.key,
                'role': user.role,
            },
            status=status.HTTP_200_OK,
        )


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if isinstance(request.auth, UserToken):
            request.auth.delete()
        elif hasattr(request.auth, 'delete'):
            request.auth.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class UserListCreateView(APIView):
    """
    Management-only endpoint to list student/admin accounts and create new ones.
    """
    permission_classes = [IsManagement]

    def get(self, request):
        role = request.query_params.get('role')
        if role is not None and role not in ('student', 'admin'):
            return Response(
                {'detail': 'role must be student or admin.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        queryset = User.objects.filter(role__in=('student', 'admin')).order_by('-date_joined')
        if role is not None:
            queryset = queryset.filter(role=role)

        serializer = UserSummarySerializer(queryset, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = CreateUserSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(
            UserSummarySerializer(user).data,
            status=status.HTTP_201_CREATED,
        )
