# EXAM_CODE_MAP — точные пути к рабочему коду backend_2

Сгенерировано из исходного кода (ast). Пути указаны от корня проекта MY HEALTH. Ссылки кликабельны.

## [backend_2/apps.py](backend/backend_2/apps.py)

| Имя | Что это | Строка |
|---|---|---|
| `Backend2Config` | класс (AppConfig) | [4](backend/backend_2/apps.py:4) |
| `Backend2Config.ready()` | метод | [8](backend/backend_2/apps.py:8) |

## [backend_2/middleware.py](backend/backend_2/middleware.py)

| Имя | Что это | Строка |
|---|---|---|
| `ProverkaZdorovyaMiddleware` | класс () | [20](backend/backend_2/middleware.py:20) |
| `ProverkaZdorovyaMiddleware.__init__()` | метод | [23](backend/backend_2/middleware.py:23) |
| `ProverkaZdorovyaMiddleware.__call__()` | метод | [26](backend/backend_2/middleware.py:26) |
| `MetrikiZaprosovMiddleware` | класс () | [36](backend/backend_2/middleware.py:36) |
| `MetrikiZaprosovMiddleware.__init__()` | метод | [39](backend/backend_2/middleware.py:39) |
| `MetrikiZaprosovMiddleware.__call__()` | метод | [42](backend/backend_2/middleware.py:42) |
| `snimok_metrik()` | функция  | [60](backend/backend_2/middleware.py:60) |
| `ChasovoyPoyasMiddleware` | класс () | [71](backend/backend_2/middleware.py:71) |
| `ChasovoyPoyasMiddleware.__init__()` | метод | [74](backend/backend_2/middleware.py:74) |
| `ChasovoyPoyasMiddleware.__call__()` | метод | [77](backend/backend_2/middleware.py:77) |
| `YazykPolzovatelyaMiddleware` | класс () | [93](backend/backend_2/middleware.py:93) |
| `YazykPolzovatelyaMiddleware.__init__()` | метод | [96](backend/backend_2/middleware.py:96) |
| `YazykPolzovatelyaMiddleware.__call__()` | метод | [99](backend/backend_2/middleware.py:99) |

## [backend_2/signals.py](backend/backend_2/signals.py)

| Имя | Что это | Строка |
|---|---|---|
| `pri_vhode()` | функция @receiver(user_logged_in) | [16](backend/backend_2/signals.py:16) |
| `pri_vyhode()` | функция @receiver(user_logged_out) | [21](backend/backend_2/signals.py:21) |
| `pri_oshibke_vhoda()` | функция @receiver(user_login_failed) | [27](backend/backend_2/signals.py:27) |
| `udalit_profili_semyi()` | функция @receiver(pre_delete, sender=settings.AUTH_USER_MODEL) | [36](backend/backend_2/signals.py:36) |
| `udalit_foto_chlena_semyi()` | функция @receiver(post_delete, sender=FamilyMember) | [44](backend/backend_2/signals.py:44) |
| `udalit_fayl_recepta()` | функция @receiver(post_delete, sender=PrescriptionDocument) | [49](backend/backend_2/signals.py:49) |
| `udalit_fayl_analiza()` | функция @receiver(post_delete, sender=LabDocument) | [55](backend/backend_2/signals.py:55) |

## [backend_2/permissions.py](backend/backend_2/permissions.py)

| Имя | Что это | Строка |
|---|---|---|
| `TolkoSvoiObektyMixin` | класс (LoginRequiredMixin) | [16](backend/backend_2/permissions.py:16) |
| `TolkoSvoiObektyMixin.get_queryset()` | метод | [19](backend/backend_2/permissions.py:19) |
| `poluchit_svoy_obekt()` | функция  | [23](backend/backend_2/permissions.py:23) |
| `EksportZapreshen` | класс (PermissionDenied) | [27](backend/backend_2/permissions.py:27) |
| `proverit_pravo_eksporta()` | функция  | [31](backend/backend_2/permissions.py:31) |

## [backend_2/authentication.py](backend/backend_2/authentication.py)

