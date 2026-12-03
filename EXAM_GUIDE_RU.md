# MY HEALTH — руководство к экзамену (Python Backend и Django)

Весь код ниже — настоящий рабочий код проекта: Django импортирует и выполняет его при каждом запросе.
Точные номера строк смотрите в [EXAM_CODE_MAP.md](EXAM_CODE_MAP.md).

## Где что лежит

```
MY HEALTH/
  backend/
    manage.py, config/        настройки (settings.py), главный urls.py, wsgi
    backend_2/                ← основной «экзаменационный» backend (Django-приложение)
      apps.py                 Backend2Config, ready() подключает сигналы
      middleware.py           4 собственных Middleware
      signals.py              8 обработчиков сигналов
      permissions.py          проверка владельца, право экспорта (403)
      authentication.py       регистрация, вход (MFA), выход, профиль, пароли
      forms.py                формы аккаунта + StilFormyMixin для всех форм проекта
      admin.py                Django Admin (только суперпользователь)
      deletion.py             мягкое и жёсткое удаление
      managers.py             собственный QuerySet и Manager
      son/                    приложение «Сон и восстановление» (app label 'sleep')
        models.py  forms.py  fbv.py  cbv.py  urls.py  servisy.py  rekomendacii.py
        api_views.py  serializers.py  templates/sleep/  migrations/  tests.py
      tests.py                тесты, доказывающие что проект выполняет код backend_2
    apps/                     остальные модули (лекарства, рецепты, анализы, семья, ИИ…)
    templates/  static/       frontend: общие HTML-шаблоны, CSS, JS (отдельно от Python)
  deploy/, Dockerfile         инфраструктура (Docker, Nginx, Gunicorn)
  docs/                       документация
```

Сложные интеграции (Gemini/ИИ, OCR, шифрование, резервные копии, мониторинг) остаются в своих модулях
(`apps/ai_assistant`, `apps/core/backup.py`, `apps/core/malware.py`, `deploy/`). Они не входят в темы
лекций и нужны отдельно от основных файлов экзамена.

## Таблица соответствия

| Лекция | Файл | Класс / функция | Страница |
|---|---|---|---|
| 1. MVT 1 | `backend/config/urls.py`, `backend_2/son/urls.py`, `backend_2/son/fbv.py` | `urlpatterns`, `panel_sna` | /app/sleep/ |
| 2. MVT 2 | `backend_2/son/templates/sleep/dashboard.html`, `templates/app_base.html`, `static/js/sleep-charts.js` | `panel_sna` (контекст) | /app/sleep/ |
| 3. MVT 3 | `backend_2/son/models.py`, `migrations/0001–0003`, `backend_2/admin.py` | `ZapisSna`, `PlanSna`, `AdminPolzovateley` | /admin/ |
| 4. MVT 4 | `backend_2/son/fbv.py` | `nastroyki_sna`, `vosstanovit_zapis`, `udalit_zapis_navsegda` | /app/sleep/settings/, /app/sleep/trash/ |
| 5. MVT 5 | `backend_2/managers.py`, `backend_2/son/servisy.py` | `ZapisSnaQuerySet`, `proverit_zapis` | /app/sleep/records/ |
| 6. MVT 6 | `backend_2/son/servisy.py`, `apps/notifications/scheduler.py`, `apps/core/views.py` | `statistika`, `svodka` | /app/analytics/sleep/ |
| 7. MVT 7 | `backend_2/authentication.py` | `Registraciya`, `VhodPolzovatelya`, `VyhodPolzovatelya` | /accounts/register/, /accounts/login/ |
| 8. Forms | `backend_2/forms.py`, `backend_2/son/forms.py` | `FormaRegistracii`, `FormaVhoda`, `FormaZapisiSna`, `FormaPlanaSna` | /accounts/register/, /app/sleep/records/add/ |
| 9. CBV | `backend_2/son/cbv.py` | `SpisokZapiseySna`, `DetaliZapisiSna`, `SozdanieZapisiSna`, `IzmenenieZapisiSna`, `UdalenieZapisiSna` | /app/sleep/records/… |
| 10. Permissions | `backend_2/permissions.py`, `apps/family/middleware.py`, `apps/platform_admin/rbac.py` | `TolkoSvoiObektyMixin`, `proverit_pravo_eksporta`, `admin_view` | /app/sleep/records/<id>/, /management/ |
| 11. Save/Delete | `backend_2/deletion.py`, `backend_2/son/models.py` | `MyagkoeUdalenieModel`, `ZapisSna.save()` | /app/sleep/trash/ |
| 12. Signals | `backend_2/signals.py`, `backend_2/apps.py` | `pri_vhode`, `udalit_profili_semyi`, `ready()` | вход, удаление |
| 13. Middleware | `backend_2/middleware.py`, `backend/config/settings.py` (`MIDDLEWARE`) | `ChasovoyPoyasMiddleware`, `YazykPolzovatelyaMiddleware` | все страницы |
| 14. Middleware (практика) | `backend_2/middleware.py`, `apps/accounts/middleware.py`, `apps/family/middleware.py` | `ProverkaZdorovyaMiddleware`, `MetrikiZaprosovMiddleware`, `MFAMiddleware` | /healthz, /readyz |

