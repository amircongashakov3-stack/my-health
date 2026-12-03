from django.contrib import admin

from .models import ActiveIngredient, DoseForm, Manufacturer, MedicineProduct, Route, SourceSyncRun

admin.site.register(DoseForm)
admin.site.register(Route)


@admin.register(MedicineProduct)
class MedicineProductAdmin(admin.ModelAdmin):
    list_display = ('brand_name', 'source', 'status', 'release', 'registration_country')
    list_filter = ('source', 'status', 'release')
    search_fields = ('brand_name', 'external_id')


@admin.register(ActiveIngredient)
class ActiveIngredientAdmin(admin.ModelAdmin):
    list_display = ('name', 'moiety', 'source')
    search_fields = ('name',)


admin.site.register(Manufacturer)


@admin.register(SourceSyncRun)
class SourceSyncRunAdmin(admin.ModelAdmin):
    list_display = ('source', 'adapter', 'mode', 'dry_run', 'result', 'started_at', 'created', 'updated', 'rejected')
    readonly_fields = [f.name for f in SourceSyncRun._meta.fields]