| Имя | Что это | Строка |
|---|---|---|
| `Registraciya` | класс (FormView) | [23](backend/backend_2/authentication.py:23) |
| `Registraciya.dispatch()` | метод | [28](backend/backend_2/authentication.py:28) |
| `Registraciya.form_valid()` | метод | [33](backend/backend_2/authentication.py:33) |
| `VhodPolzovatelya` | класс (auth_views.LoginView) | [42](backend/backend_2/authentication.py:42) |
| `VhodPolzovatelya.form_valid()` | метод | [47](backend/backend_2/authentication.py:47) |
| `VyhodPolzovatelya` | класс (auth_views.LogoutView) | [62](backend/backend_2/authentication.py:62) |
| `VyhodPolzovatelya.post()` | метод | [65](backend/backend_2/authentication.py:65) |
| `ZaprosSbrosaParolya` | класс (auth_views.PasswordResetView) | [71](backend/backend_2/authentication.py:71) |
| `ZaprosSbrosaParolya.form_valid()` | метод | [78](backend/backend_2/authentication.py:78) |
| `SbrosParolyaOtpravlen` | класс (auth_views.PasswordResetDoneView) | [89](backend/backend_2/authentication.py:89) |
| `NovyParol` | класс (auth_views.PasswordResetConfirmView) | [93](backend/backend_2/authentication.py:93) |
| `NovyParol.form_valid()` | метод | [98](backend/backend_2/authentication.py:98) |
| `SbrosParolyaZavershen` | класс (auth_views.PasswordResetCompleteView) | [104](backend/backend_2/authentication.py:104) |
| `ProfilPolzovatelya` | класс (LoginRequiredMixin, UpdateView) | [108](backend/backend_2/authentication.py:108) |
| `ProfilPolzovatelya.get_object()` | метод | [113](backend/backend_2/authentication.py:113) |
| `ProfilPolzovatelya.form_valid()` | метод | [119](backend/backend_2/authentication.py:119) |
| `ProfilPolzovatelya.form_invalid()` | метод | [133](backend/backend_2/authentication.py:133) |
| `NastroykiAkkaunta` | класс (LoginRequiredMixin, auth_views.PasswordChangeView) | [138](backend/backend_2/authentication.py:138) |
| `NastroykiAkkaunta.get_context_data()` | метод | [143](backend/backend_2/authentication.py:143) |
| `NastroykiAkkaunta.form_valid()` | метод | [148](backend/backend_2/authentication.py:148) |

## [backend_2/forms.py](backend/backend_2/forms.py)

| Имя | Что это | Строка |
|---|---|---|
| `StilFormyMixin` | класс () | [18](backend/backend_2/forms.py:18) |
| `StilFormyMixin.__init__()` | метод | [21](backend/backend_2/forms.py:21) |
| `FormaRegistracii` | класс (StilFormyMixin, forms.ModelForm) | [36](backend/backend_2/forms.py:36) |
| `FormaRegistracii.__init__()` | метод | [56](backend/backend_2/forms.py:56) |
| `FormaRegistracii.clean_email()` | метод | [61](backend/backend_2/forms.py:61) |
| `FormaRegistracii.clean()` | метод | [70](backend/backend_2/forms.py:70) |
| `FormaRegistracii.save()` | метод | [84](backend/backend_2/forms.py:84) |
| `FormaVhoda` | класс (StilFormyMixin, AuthenticationForm) | [94](backend/backend_2/forms.py:94) |
| `FormaVhoda.clean_username()` | метод | [106](backend/backend_2/forms.py:106) |
| `FormaVhoda.clean()` | метод | [109](backend/backend_2/forms.py:109) |
| `FormaSbrosaParolya` | класс (StilFormyMixin, PasswordResetForm) | [118](backend/backend_2/forms.py:118) |
| `FormaNovogoParolya` | класс (StilFormyMixin, SetPasswordForm) | [122](backend/backend_2/forms.py:122) |
| `FormaSmenyParolya` | класс (StilFormyMixin, PasswordChangeForm) | [126](backend/backend_2/forms.py:126) |
| `VyborGoroda` | класс (forms.Select) | [130](backend/backend_2/forms.py:130) |
| `VyborGoroda.create_option()` | метод | [133](backend/backend_2/forms.py:133) |
| `FormaProfilya` | класс (StilFormyMixin, forms.ModelForm) | [143](backend/backend_2/forms.py:143) |
| `FormaProfilya.__init__()` | метод | [161](backend/backend_2/forms.py:161) |
| `FormaProfilya.clean_avatar()` | метод | [177](backend/backend_2/forms.py:177) |
| `FormaProfilya.clean()` | метод | [183](backend/backend_2/forms.py:183) |

## [backend_2/admin.py](backend/backend_2/admin.py)