---

## Лекция 1. Django MVT 1 — Project, App, URL, View

1. **Что это.**
   - Django-проект — это настройки и главный `urls.py`. Приложение (app) — модуль с моделями, видами и шаблонами.
   - MVT: Model (данные) → View (логика) → Template (HTML).
   - В MVC роль «контроллера» в Django выполняют View и URLconf.
2. **Зачем.** Разделить данные, логику и отображение.
3. **Где в MY HEALTH.** Проект `backend/config`. Приложение `backend_2/son`, подключено в `INSTALLED_APPS` как
   `backend_2.son.apps.SonConfig` с `label = 'sleep'`.
4. **Файлы.** `backend/config/urls.py` (строка `path('', include('backend_2.son.urls'))`), затем
   `backend_2/son/urls.py`.
5. **Показать.** `urlpatterns` в `son/urls.py` и функцию `fbv.panel_sna`.
6. **Как работает.**
   - Браузер открывает `/app/sleep/`.
   - Django ищет совпадение в `config/urls.py`, переходит в `son/urls.py` и вызывает `panel_sna(zapros)`.
   - Вид берёт данные из моделей и отдаёт шаблон через `render()`.
7. **Вопросы и ответы.**
   - *Чем app отличается от project?* Project — настройки всего сайта; app — отдельная функция (сон), её можно
     подключать в разные проекты.
   - *Что такое `app_name = 'sleep'`?* Пространство имён URL: `reverse('sleep:dashboard')`.
   - *Зачем `label`?* Таблицы и миграции остались под меткой `sleep`, хотя код переехал в `backend_2`.

## Лекция 2. Django MVT 2 — Templates, Static, передача данных

1. **Что это.** Шаблон — HTML с тегами Django. Статика — CSS, JS и картинки.
2. **Зачем.** Показать данные из Python в HTML.
3. **Где.** `panel_sna` передаёт словарь контекста (`'s'`, `'stats'`, `'recent'`…) в `sleep/dashboard.html`.
4. **Файлы.** `backend_2/son/templates/sleep/dashboard.html`, базовый `backend/templates/app_base.html`,
   `backend/static/css/app.css`, `backend/static/js/sleep-charts.js`.
5. **Показать.** `{% extends 'app_base.html' %}`, `{% block page %}`, `{% for t in tips %}`, `{% url 'sleep:records' %}`,
   `{% static 'js/sleep-charts.js' %}`, `{{ chart_payload|json_script:"sleep-chart-data" }}`, фильтр `|duration`
   (`templatetags/sleep_tags.py`).
6. **Как работает.**
   - `render(zapros, 'sleep/dashboard.html', kontekst)` находит шаблон в папке `templates` приложения.
   - Значения подставляются с автоэкранированием (защита от XSS).
   - JS получает данные через `json_script` и рисует графики.
7. **Вопросы и ответы.**
   - *Где Django ищет шаблоны?* В `TEMPLATES['DIRS']` и в папках `templates` приложений (`APP_DIRS`).
   - *Зачем `{% static %}`?* Он строит правильный URL статики (`STATIC_URL`).
   - *Что делает `extends`?* Наследует общий макет: шапку, меню, подвал.

