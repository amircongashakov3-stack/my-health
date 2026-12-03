# Medical glossary — English / Русский / Тоҷикӣ (Stage 14)

These are the interface terms MY HEALTH uses consistently in all three languages.

**Status: not clinically validated.** The Russian and Tajik terms were prepared for the
interface. A qualified medical translator or clinician must review them before production
use. Rows marked **⚠ review** are the ones most in need of professional review: Tajik
medical terminology varies between sources, and some terms are borrowed from Russian.

Never translated (shown exactly as entered or printed): medicine names, active ingredients,
strengths, prescription and instruction text, laboratory test names, values, units,
reference ranges, document text, doctor/clinic names and user notes. Units are never
converted.

| English | Русский | Тоҷикӣ | Note |
|---|---|---|---|
| Medicine / medication | Лекарство | Дору | |
| Prescription | Рецепт | Дорухат | |
| Dose | Доза | Воя | ⚠ review (also «миқдори қабул») |
| Strength (of a product) | Дозировка | Вояи модда | ⚠ review |
| Active ingredient | Действующее вещество | Моддаи таъсиркунанда | |
| Active moiety | Активная часть молекулы | Қисми фаъоли молекула | ⚠ review |
| Salt / ester | Соль / эфир | Намак / эфир | ⚠ review |
| Dosage form | Лекарственная форма | Шакли доруворӣ | |
| Route of administration | Путь введения | Роҳи ворид кардан | ⚠ review |
| Immediate / extended release | Немедленное / пролонгированное высвобождение | Озодшавии фаврӣ / дарозмуддат | ⚠ review |
| INN | МНН | НБП (номи байналмилалии патентнашуда) | ⚠ review |
| Prescription only | Только по рецепту | Танҳо бо дорухат | |
| Tablet / capsule / syrup | Таблетка / капсула / сироп | Ҳаб / капсула / шарбат | |
| Injection | Инъекция | Сӯзандору | |
| Suppository | Суппозиторий | Шамча | ⚠ review |
| Lab report / lab test | Анализ / показатель | Таҳлил / нишондиҳанда | |
| Reference range (printed by the lab) | Референсный диапазон | Диапазони истинодӣ | ⚠ review |
| Within / above / below the lab's range | В / выше / ниже диапазона лаборатории | Дар / болотар аз / пасттар аз диапазони лаборатория | |
| Sample collected on | Дата взятия образца | Санаи гирифтани намуна | |
| Blood pressure | Давление (артериальное) | Фишори хун | |
| Systolic / diastolic | Систолическое / диастолическое | Систолӣ / диастолӣ | |
| mmHg | мм рт. ст. | мм сутуни симоб | unit labels in data stay as stored (`mmHg`) |
| Pulse (bpm) | Пульс (уд/мин) | Набз (зарба/дақ) | |
| Blood group | Группа крови | Гурӯҳи хун | |
| Allergy | Аллергия | Аллергия | |
| Chronic condition | Хроническое заболевание | Бемории музмин | |
| Emergency medical services | Служба скорой медицинской помощи | Хидмати ёрии таъҷилии тиббӣ | ⚠ review — safety text |
| Emergency department | Отделение неотложной помощи | Шӯъбаи ёрии таъҷилӣ | ⚠ review — safety text |
| Crisis line | Линия кризисной помощи | Хати кӯмаки бӯҳронӣ | ⚠ review — safety text |
| Chest pain / shortness of breath | Боль в груди / одышка | Дарди сина / тангии нафас | ⚠ review — used by urgent-signal screening |
| Stroke / heart attack | Инсульт / инфаркт | Инсулт / сактаи дил | ⚠ review — used by urgent-signal screening |
| Seizure | Судороги | Рагкашӣ | ⚠ review — used by urgent-signal screening |
| Overdose | Передозировка | Аз ҳад зиёд қабул кардани дору | ⚠ review — used by urgent-signal screening |
| Diagnosis | Диагноз | Ташхис | |
| Doctor / pharmacist | Врач / фармацевт | Духтур / дорусоз | |
| Specialty | Специальность | Ихтисос | |
| Appointment (request) | Запись (запрос) | Қабул (дархост) | |
| Taken / skipped / not recorded | Принято / пропущено / не отмечено | Қабул шуд / гузаронида шуд / қайд нашудааст | "not recorded" ≠ "missed" |
| Reminder | Напоминание | Ёдраскунӣ | |
| Stock (of a medicine) | Запас | Захира | |
| Family profile / caregiver / viewer / editor | Семейный профиль / опекун-помощник / наблюдатель / редактор | Профили оилавӣ / парастор / бинанда / муҳаррир | ⚠ review (legal meaning of roles) |
| Legal guardian / representative | Законный опекун / представитель | Васии қонунӣ / намояндаи қонунӣ | ⚠ review — legal term |
| Consent | Согласие | Розигӣ | |
| Not an official medical certificate | Не официальная медицинская справка | Маълумотномаи расмии тиббӣ нест | |

## Safety texts in Tajik

The AI Assistant's urgent/self-harm guidance, treatment-change warning and the
Medicine Alternatives safety notices exist in Tajik and are marked **pending professional
review** in the code (`apps/ai_assistant/services/safety.py`, `apps/alternatives/safety.py`).
Keyword screening of AI answers is less complete in Tajik, so Tajik answers always carry the
fixed treatment warning plus a "limited screening" note (fail closed). This is a risk
reduction, not a clinical guarantee.

The reviewed lab-test descriptions (Stage 11 catalog) exist **in English only** and are not
machine-translated; Russian and Tajik pages say so.