| Имя | Что это | Строка |
|---|---|---|
| `tolko_superpolzovatel()` | функция  | [22](backend/backend_2/admin.py:22) |
| `AdminPolzovateley` | класс (admin.ModelAdmin) | [40](backend/backend_2/admin.py:40) |
| `AdminPolzovateley.get_queryset()` | метод | [50](backend/backend_2/admin.py:50) |
| `AdminPolzovateley.has_add_permission()` | метод | [53](backend/backend_2/admin.py:53) |
| `AdminPolzovateley.has_delete_permission()` | метод | [56](backend/backend_2/admin.py:56) |
| `AdminPolzovateley.save_model()` | метод | [59](backend/backend_2/admin.py:59) |
| `AdminPolzovateley.save_related()` | метод | [78](backend/backend_2/admin.py:78) |
| `AdminRoley` | класс (admin.ModelAdmin) | [103](backend/backend_2/admin.py:103) |
| `AdminRoley.has_add_permission()` | метод | [107](backend/backend_2/admin.py:107) |
| `AdminRoley.has_change_permission()` | метод | [110](backend/backend_2/admin.py:110) |
| `AdminRoley.has_delete_permission()` | метод | [113](backend/backend_2/admin.py:113) |

## [backend_2/deletion.py](backend/backend_2/deletion.py)

| Имя | Что это | Строка |
|---|---|---|
| `MyagkoeUdalenieQuerySet` | класс (models.QuerySet) | [11](backend/backend_2/deletion.py:11) |
| `MyagkoeUdalenieQuerySet.aktivnye()` | метод | [12](backend/backend_2/deletion.py:12) |
| `MyagkoeUdalenieQuerySet.udalennye()` | метод | [15](backend/backend_2/deletion.py:15) |
| `MyagkoeUdalenieQuerySet.delete()` | метод | [18](backend/backend_2/deletion.py:18) |
| `MyagkoeUdalenieQuerySet.udalit_navsegda()` | метод | [21](backend/backend_2/deletion.py:21) |
| `MyagkoeUdalenieModel` | класс (models.Model) | [25](backend/backend_2/deletion.py:25) |
| `MyagkoeUdalenieModel.v_korzine()` | метод | [32](backend/backend_2/deletion.py:32) |
| `MyagkoeUdalenieModel.delete()` | метод | [35](backend/backend_2/deletion.py:35) |
| `MyagkoeUdalenieModel.udalit_navsegda()` | метод | [39](backend/backend_2/deletion.py:39) |
| `MyagkoeUdalenieModel.vosstanovit()` | метод | [42](backend/backend_2/deletion.py:42) |

## [backend_2/managers.py](backend/backend_2/managers.py)

| Имя | Что это | Строка |
|---|---|---|
| `ZapisSnaQuerySet` | класс (MyagkoeUdalenieQuerySet) | [6](backend/backend_2/managers.py:6) |
| `ZapisSnaQuerySet.polzovatelya()` | метод | [7](backend/backend_2/managers.py:7) |
| `ZapisSnaQuerySet.za_period()` | метод | [10](backend/backend_2/managers.py:10) |
| `ZapisSnaQuerySet.osnovnoy_son()` | метод | [13](backend/backend_2/managers.py:13) |
| `ZapisSnaQuerySet.dnevnoy_son()` | метод | [16](backend/backend_2/managers.py:16) |
| `ZapisSnaQuerySet.peresekayutsya()` | метод | [19](backend/backend_2/managers.py:19) |
| `AktivnyeZapisiManager` | класс (models.Manager.from_queryset(ZapisSnaQuerySet)) | [23](backend/backend_2/managers.py:23) |
| `AktivnyeZapisiManager.get_queryset()` | метод | [24](backend/backend_2/managers.py:24) |

## [backend_2/son/apps.py](backend/backend_2/son/apps.py)

| Имя | Что это | Строка |
|---|---|---|
| `SonConfig` | класс (AppConfig) | [4](backend/backend_2/son/apps.py:4) |

## [backend_2/son/models.py](backend/backend_2/son/models.py)

| Имя | Что это | Строка |
|---|---|---|
| `realnye_minuty()` | функция  | [15](backend/backend_2/son/models.py:15) |
| `PlanSna` | класс (models.Model) | [21](backend/backend_2/son/models.py:21) |
| `PlanSna.__str__()` | метод | [54](backend/backend_2/son/models.py:54) |
| `PlanSna.est_napominaniya()` | метод | [58](backend/backend_2/son/models.py:58) |
| `ZapisSna` | класс (MyagkoeUdalenieModel) | [63](backend/backend_2/son/models.py:63) |
| `ZapisSna.__str__()` | метод | [104](backend/backend_2/son/models.py:104) |
| `ZapisSna.interval_minut()` | метод | [108](backend/backend_2/son/models.py:108) |
| `ZapisSna.save()` | метод | [111](backend/backend_2/son/models.py:111) |

