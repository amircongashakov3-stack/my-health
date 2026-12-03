from rest_framework import serializers

from .currency import format_price
from .models import CatalogMedicine, DataSource, FavoritePharmacy, Offer, Pharmacy, PriceRecord


class SourceSerializer(serializers.ModelSerializer):
    is_demo = serializers.BooleanField(read_only=True)

    class Meta:
        model = DataSource
        fields = ('code', 'name', 'kind', 'is_demo', 'license', 'attribution', 'provides_prices',
                  'provides_availability', 'provides_quantity')


class PharmacySerializer(serializers.ModelSerializer):
    source = SourceSerializer(read_only=True)
    is_demo = serializers.BooleanField(read_only=True)
    city = serializers.CharField(source='city.name', read_only=True)
    country = serializers.CharField(source='country.code', read_only=True)
    latitude = serializers.DecimalField(max_digits=9, decimal_places=6, coerce_to_string=False, allow_null=True)
    longitude = serializers.DecimalField(max_digits=9, decimal_places=6, coerce_to_string=False, allow_null=True)

    class Meta:
        model = Pharmacy
        fields = ('id', 'name', 'address', 'city', 'country', 'latitude', 'longitude', 'phone', 'website',
                  'opening_hours', 'is_demo', 'source', 'data_updated_at')
        read_only_fields = fields


class CatalogMedicineSerializer(serializers.ModelSerializer):
    form_label = serializers.CharField(source='get_form_display', read_only=True)
    is_demo = serializers.BooleanField(read_only=True)

    class Meta:
        model = CatalogMedicine
        fields = ('id', 'name', 'active_ingredient', 'strength', 'strength_value', 'strength_unit', 'form',
                  'form_label', 'pack_size', 'manufacturer', 'country_of_origin', 'category', 'is_demo')
        read_only_fields = fields


class PriceRecordSerializer(serializers.ModelSerializer):
    price = serializers.DecimalField(max_digits=12, decimal_places=2, coerce_to_string=False, allow_null=True)

    class Meta:
        model = PriceRecord
        fields = ('price', 'currency', 'availability', 'recorded_at')


class OfferSerializer(serializers.ModelSerializer):
    price = serializers.DecimalField(max_digits=12, decimal_places=2, coerce_to_string=False, allow_null=True)
    price_display = serializers.SerializerMethodField()
    is_demo = serializers.BooleanField(read_only=True)
    is_stale = serializers.BooleanField(read_only=True)
    source = serializers.CharField(source='source.code', read_only=True)
    pharmacy = serializers.SerializerMethodField()
    medicine = CatalogMedicineSerializer(read_only=True)

    class Meta:
        model = Offer
        fields = ('id', 'medicine', 'pharmacy', 'price', 'currency', 'price_display', 'availability',
                  'quantity', 'is_demo', 'is_stale', 'source', 'data_updated_at')
        read_only_fields = fields

    def get_price_display(self, obj):
        return format_price(obj.price, obj.currency) if obj.price is not None else None

    def get_pharmacy(self, obj):
        p = obj.pharmacy
        return {'id': p.pk, 'name': p.name, 'address': p.address,
                'latitude': float(p.latitude) if p.latitude is not None else None,
                'longitude': float(p.longitude) if p.longitude is not None else None}


class OfferWithHistorySerializer(OfferSerializer):
    history = PriceRecordSerializer(many=True, read_only=True)

    class Meta(OfferSerializer.Meta):
        fields = OfferSerializer.Meta.fields + ('history',)
        read_only_fields = fields


class FavoriteSerializer(serializers.ModelSerializer):
    pharmacy = PharmacySerializer(read_only=True)
    pharmacy_id = serializers.IntegerField(write_only=True)

    class Meta:
        model = FavoritePharmacy
        fields = ('id', 'pharmacy', 'pharmacy_id', 'created_at')
        read_only_fields = ('id', 'pharmacy', 'created_at')