## Лекция 3. Django MVT 3 — Models, ORM, миграции, Admin

1. **Что это.**
   - Модель — Python-класс, по которому создаётся таблица.
   - ORM — запросы к базе через Python.
   - Миграции — история изменений схемы базы.
2. **Зачем.** Работать с базой без SQL и безопасно менять схему.
3. **Где.** `backend_2/son/models.py`, классы `PlanSna` и `ZapisSna`.
4. **Поля, которые можно показать.**
   - `ForeignKey(User, related_name='sleep_records')` и `OneToOneField(User, related_name='sleep_plan')`.
   - `DateTimeField` (`sleep_start`, `woke_at`), `DateField` (`local_date`), `TimeField` (`wake_time`).
   - `PositiveIntegerField` и `PositiveSmallIntegerField` (наследники `IntegerField`), `BooleanField`
     (`remind_*`), `TextField` (`notes`), `CharField` с `choices`.
   - `class Meta` (`ordering`, `indexes`, `constraints`) и `__str__()`.
   - `DecimalField` есть в `apps/health/models.py` (`Measurement.value`).
   - `ManyToManyField` есть в `apps/doctors/models.py` (`Clinic.specialties`), а `User.groups` используется для
     ролей RBAC.
5. **Миграции.**
   - `0001_initial`.
   - `0002_rename_models` — `RenameModel` SleepRecord→ZapisSna: данные сохранены, таблица переименована.
   - `0003_soft_delete` — новое поле и условная уникальность.
6. **Admin.**
   - `backend_2/admin.py`: класс `AdminPolzovateley(ModelAdmin)` и функция `tolko_superpolzovatel`.
   - Медицинские модели (в том числе сон) в админке **не регистрируются** — это защита приватности.
7. **Вопросы и ответы.**
   - *Что делает `makemigrations` и `migrate`?* Первая создаёт файл миграции, вторая применяет его к базе.
   - *Что такое `related_name`?* Имя обратной связи: `polzovatel.sleep_records.all()`.
   - *Зачем `Meta.constraints`?* Правила проверяются самой базой: например, `woke_at > sleep_start`.
   - *Почему сон не в админке?* Это медицинские данные; админ не должен их читать.

## Лекция 4. Django MVT 4 — Function-Based Views, GET/POST, CRUD

1. **Что это.** Вид-функция принимает `zapros` (request) и возвращает ответ.
2. **Зачем.** Это самый простой способ обработать GET (показать) и POST (сохранить).
3. **Где.** `backend_2/son/fbv.py`.
4. **Показать.**
   - `nastroyki_sna`:
     - `if zapros.method == 'POST'`: форма с данными → `is_valid()` → `save()` → `redirect('sleep:dashboard')`;
     - иначе пустая форма → `render()`.
   - `udalit_zapis_navsegda`: GET показывает подтверждение, POST удаляет.
   - `vosstanovit_zapis`: декоратор `@require_POST`.
   - Все функции защищены `@login_required`.
   - Объект берётся через `poluchit_svoy_obekt` (`get_object_or_404` с проверкой владельца).
5. **Ещё FBV-CRUD.** `apps/health/views.py` (измерения): `measurement_create/edit/delete`.
6. **Как работает CSRF.** Каждая форма с POST содержит `{% csrf_token %}`; `CsrfViewMiddleware` отклоняет POST
   без токена (тест `test_csrf_enforced`).
7. **Вопросы и ответы.**
   - *Зачем `redirect` после POST?* Паттерн PRG: обновление страницы не отправит форму повторно.
   - *Что вернёт `get_object_or_404` для чужой записи?* 404 — мы не показываем, что запись существует.

## Лекция 5. Django MVT 5 — QuerySet, фильтрация, Lookup