## [backend_2/son/forms.py](backend/backend_2/son/forms.py)

| Имя | Что это | Строка |
|---|---|---|
| `FormaZapisiSna` | класс (StilFormyMixin, forms.ModelForm) | [15](backend/backend_2/son/forms.py:15) |
| `FormaZapisiSna.__init__()` | метод | [33](backend/backend_2/son/forms.py:33) |
| `FormaZapisiSna.clean_awake_minutes()` | метод | [39](backend/backend_2/son/forms.py:39) |
| `FormaZapisiSna.clean()` | метод | [42](backend/backend_2/son/forms.py:42) |
| `_podpis_minut()` | функция  | [51](backend/backend_2/son/forms.py:51) |
| `FormaPlanaSna` | класс (StilFormyMixin, forms.ModelForm) | [55](backend/backend_2/son/forms.py:55) |
| `FormaPlanaSna.__init__()` | метод | [80](backend/backend_2/son/forms.py:80) |
| `FormaPlanaSna.clean()` | метод | [93](backend/backend_2/son/forms.py:93) |
| `FormaPlanaSna.save()` | метод | [100](backend/backend_2/son/forms.py:100) |

## [backend_2/son/fbv.py](backend/backend_2/son/fbv.py)

| Имя | Что это | Строка |
|---|---|---|
| `panel_sna()` | функция @login_required | [21](backend/backend_2/son/fbv.py:21) |
| `nastroyki_sna()` | функция @login_required | [41](backend/backend_2/son/fbv.py:41) |
| `vosstanovit_zapis()` | функция @login_required, @require_POST | [60](backend/backend_2/son/fbv.py:60) |
| `udalit_zapis_navsegda()` | функция @login_required | [73](backend/backend_2/son/fbv.py:73) |

## [backend_2/son/cbv.py](backend/backend_2/son/cbv.py)

| Имя | Что это | Строка |
|---|---|---|
| `SpisokZapiseySna` | класс (TolkoSvoiObektyMixin, ListView) | [21](backend/backend_2/son/cbv.py:21) |
| `SpisokZapiseySna.get_context_data()` | метод | [27](backend/backend_2/son/cbv.py:27) |
| `KorzinaSna` | класс (TolkoSvoiObektyMixin, ListView) | [34](backend/backend_2/son/cbv.py:34) |
| `KorzinaSna.get_queryset()` | метод | [39](backend/backend_2/son/cbv.py:39) |
| `DetaliZapisiSna` | класс (TolkoSvoiObektyMixin, DetailView) | [43](backend/backend_2/son/cbv.py:43) |
| `FormaZapisiMixin` | класс () | [49](backend/backend_2/son/cbv.py:49) |
| `FormaZapisiMixin.get_form_kwargs()` | метод | [58](backend/backend_2/son/cbv.py:58) |
| `FormaZapisiMixin.get_context_data()` | метод | [63](backend/backend_2/son/cbv.py:63) |
| `FormaZapisiMixin.form_valid()` | метод | [68](backend/backend_2/son/cbv.py:68) |
| `SozdanieZapisiSna` | класс (TolkoSvoiObektyMixin, FormaZapisiMixin, CreateView) | [79](backend/backend_2/son/cbv.py:79) |
| `SozdanieZapisiSna.dispatch()` | метод | [80](backend/backend_2/son/cbv.py:80) |
| `SozdanieZapisiSna.get_initial()` | метод | [84](backend/backend_2/son/cbv.py:84) |
| `IzmenenieZapisiSna` | класс (TolkoSvoiObektyMixin, FormaZapisiMixin, UpdateView) | [94](backend/backend_2/son/cbv.py:94) |
| `IzmenenieZapisiSna.dispatch()` | метод | [95](backend/backend_2/son/cbv.py:95) |
| `UdalenieZapisiSna` | класс (TolkoSvoiObektyMixin, DeleteView) | [100](backend/backend_2/son/cbv.py:100) |
| `UdalenieZapisiSna.get_context_data()` | метод | [108](backend/backend_2/son/cbv.py:108) |
| `UdalenieZapisiSna.form_valid()` | метод | [113](backend/backend_2/son/cbv.py:113) |
| `vernutsya_nazad()` | функция  | [119](backend/backend_2/son/cbv.py:119) |
| `predzapolnit_proshluyu_noch()` | функция  | [125](backend/backend_2/son/cbv.py:125) |

## [backend_2/son/urls.py](backend/backend_2/son/urls.py)

