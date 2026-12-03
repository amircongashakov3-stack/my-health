"""Medical safety notices, kept as data so more languages can be added.

Each notice has a stable key and one text per language code. Pages show the
notice in the interface language plus English (Stage 14); the API returns all
languages. Tajik texts (Stage 14) are pending professional medical/linguistic
review — see docs/medical-glossary.md."""

LANGUAGES = ('en', 'ru', 'tg')

NOTICES = {
    'substitution': {
        'en': 'Do not change, replace or stop a medicine because of this page. Switching to another product '
              'must be confirmed by a qualified doctor or pharmacist.',
        'ru': 'Не меняйте, не заменяйте и не прекращайте приём лекарства на основании этой страницы. Переход '
              'на другой препарат должен подтвердить врач или фармацевт.',
    },
    'not_equivalence': {
        'en': 'Matching documented characteristics do not establish therapeutic equivalence. Inactive '
              'ingredients, manufacturing, approved uses and registration can differ.',
        'ru': 'Совпадение документально подтверждённых характеристик не означает терапевтической '
              'эквивалентности. Вспомогательные вещества, производство, зарегистрированные показания и '
              'регистрация могут отличаться.',
    },
    'no_ranking': {
        'en': 'Products are listed by name. MY HEALTH does not rank medicines by suitability, and a price never '
              'outweighs a difference in characteristics.',
        'ru': 'Препараты перечислены по названию. MY HEALTH не ранжирует лекарства по пригодности, и цена '
              'никогда не перевешивает различия в характеристиках.',
    },
    'jurisdiction': {
        'en': 'Registration and prescription status apply only in the country that issued them. Regulatory '
              'classifications of other countries (for example US therapeutic-equivalence codes) are not used.',
        'ru': 'Регистрация и рецептурный статус действуют только в стране, которая их выдала. Классификации '
              'регуляторов других стран (например, коды терапевтической эквивалентности США) не используются.',
    },
    'demo': {
        'en': 'DEMO: fictional products, prices and availability for trying the app. They are not real '
              'medicines and nothing marked DEMO is verified.',
        'ru': 'DEMO: вымышленные препараты, цены и наличие для знакомства с приложением. Это не настоящие '
              'лекарства, и данные с пометкой DEMO не проверены.',
    },
    'informational_link': {
        'en': 'A link is information for you only. It does not change your prescription, dose, instructions, '
              'schedule, reminders or stock.',
        'ru': 'Связь — только информация для вас. Она не меняет ваш рецепт, дозу, инструкции, расписание, '
              'напоминания или запас.',
    },
}

# Tajik (Stage 14) — pending professional review.
TAJIK = {'substitution': 'Бо сабаби ин саҳифа доруро иваз накунед, ба дигараш иваз накунед ва қабули онро қатъ накунед. Гузаштан ба маҳсулоти дигарро бояд духтур ё фармасевти соҳибихтисос тасдиқ кунад.',
    'not_equivalence': 'Мувофиқати хусусиятҳои ҳуҷҷатгузоришуда баробарарзиши табобатиро исбот намекунад. Моддаҳои ёрирасон, истеҳсол, нишондодҳои тасдиқшуда ва бақайдгирӣ метавонанд фарқ кунанд.',
    'no_ranking': 'Маҳсулот аз рӯи ном номбар шудаанд. MY HEALTH доруҳоро аз рӯи мувофиқат рейтинг намекунад ва нарх ҳеҷ гоҳ аз фарқи хусусиятҳо муҳимтар ҳисоб намешавад.',
    'jurisdiction': 'Бақайдгирӣ ва ҳолати рецептӣ танҳо дар кишваре эътибор доранд, ки онҳоро додааст. Таснифоти мақомоти танзимкунандаи кишварҳои дигар (масалан, рамзҳои баробарарзиши табобатии ИМА) истифода намешаванд.',
    'demo': 'DEMO: маҳсулот, нархҳо ва мавҷудияти сохта барои шиносоӣ бо барнома. Онҳо доруҳои воқеӣ нестанд ва ҳеҷ чизи бо нишони DEMO тасдиқ нашудааст.',
    'informational_link': 'Пайванд танҳо маълумот барои шумост. Он рецепт, воя, дастурҳо, ҷадвал, ёдраскуниҳо ё захираи шуморо тағйир намедиҳад.'}
for _key, _text in TAJIK.items():
    NOTICES[_key]['tg'] = _text

COMPARISON = ('substitution', 'not_equivalence', 'no_ranking', 'jurisdiction')


def notices(*keys):
    return [{'key': key, **NOTICES[key]} for key in keys]