1. **Что это.** QuerySet — ленивый запрос к базе. Lookup — условие вида `поле__оператор`.
2. **Где.** `backend_2/managers.py`, класс `ZapisSnaQuerySet`:
   - `polzovatelya()` → `filter(user=…)`;
   - `za_period()` → `local_date__gte / __lte`;
   - `peresekayutsya()` → `sleep_start__lt / woke_at__gt`;
   - `aktivnye()` и `udalennye()` → `udaleno_v__isnull`.
3. **Использование.**
   - `servisy.proverit_zapis`:
     `ZapisSna.objects.polzovatelya(p).peresekayutsya(nachalo, konec).exclude(pk=…).order_by('sleep_start').first()`.
   - `servisy.svodka`: `.filter(sleep_type=…).order_by('-woke_at').first()`.
   - `cbv.SpisokZapiseySna.get_context_data`: `.count()`.
   - Тесты: `.exists()`.
   - `Q` в `servisy.statistika` (`Count('id', filter=Q(sleep_type=…))`) и в `Meta.constraints`; `F` в
     `CheckConstraint(woke_at__gt=F('sleep_start'))`.
   - `update()` — в `MyagkoeUdalenieQuerySet.delete()`; `create()` — в тестах и `apps/family/services.py`.
4. **Как работает.** Запрос выполняется только при обращении к данным (итерация, `count()`, `first()`…).
5. **Вопросы и ответы.**
   - *Чем `filter` отличается от `get`?* `filter` возвращает QuerySet (0 и больше строк); `get` — один объект
     или ошибку.
   - *Зачем свой QuerySet?* Понятные названия (`za_period`) и одно место для условий.

## Лекция 6. Django MVT 6 — связи, N+1, оптимизация, Aggregation, Annotation

1. **Что это.**
   - Обратные связи: `user.sleep_records`.
   - Проблема N+1: один запрос на список и ещё N запросов на каждый элемент.
2. **Как решаем.**
   - `select_related` для ForeignKey и OneToOne — JOIN.
   - `prefetch_related` для «многих» — второй запрос.
3. **Где.**
   - `apps/notifications/scheduler.py`: `PlanSna.objects.select_related('user')`.
   - `apps/core/views.py`: `Medication.objects…prefetch_related('schedules')`.
   - `apps/analytics/report.py`: `prefetch_related('schedules')`.
4. **Агрегация.** `backend_2/son/servisy.py`, функция `statistika`:
   - `qs.values('local_date').annotate(total=Sum(...), records=Count('id'), quality_day=Avg('quality'))` —
     итоги по каждому дню одним запросом;
   - `qs.aggregate(quality_avg=Avg(...), shortest=Min(...), longest=Max(...))` — итоги за весь период.
5. **Вопросы и ответы.**
   - *Разница `aggregate` и `annotate`?* `aggregate` возвращает один словарь на весь QuerySet; `annotate`
     добавляет значение каждой строке или группе.
   - *Когда `select_related`, а когда `prefetch_related`?* Первый для FK и O2O (один JOIN), второй для обратных
     FK и M2M.

## Лекция 7. Django MVT 7 — Authentication, Sessions, Register, Login, Logout

1. **Где.** `backend_2/authentication.py`.
2. **Регистрация.** `Registraciya(FormView)`: `form.save()` → `login(self.request, polzovatel)` → создаётся сессия.
3. **Вход.** `VhodPolzovatelya(LoginView)`:
   - если у пользователя включена двухэтапная проверка (MFA), сессия меняет ключ (`cycle_key()`), в неё
     пишется «ожидающий вход», и пользователь идёт на ввод кода;
   - без MFA — обычный вход;
   - без «запомнить меня» — `set_expiry(0)`: сессия живёт до закрытия браузера.
4. **Выход.** `VyhodPolzovatelya(LogoutView)` — только POST: это защита от выхода по чужой ссылке.
5. **Защита от подбора.** `FormaVhoda.clean()` вызывает `login_blocked` (`apps/accounts/throttle.py`): 5 попыток
   на аккаунт за 15 минут.
6. **Сессии.**
   - `SessionMiddleware` хранит сессию.
   - `AuthenticationMiddleware` кладёт пользователя в `request.user`.
   - Настройки: `SESSION_COOKIE_AGE`, `SESSION_COOKIE_HTTPONLY`, `SESSION_COOKIE_SECURE` (в продакшене).
