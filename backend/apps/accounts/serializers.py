from django.conf import settings
from django.contrib.auth import get_user_model, password_validation
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import TIMEZONE_CHOICES, City, Country
from .validators import validate_avatar, validate_birth_date, validate_city_matches_country, \
    validate_timezone
from django.utils.translation import gettext

User = get_user_model()


def _run(validator, value):
    """Turn a Django ValidationError into a DRF one."""
    try:
        validator(value)
    except DjangoValidationError as error:
        raise serializers.ValidationError(list(error.messages))
    return value


class CountrySerializer(serializers.ModelSerializer):
    class Meta:
        model = Country
        fields = ('id', 'code', 'name')


class CitySerializer(serializers.ModelSerializer):
    country = serializers.CharField(source='country.code', read_only=True)

    class Meta:
        model = City
        fields = ('id', 'name', 'country', 'timezone')


class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    password = serializers.CharField(write_only=True, trim_whitespace=False,
                                     style={'input_type': 'password'})
    password_confirm = serializers.CharField(write_only=True, trim_whitespace=False,
                                             style={'input_type': 'password'})

    def validate_email(self, value):
        value = value.strip().lower()
        if value.endswith('@family-profile.myhealth.invalid'):
            raise serializers.ValidationError(gettext('Enter your own email address.'))
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError(gettext('An account with this email already exists.'))
        return value

    def validate(self, attrs):
        if attrs['password'] != attrs['password_confirm']:
            raise serializers.ValidationError({'password_confirm': gettext('The two passwords do not match.')})
        candidate = User(email=attrs['email'], first_name=attrs['first_name'],
                         last_name=attrs['last_name'])
        try:
            password_validation.validate_password(attrs['password'], candidate)
        except DjangoValidationError as error:
            raise serializers.ValidationError({'password': list(error.messages)})
        return attrs

    def create(self, validated_data):
        validated_data.pop('password_confirm')
        from apps.core.i18n import current_language
        return User.objects.create_user(language=current_language(), **validated_data)


class MeSerializer(serializers.ModelSerializer):
    """The signed-in user's own profile. No password or permission fields."""

    country = serializers.SlugRelatedField(slug_field='code', queryset=Country.objects.all(),
                                           allow_null=True, required=False)
    country_name = serializers.CharField(source='country.name', read_only=True, default=None)
    city = serializers.PrimaryKeyRelatedField(queryset=City.objects.all(), allow_null=True,
                                              required=False)
    city_name = serializers.CharField(source='city.name', read_only=True, default=None)
    language = serializers.ChoiceField(choices=settings.LANGUAGES, required=False)  # only complete languages
    timezone = serializers.ChoiceField(choices=TIMEZONE_CHOICES, required=False)
    avatar = serializers.ImageField(required=False, allow_null=True)
    profile_completion = serializers.IntegerField(read_only=True)

    class Meta:
        model = User
        fields = ('id', 'email', 'first_name', 'last_name', 'birth_date',
                  'country', 'country_name', 'city', 'city_name', 'language', 'timezone',
                  'avatar', 'profile_completion', 'date_joined', 'last_login')
        read_only_fields = ('id', 'email', 'date_joined', 'last_login')

    def validate_first_name(self, value):
        if not value.strip():
            raise serializers.ValidationError(gettext('This field may not be blank.'))
        return value.strip()

    def validate_last_name(self, value):
        return self.validate_first_name(value)

    def validate_birth_date(self, value):
        return _run(validate_birth_date, value)

    def _active_place(self, value, field):
        current = getattr(self.instance, f'{field}_id', None)
        if value is not None and not value.is_active and value.pk != current:
            raise serializers.ValidationError(gettext('This place is not available.'))
        return value

    def validate_country(self, value):
        return self._active_place(value, 'country')

    def validate_city(self, value):
        return self._active_place(value, 'city')

    def validate_timezone(self, value):
        return _run(validate_timezone, value)

    def validate_avatar(self, value):
        from .validators import sanitize_avatar
        if not value:
            return value
        _run(validate_avatar, value)
        try:
            return sanitize_avatar(value)          # Stage 16: strips EXIF/GPS, limits size
        except DjangoValidationError as error:
            raise serializers.ValidationError(list(error.messages))

    def validate(self, attrs):
        country = attrs.get('country', getattr(self.instance, 'country', None))
        city = attrs.get('city', getattr(self.instance, 'city', None))
        # Changing country without choosing a new city clears an old city.
        if 'country' in attrs and 'city' not in attrs and city and city.country_id != getattr(country, 'pk', None):
            attrs['city'] = None
            city = None
        try:
            validate_city_matches_country(country, city)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict)
        return attrs

    def update(self, instance, validated_data):
        old_avatar = instance.avatar.name if instance.avatar else ''
        instance = super().update(instance, validated_data)
        new_avatar = instance.avatar.name if instance.avatar else ''
        if old_avatar and old_avatar != new_avatar:
            instance.avatar.storage.delete(old_avatar)
        return instance