Только настройки/маршруты (см. файл).

## [backend_2/son/servisy.py](backend/backend_2/son/servisy.py)

| Имя | Что это | Строка |
|---|---|---|
| `chasovoy_poyas()` | функция  | [31](backend/backend_2/son/servisy.py:31) |
| `poluchit_plan()` | функция  | [36](backend/backend_2/son/servisy.py:36) |
| `rost_i_ves()` | функция  | [40](backend/backend_2/son/servisy.py:40) |
| `proverit_zapis()` | функция  | [51](backend/backend_2/son/servisy.py:51) |
| `sohranit_zapis()` | функция  | [85](backend/backend_2/son/servisy.py:85) |
| `udalit_zapis()` | функция  | [102](backend/backend_2/son/servisy.py:102) |
| `vosstanovit_zapis()` | функция  | [108](backend/backend_2/son/servisy.py:108) |
| `udalit_zapis_navsegda()` | функция  | [116](backend/backend_2/son/servisy.py:116) |
| `sohranit_plan()` | функция  | [123](backend/backend_2/son/servisy.py:123) |
| `_krugovaya_statistika()` | функция  | [131](backend/backend_2/son/servisy.py:131) |
| `vremya_chchmm()` | функция  | [142](backend/backend_2/son/servisy.py:142) |
| `podpis_dlitelnosti()` | функция  | [149](backend/backend_2/son/servisy.py:149) |
| `statistika()` | функция  | [157](backend/backend_2/son/servisy.py:157) |
| `dannye_grafikov()` | функция  | [241](backend/backend_2/son/servisy.py:241) |
| `sovety()` | функция  | [265](backend/backend_2/son/servisy.py:265) |
| `svodka()` | функция  | [317](backend/backend_2/son/servisy.py:317) |

## [backend_2/son/rekomendacii.py](backend/backend_2/son/rekomendacii.py)

| Имя | Что это | Строка |
|---|---|---|
| `Vozrast` | класс () | [34](backend/backend_2/son/rekomendacii.py:34) |
| `Vozrast.label()` | метод | [39](backend/backend_2/son/rekomendacii.py:39) |
| `segodnya()` | функция  | [51](backend/backend_2/son/rekomendacii.py:51) |
| `vozrast_na_datu()` | функция  | [56](backend/backend_2/son/rekomendacii.py:56) |
| `rasschitat_vozrast()` | функция  | [66](backend/backend_2/son/rekomendacii.py:66) |
| `Rekomendaciya` | класс () | [71](backend/backend_2/son/rekomendacii.py:71) |
| `Rekomendaciya.min_minutes()` | метод | [84](backend/backend_2/son/rekomendacii.py:84) |
| `Rekomendaciya.max_minutes()` | метод | [88](backend/backend_2/son/rekomendacii.py:88) |
| `Rekomendaciya.range_label()` | метод | [91](backend/backend_2/son/rekomendacii.py:91) |
| `Rekomendaciya.default_target_minutes()` | метод | [99](backend/backend_2/son/rekomendacii.py:99) |
| `_h()` | функция  | [104](backend/backend_2/son/rekomendacii.py:104) |
| `rekomendaciya_dlya_vozrasta()` | функция  | [128](backend/backend_2/son/rekomendacii.py:128) |
| `rekomendaciya_na_datu()` | функция  | [160](backend/backend_2/son/rekomendacii.py:160) |
| `sravnit_s_normoy()` | функция  | [165](backend/backend_2/son/rekomendacii.py:165) |
| `cel_v_minutah()` | функция  | [177](backend/backend_2/son/rekomendacii.py:177) |
| `varianty_celi()` | функция  | [188](backend/backend_2/son/rekomendacii.py:188) |
| `_vremya_v_poyase()` | функция  | [198](backend/backend_2/son/rekomendacii.py:198) |
| `Raspisanie` | класс () | [205](backend/backend_2/son/rekomendacii.py:205) |
| `raschet_raspisaniya()` | функция  | [215](backend/backend_2/son/rekomendacii.py:215) |

## [backend_2/son/api_views.py](backend/backend_2/son/api_views.py)

