from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rest_framework import serializers

User = get_user_model()


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(
        required=False,
        allow_blank=True,
        write_only=True,
    )
    password = serializers.CharField(
        required=False,
        allow_blank=True,
        write_only=True,
        style={'input_type': 'password'},
        trim_whitespace=False,
    )

    def validate(self, attrs):
        username = attrs.get('username')
        password = attrs.get('password')

        if not username or not password:
            raise serializers.ValidationError('Invalid credentials.')

        user = authenticate(
            request=self.context.get('request'),
            username=username,
            password=password,
        )

        if not user or not user.is_active:
            raise serializers.ValidationError('Invalid credentials.')

        attrs['user'] = user
        return attrs


class UserSummarySerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(source='first_name', read_only=True)

    class Meta:
        model = User
        fields = [
            'id',
            'username',
            'full_name',
            'role',
            'is_active',
            'date_joined',
        ]
        read_only_fields = fields


class CreateUserSerializer(serializers.Serializer):
    username = serializers.CharField(
        required=True,
        max_length=150,
        validators=[User.username_validator],
    )
    password = serializers.CharField(
        required=True,
        write_only=True,
        style={'input_type': 'password'},
        trim_whitespace=False,
    )
    role = serializers.CharField(required=True, allow_blank=True, allow_null=True)
    full_name = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        default='',
        max_length=150,
    )
    email = serializers.EmailField(
        required=False,
        allow_blank=True,
        allow_null=True,
        default='',
    )

    def validate_role(self, value):
        if value not in ('student', 'admin'):
            raise serializers.ValidationError('Role must be student or admin.')
        return value

    def validate_username(self, value):
        if User.objects.filter(username__iexact=value).exists():
            raise serializers.ValidationError('A user with that username already exists.')
        return value

    def validate(self, attrs):
        candidate_user = User(
            username=attrs.get('username', ''),
            first_name=(attrs.get('full_name') or '').strip(),
            email=(attrs.get('email') or '').strip(),
        )
        try:
            validate_password(attrs['password'], user=candidate_user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'password': list(exc.messages)})
        return attrs

    def create(self, validated_data):
        full_name = (validated_data.get('full_name') or '').strip()
        email = (validated_data.get('email') or '').strip()
        try:
            with transaction.atomic():
                return User.objects.create_user(
                    username=validated_data['username'],
                    password=validated_data['password'],
                    email=email,
                    first_name=full_name,
                    role=validated_data['role'],
                    is_active=True,
                )
        except IntegrityError:
            raise serializers.ValidationError(
                {'username': ['A user with that username already exists.']}
            )