7. **Вопросы и ответы.**
   - *Где хранится сессия?* В базе (`django_session`); у браузера только cookie с ключом.
   - *Почему пароль не хранится?* Хранится хэш (`set_password`).

## Лекция 8. Work with Forms — ModelForm, валидация

1. **Где.** `backend_2/forms.py` и `backend_2/son/forms.py`.
2. **`FormaRegistracii(ModelForm)`.**
   - `Meta.model` и `fields`.
   - `clean_email()` — проверка одного поля, `ValidationError`.
   - `clean()` — проверка нескольких полей (два пароля совпадают, сложность пароля).
   - `save(commit=True)` — переопределение: `set_password`.
3. **`FormaZapisiSna`.** В `clean()` вызывает `servisy.proverit_zapis`: пробуждение позже засыпания, нет
   пересечения с другой записью и т. д.
4. **В видах.** `forma.is_valid()` → `forma.cleaned_data[...]` → `forma.save()` (`fbv.nastroyki_sna`,
   `cbv.FormaZapisiMixin.form_valid`).
5. **`StilFormyMixin`.** Общий mixin: добавляет CSS-классы всем формам проекта (его используют формы лекарств,
   измерений, рецептов, анализов и сна).
6. **Вопросы и ответы.**
   - *Что делает `is_valid()`?* Запускает все проверки и заполняет `cleaned_data` и `errors`.
   - *`clean_<поле>` или `clean`?* Первый проверяет одно поле, второй — связь между полями.

## Лекция 9. CRUD with CBV

1. **Где.** `backend_2/son/cbv.py`.
2. **Виды.**
   - `SpisokZapiseySna(ListView)`: `paginate_by = 20`, `get_context_data()` добавляет `total`.
   - `DetaliZapisiSna(DetailView)`: страница одной записи `/app/sleep/records/<id>/`.
   - `SozdanieZapisiSna(CreateView)`: `get_initial()` (данные «прошлой ночи»), `get_form_kwargs()`.
   - `IzmenenieZapisiSna(UpdateView)`.
   - `UdalenieZapisiSna(DeleteView)`: `success_url`, `form_valid()` → мягкое удаление.
   - `KorzinaSna(ListView)`: свой `get_queryset()`.
3. **Общие mixin'ы.**
   - `FormaZapisiMixin`: `form_valid()` с проверкой на сервере, `form_invalid()` при ошибке.
   - `TolkoSvoiObektyMixin`: `LoginRequiredMixin` и `get_queryset()` только по своему профилю.
4. **Ещё CBV.** `authentication.ProfilPolzovatelya(UpdateView)`, где `get_object()` всегда возвращает себя.
5. **Вопросы и ответы.**
   - *Где CBV берёт объект?* `get_object()` → `get_queryset().get(pk=…)`; у нас queryset уже отфильтрован по
     владельцу.
   - *Порядок вызова?* `dispatch` → `get`/`post` → `get_form` → `form_valid` или `form_invalid`.

## Лекция 10. Permissions

1. **`login_required` и `LoginRequiredMixin`.** Во всех видах сна (`fbv.py`, `TolkoSvoiObektyMixin`).
2. **Проверка владельца.** `permissions.poluchit_svoy_obekt` и `TolkoSvoiObektyMixin` → чужая запись даёт **404**.
3. **Права семьи (роли).** `apps/family/middleware.py` (`ProfileContextMiddleware`):
   - `viewer` может только читать;
   - удалять может только `owner`;
   - иначе **403** (тест `test_viewer_cannot_delete_family_records`).
   - Правила записаны в `apps/family/services.py` (`can_write`, `can_delete`).
4. **Экспорт.** `permissions.proverit_pravo_eksporta` выбрасывает `EksportZapreshen(PermissionDenied)`, и
   аналитика отвечает **403**.
5. **RBAC администраторов.** `apps/platform_admin/rbac.py`:
   - возможности хранятся как Django permissions, проверка через `user.has_perm`;
   - декоратор `admin_view(cap)` в `apps/platform_admin/views.py` отдаёт страницу 403.