| Имя | Что это | Строка |
|---|---|---|
| `RekomendaciyaAPI` | класс (APIView) | [25](backend/backend_2/son/api_views.py:25) |
| `RekomendaciyaAPI.get()` | метод | [28](backend/backend_2/son/api_views.py:28) |
| `_period_iz_zaprosa()` | функция  | [32](backend/backend_2/son/api_views.py:32) |
| `_statistika_v_json()` | функция  | [39](backend/backend_2/son/api_views.py:39) |
| `SvodkaAPI` | класс (APIView) | [47](backend/backend_2/son/api_views.py:47) |
| `SvodkaAPI.get()` | метод | [50](backend/backend_2/son/api_views.py:50) |
| `StatistikaAPI` | класс (APIView) | [58](backend/backend_2/son/api_views.py:58) |
| `StatistikaAPI.get()` | метод | [61](backend/backend_2/son/api_views.py:61) |
| `NastroykiSnaAPI` | класс (generics.RetrieveUpdateAPIView) | [68](backend/backend_2/son/api_views.py:68) |
| `NastroykiSnaAPI.get_object()` | метод | [74](backend/backend_2/son/api_views.py:74) |
| `NastroykiSnaAPI.perform_update()` | метод | [77](backend/backend_2/son/api_views.py:77) |
| `ZapisiSnaViewSet` | класс (mixins.ListModelMixin, mixins.CreateModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet) | [82](backend/backend_2/son/api_views.py:82) |
| `ZapisiSnaViewSet.get_queryset()` | метод | [89](backend/backend_2/son/api_views.py:89) |
| `ZapisiSnaViewSet.perform_destroy()` | метод | [100](backend/backend_2/son/api_views.py:100) |

## [backend_2/son/serializers.py](backend/backend_2/son/serializers.py)

| Имя | Что это | Строка |
|---|---|---|
| `SerializatorZapisiSna` | класс (serializers.ModelSerializer) | [10](backend/backend_2/son/serializers.py:10) |
| `SerializatorZapisiSna.validate()` | метод | [17](backend/backend_2/son/serializers.py:17) |
| `SerializatorZapisiSna._save()` | метод | [28](backend/backend_2/son/serializers.py:28) |
| `SerializatorZapisiSna.create()` | метод | [34](backend/backend_2/son/serializers.py:34) |
| `SerializatorZapisiSna.update()` | метод | [37](backend/backend_2/son/serializers.py:37) |
| `SerializatorPlanaSna` | класс (serializers.ModelSerializer) | [43](backend/backend_2/son/serializers.py:43) |
| `SerializatorPlanaSna.validate()` | метод | [51](backend/backend_2/son/serializers.py:51) |
| `dannye_rekomendacii()` | функция  | [70](backend/backend_2/son/serializers.py:70) |

## [backend_2/son/templatetags/sleep_tags.py](backend/backend_2/son/templatetags/sleep_tags.py)

| Имя | Что это | Строка |
|---|---|---|
| `dlitelnost()` | функция @register.filter(name='duration') | [10](backend/backend_2/son/templatetags/sleep_tags.py:10) |
| `chasy()` | функция @register.filter(name='hours') | [15](backend/backend_2/son/templatetags/sleep_tags.py:15) |
| `podpis_vozrasta()` | функция @register.simple_tag(name='age_label') | [20](backend/backend_2/son/templatetags/sleep_tags.py:20) |

## [backend_2/tests.py](backend/backend_2/tests.py)

| Имя | Что это | Строка |
|---|---|---|
| `sozdat_polzovatelya()` | функция  | [26](backend/backend_2/tests.py:26) |
| `sozdat_zapis()` | функция  | [33](backend/backend_2/tests.py:33) |
| `ProektIspolzuetBackend2Tests` | класс (TestCase) | [39](backend/backend_2/tests.py:39) |
| `ProektIspolzuetBackend2Tests.test_settings_and_urls_point_to_backend_2()` | метод | [40](backend/backend_2/tests.py:40) |
| `ProektIspolzuetBackend2Tests.test_signals_are_connected()` | метод | [54](backend/backend_2/tests.py:54) |
| `ProektIspolzuetBackend2Tests.test_login_signal_writes_audit_via_backend_2()` | метод | [61](backend/backend_2/tests.py:61) |
| `ProektIspolzuetBackend2Tests.test_admin_uses_backend_2_classes()` | метод | [68](backend/backend_2/tests.py:68) |
| `ProektIspolzuetBackend2Tests.test_middleware_runs()` | метод | [74](backend/backend_2/tests.py:74) |
| `MyagkoeUdalenieTests` | класс (TestCase) | [86](backend/backend_2/tests.py:86) |
| `MyagkoeUdalenieTests.setUp()` | метод | [87](backend/backend_2/tests.py:87) |
| `MyagkoeUdalenieTests.test_save_override_and_str()` | метод | [91](backend/backend_2/tests.py:91) |
| `MyagkoeUdalenieTests.test_soft_delete_restore_and_hard_delete()` | метод | [96](backend/backend_2/tests.py:96) |
| `MyagkoeUdalenieTests.test_deleted_record_is_not_counted_and_allows_a_new_one()` | метод | [112](backend/backend_2/tests.py:112) |
| `MyagkoeUdalenieTests.test_restore_refused_when_it_would_overlap()` | метод | [121](backend/backend_2/tests.py:121) |
| `MyagkoeUdalenieTests.test_queryset_delete_is_soft_and_account_deletion_is_hard()` | метод | [128](backend/backend_2/tests.py:128) |
| `CbvIPravaTests` | класс (TestCase) | [137](backend/backend_2/tests.py:137) |
| `CbvIPravaTests.setUp()` | метод | [138](backend/backend_2/tests.py:138) |
| `CbvIPravaTests.test_detail_and_list_only_for_owner()` | метод | [143](backend/backend_2/tests.py:143) |
| `CbvIPravaTests.test_viewer_cannot_delete_family_records()` | метод | [154](backend/backend_2/tests.py:154) |
| `CbvIPravaTests.test_export_permission_raises_403_type()` | метод | [174](backend/backend_2/tests.py:174) |
| `CbvIPravaTests.test_managers_and_queryset()` | метод | [183](backend/backend_2/tests.py:183) |

## [backend_2/son/tests.py](backend/backend_2/son/tests.py)

| Имя | Что это | Строка |
|---|---|---|
| `make_user()` | функция  | [25](backend/backend_2/son/tests.py:25) |
| `at()` | функция  | [32](backend/backend_2/son/tests.py:32) |
| `add()` | функция  | [37](backend/backend_2/son/tests.py:37) |
| `AgeTests` | класс (TestCase) | [41](backend/backend_2/son/tests.py:41) |
| `AgeTests.test_age_and_birthdays()` | метод | [42](backend/backend_2/son/tests.py:42) |
| `AgeTests.test_leap_year_birthday()` | метод | [49](backend/backend_2/son/tests.py:49) |
| `AgeTests.test_infant_months_and_labels()` | метод | [55](backend/backend_2/son/tests.py:55) |
| `AgeTests.test_age_uses_profile_timezone()` | метод | [64](backend/backend_2/son/tests.py:64) |
| `AgeTests.test_future_birth_date_rejected_by_profile_form()` | метод | [71](backend/backend_2/son/tests.py:71) |
| `RecommendationTests` | класс (TestCase) | [82](backend/backend_2/son/tests.py:82) |
| `RecommendationTests.rec()` | метод | [83](backend/backend_2/son/tests.py:83) |
| `RecommendationTests.test_categories_and_ranges()` | метод | [87](backend/backend_2/son/tests.py:87) |
| `RecommendationTests.test_adults_have_minimum_only()` | метод | [96](backend/backend_2/son/tests.py:96) |
| `RecommendationTests.test_children_include_naps_and_no_bedtime_calculator()` | метод | [106](backend/backend_2/son/tests.py:106) |
| `RecommendationTests.test_target_within_planning_range_only()` | метод | [115](backend/backend_2/son/tests.py:115) |
| `RecommendationTests.test_spec_example_schedule()` | метод | [122](backend/backend_2/son/tests.py:122) |
| `RecommendationTests.test_night_shift_and_dst()` | метод | [133](backend/backend_2/son/tests.py:133) |
| `RecommendationTests.test_missing_wake_time_or_birth_date()` | метод | [146](backend/backend_2/son/tests.py:146) |
| `DiaryTests` | класс (TestCase) | [157](backend/backend_2/son/tests.py:157) |
| `DiaryTests.setUp()` | метод | [158](backend/backend_2/son/tests.py:158) |
| `DiaryTests.test_overnight_duration_awake_and_day_attribution()` | метод | [162](backend/backend_2/son/tests.py:162) |
| `DiaryTests.test_dst_duration_uses_real_time()` | метод | [169](backend/backend_2/son/tests.py:169) |
| `DiaryTests.test_naps_multiple_and_daily_total()` | метод | [174](backend/backend_2/son/tests.py:174) |
| `DiaryTests.test_validation_rules()` | метод | [182](backend/backend_2/son/tests.py:182) |
| `DiaryTests.test_overlap_and_duplicate_rejected()` | метод | [192](backend/backend_2/son/tests.py:192) |
| `DiaryTests.test_db_constraints()` | метод | [202](backend/backend_2/son/tests.py:202) |
| `DiaryTests.test_web_crud_and_quality_validation()` | метод | [211](backend/backend_2/son/tests.py:211) |
| `DiaryTests.test_missing_days_not_zero()` | метод | [235](backend/backend_2/son/tests.py:235) |
| `DiaryTests.test_nap_only_day_is_incomplete_not_short()` | метод | [247](backend/backend_2/son/tests.py:247) |
| `DiaryTests.test_last_night_prefill_after_midnight()` | метод | [256](backend/backend_2/son/tests.py:256) |
| `DiaryTests.test_historical_age_categories()` | метод | [264](backend/backend_2/son/tests.py:264) |
| `DiaryTests.test_quality_and_consistency()` | метод | [271](backend/backend_2/son/tests.py:271) |
| `PageAndApiTests` | класс (TestCase) | [281](backend/backend_2/son/tests.py:281) |
| `PageAndApiTests.setUp()` | метод | [282](backend/backend_2/son/tests.py:282) |
| `PageAndApiTests.test_pages_render_in_three_languages()` | метод | [286](backend/backend_2/son/tests.py:286) |
| `PageAndApiTests.test_sidebar_order_after_my_health()` | метод | [297](backend/backend_2/son/tests.py:297) |
| `PageAndApiTests.test_empty_and_missing_profile_states()` | метод | [304](backend/backend_2/son/tests.py:304) |
| `PageAndApiTests.test_settings_and_target_choices()` | метод | [313](backend/backend_2/son/tests.py:313) |
| `PageAndApiTests.test_api_crud_no_put_and_idor()` | метод | [328](backend/backend_2/son/tests.py:328) |
| `PageAndApiTests.test_csrf_enforced()` | метод | [359](backend/backend_2/son/tests.py:359) |
| `PageAndApiTests.test_private_caching_and_admin_not_registered()` | метод | [366](backend/backend_2/son/tests.py:366) |
| `PageAndApiTests.test_suspended_account_loses_access()` | метод | [373](backend/backend_2/son/tests.py:373) |
| `FamilyAndExportTests` | класс (TestCase) | [379](backend/backend_2/son/tests.py:379) |
| `FamilyAndExportTests.setUp()` | метод | [380](backend/backend_2/son/tests.py:380) |
| `FamilyAndExportTests.h()` | метод | [392](backend/backend_2/son/tests.py:392) |
| `FamilyAndExportTests.test_separate_profiles_and_recommendations()` | метод | [395](backend/backend_2/son/tests.py:395) |
| `FamilyAndExportTests.test_viewer_read_only_and_revocation()` | метод | [405](backend/backend_2/son/tests.py:405) |
| `FamilyAndExportTests.test_export_requires_permission()` | метод | [416](backend/backend_2/son/tests.py:416) |
| `FamilyAndExportTests.test_owner_csv_and_pdf_and_formula_protection()` | метод | [431](backend/backend_2/son/tests.py:431) |
| `FamilyAndExportTests.test_admin_roles_cannot_read_sleep()` | метод | [449](backend/backend_2/son/tests.py:449) |
| `FamilyAndExportTests._grant()` | метод | [460](backend/backend_2/son/tests.py:460) |
| `NotificationTests` | класс (TestCase) | [467](backend/backend_2/son/tests.py:467) |
| `NotificationTests.setUp()` | метод | [468](backend/backend_2/son/tests.py:468) |
| `NotificationTests.run_at()` | метод | [474](backend/backend_2/son/tests.py:474) |
| `NotificationTests.kinds()` | метод | [479](backend/backend_2/son/tests.py:479) |
| `NotificationTests.test_reminders_generated_once_with_correct_times()` | метод | [483](backend/backend_2/son/tests.py:483) |
| `NotificationTests.test_preferences_quiet_hours_and_changes()` | метод | [494](backend/backend_2/son/tests.py:494) |
| `NotificationTests.test_weekly_summary_and_suspension()` | метод | [513](backend/backend_2/son/tests.py:513) |
| `NotificationTests.test_family_revocation_stops_reminders()` | метод | [523](backend/backend_2/son/tests.py:523) |

## Миграции приложения `sleep` (код в backend_2/son/migrations)

| Файл | Что делает |
|---|---|
| [0001_initial.py](backend/backend_2/son/migrations/0001_initial.py) | Создаёт таблицы SleepPlan и SleepRecord |
| [0002_rename_models.py](backend/backend_2/son/migrations/0002_rename_models.py) | RenameModel → PlanSna, ZapisSna (данные сохранены) |
| [0003_soft_delete.py](backend/backend_2/son/migrations/0003_soft_delete.py) | Поле udaleno_v (мягкое удаление), уникальность только для активных |