6. **Чего в проекте нет (честно).**
   - Декоратор `permission_required` не используется: вместо него свой `admin_view`, который ещё и пишет отказ
     в аудит.
   - `HttpResponseForbidden` не используется: 403 отдаётся через `PermissionDenied` или `render(..., status=403)`.
7. **Вопросы и ответы.**
   - *Почему для чужой записи 404, а не 403?* Чтобы не раскрывать, что такая запись существует.
   - *Где проверяется MFA для админа?* `apps/accounts/middleware.py` (`MFAMiddleware`).

## Лекция 11. Save and Delete

1. **Переопределение `save()`.** `ZapisSna.save()` сам считает `duration_minutes` (в реальных минутах через UTC) и
   `local_date` (день пробуждения), потом вызывает `super().save()`.
2. **Мягкое удаление.** `backend_2/deletion.py`, класс `MyagkoeUdalenieModel`:
   - `delete()` только ставит `udaleno_v`;
   - `vosstanovit()` возвращает запись;
   - `udalit_navsegda()` вызывает настоящий `super().delete()` (жёсткое удаление).
   - `MyagkoeUdalenieQuerySet.delete()` — мягкое удаление сразу для многих записей (через `update()`).
3. **Менеджеры.**
   - `ZapisSna.objects` (`AktivnyeZapisiManager`) не видит удалённые записи.
   - `ZapisSna.vse_zapisi` видит всё (корзина).
4. **Где на сайте.**
   - «Удалить» → корзина `/app/sleep/trash/` → «Восстановить» или «Удалить навсегда».
   - Удаление аккаунта (CASCADE) стирает данные полностью.
5. **Вопросы и ответы.**
   - *Почему удалённая запись не мешает новой?* Уникальность `UniqueConstraint(..., condition=udaleno_v IS NULL)`
     действует только для активных записей.
   - *Не попадут ли удалённые записи в статистику?* Нет: статистика использует `objects`, который их скрывает.

## Лекция 12. Django Signals

1. **Где.** `backend_2/signals.py`. Подключаются в `Backend2Config.ready()` (`backend_2/apps.py`).
2. **Используются.**
   - `user_logged_in`, `user_logged_out`, `user_login_failed` → `pri_vhode`, `pri_vyhode`, `pri_oshibke_vhoda`
     (запись в аудит; при ошибке хранится только HMAC от e-mail).
   - `pre_delete` для User → `udalit_profili_semyi`: при удалении аккаунта удаляются детские профили.
   - `post_delete` для FamilyMember, PrescriptionDocument, LabDocument → удаление фото и файлов с диска.
   - `post_save` — в `apps/notifications/signals.py`: новое событие создаёт уведомление.
3. **Не используются (честно).**
   - `pre_save` и `post_init`: расчёт длительности сделан в `save()` — это понятнее и без побочных эффектов.
   - `pre_init`: проекту не нужен.
   - `m2m_changed`: роли меняются только через `platform_admin/services.set_roles`, где изменение уже пишется
     в аудит; отдельный сигнал записал бы событие дважды.
4. **Вопросы и ответы.**
   - *Зачем `ready()`?* Сигналы надо подключить, когда все модели загружены.
   - *`post_delete` или `delete()`?* Сигнал срабатывает и при каскадном удалении, когда метод `delete()` модели
     не вызывается.

## Лекция 13. Django Middleware

1. **Что это.** Слой, через который проходит каждый запрос (сверху вниз) и каждый ответ (снизу вверх).
2. **Где.** `backend_2/middleware.py`, список `MIDDLEWARE` в `backend/config/settings.py`.
3. **Шаблон класса.**
   - `__init__(self, get_response)` — один раз при старте.
   - `__call__(self, request)`: код до `self.get_response(request)` обрабатывает запрос, код после —
     ответ.
4. **Собственные Middleware в `backend_2`.**
   - `ChasovoyPoyasMiddleware` — включает часовой пояс профиля и в `finally` выключает его.
   - `YazykPolzovatelyaMiddleware` — язык из настроек человека; ставит заголовок ответа `Content-Language`.
   - `MetrikiZaprosovMiddleware` — считает запросы, ошибки и время ответа.
   - `ProverkaZdorovyaMiddleware` — `/healthz` и `/readyz`.
5. **Встроенные Middleware.**
   - `SecurityMiddleware` — HTTPS и HSTS.
   - `SessionMiddleware` — сессия.
   - `CsrfViewMiddleware` — CSRF-токен.
   - `AuthenticationMiddleware` — `request.user`.
6. **Вопросы и ответы.**
   - *Почему порядок важен?* `AuthenticationMiddleware` использует сессию, поэтому он стоит после
     `SessionMiddleware`. Наш `YazykPolzovatelyaMiddleware` стоит после `ProfileContextMiddleware`, потому что
     ему нужен `request.account`.

## Лекция 14. Middleware на практике — архитектура MY HEALTH

Порядок (`settings.MIDDLEWARE`) и смысл:

1. `ProverkaZdorovyaMiddleware` стоит первым и отвечает на `/healthz` сразу, без проверки хоста и HTTPS: это
   нужно Docker и Nginx.
2. `MetrikiZaprosovMiddleware` измеряет время всех следующих слоёв.
3. `SecurityMiddleware`, затем `SecurityHeadersMiddleware` (`apps/core/security.py`: CSP и запрет кэширования
   личных страниц).
4. `SessionMiddleware`, `LocaleMiddleware`, `CommonMiddleware`, `CsrfViewMiddleware`, `AuthenticationMiddleware`.
5. `MFAMiddleware` (`apps/accounts/middleware.py`): без второго фактора нет доступа к админ-разделам.
6. `MessageMiddleware`, `XFrameOptionsMiddleware`.
7. `ProfileContextMiddleware` (`apps/family/middleware.py`) подменяет `request.user` на открытый семейный профиль
   и проверяет роль.
8. `YazykPolzovatelyaMiddleware`, затем `ChasovoyPoyasMiddleware`.
9. `FeatureFlagMiddleware` (`apps/platform_admin/middleware.py`) отключает необязательные модули.

Вопросы и ответы:
- *Может ли Middleware остановить запрос?* Да: вернуть ответ, не вызывая `get_response`. Так делают
  `ProverkaZdorovyaMiddleware` (`/healthz`) и `ProfileContextMiddleware` (403).
- *Как доказать, что работает ваш Middleware?* Тест `backend_2/tests.py::test_middleware_runs`: заголовок
  `Content-Language` и счётчик запросов меняются.

---

## Русские названия: что переименовано и что нет

- **Переименовано:**
  - классы `ZapisSna`, `PlanSna`, `FormaZapisiSna`, `FormaPlanaSna`, `FormaRegistracii`, `FormaVhoda`,
    `FormaProfilya`, `Spisok…`/`Detali…`/`Sozdanie…`/`Izmenenie…`/`Udalenie…`, Middleware, admin;
  - функции `panel_sna`, `nastroyki_sna`, `svodka`, `statistika`, `rasschitat_vozrast`, `pri_vhode` и др.;
  - модули `servisy.py`, `rekomendacii.py`.
- **Не переименовано (по технической причине):**
  - **поля базы** (`sleep_start`, `woke_at`, `user`…): их имена — публичный контракт REST API
    (`/api/v1/sleep/`) и колонки таблиц;
  - **ключи контекста шаблонов и JSON** (`s`, `stats`, `chart_payload`), имена URL (`sleep:records`) и имена
    тегов шаблонов (`duration`, `age_label`): на них ссылаются шаблоны, JavaScript и другие модули;
  - **встроенные имена Django** (`save`, `delete`, `get_queryset`, `form_valid`, `objects` и т. д.).

## Как проверить, что backend_2 работает

Команды:

```bash
cd backend
```

```bash
python manage.py check
```

```bash
python manage.py test backend_2
```

Что можно показать на сайте (http://localhost:8010):

| Действие | Где |
|---|---|
| Записать сон | /app/sleep/records/add/?last_night=1 |
| Открыть запись | /app/sleep/records/<id>/ |
| Удалить в корзину | кнопка «Удалить» у записи |
| Восстановить или удалить навсегда | /app/sleep/trash/ |
