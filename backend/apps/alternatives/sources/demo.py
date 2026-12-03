"""DEMO medicine catalogue: synthetic products for trying the comparison.

Everything here is fictional: brand names are invented ("Demora", "Fictiva",
"Sampla", "Mocklin", "Testaro" + the ingredient name), manufacturers are
marked "(fictional)", registration numbers start with "DEMO-". Real
international nonproprietary names are used so that search can be tried.
None of this is a real medicine or a verified fact; the DEMO source can never
produce a "verified" status.

The 14 products of the existing DEMO pharmacy catalogue are linked through
their stable external ids (``catalog_items``), never by name matching.
The loader is idempotent: a repeated run reports "unchanged".
"""

from ..models import ProductEvidence
from .base import run_import

UPDATED = '2026-11-01T00:00:00+00:00'

# id, name, moiety id or None, synonyms [(name, language, kind)]
INGREDIENTS = [
    ('paracetamol', 'Paracetamol', None, [('Acetaminophen', 'en', 'synonym'), ('Парацетамол', 'ru', 'local')]),
    ('ibuprofen', 'Ibuprofen', None, [('Ибупрофен', 'ru', 'local')]),
    ('caffeine', 'Caffeine', None, [('Кофеин', 'ru', 'local')]),
    ('amoxicillin', 'Amoxicillin', None, [('Амоксициллин', 'ru', 'local')]),
    ('amoxicillin-trihydrate', 'Amoxicillin trihydrate', 'amoxicillin', []),
    ('clavulanic-acid', 'Clavulanic acid', None, [('Клавулановая кислота', 'ru', 'local')]),
    ('potassium-clavulanate', 'Potassium clavulanate', 'clavulanic-acid', []),
    ('metformin', 'Metformin', None, [('Метформин', 'ru', 'local')]),
    ('metformin-hydrochloride', 'Metformin hydrochloride', 'metformin', []),
    ('omeprazole', 'Omeprazole', None, [('Омепразол', 'ru', 'local')]),
    ('omeprazole-magnesium', 'Omeprazole magnesium', 'omeprazole', []),
    ('cetirizine', 'Cetirizine', None, [('Цетиризин', 'ru', 'local')]),
    ('cetirizine-dihydrochloride', 'Cetirizine dihydrochloride', 'cetirizine', []),
    ('loratadine', 'Loratadine', None, [('Лоратадин', 'ru', 'local')]),
    ('amlodipine', 'Amlodipine', None, [('Амлодипин', 'ru', 'local')]),
    ('amlodipine-besilate', 'Amlodipine besilate', 'amlodipine', [('Amlodipine besylate', 'en', 'synonym')]),
    ('amlodipine-maleate', 'Amlodipine maleate', 'amlodipine', []),
    ('valsartan', 'Valsartan', None, [('Валсартан', 'ru', 'local')]),
    ('colecalciferol', 'Colecalciferol', None, [('Cholecalciferol', 'en', 'synonym'), ('Vitamin D3', 'en', 'synonym'),
                                                ('Колекальциферол', 'ru', 'local')]),
    ('diclofenac', 'Diclofenac', None, [('Диклофенак', 'ru', 'local')]),
    ('diclofenac-sodium', 'Diclofenac sodium', 'diclofenac', []),
    ('diclofenac-potassium', 'Diclofenac potassium', 'diclofenac', []),
    ('metoprolol', 'Metoprolol', None, [('Метопролол', 'ru', 'local')]),
    ('metoprolol-tartrate', 'Metoprolol tartrate', 'metoprolol', []),
    ('metoprolol-succinate', 'Metoprolol succinate', 'metoprolol', []),
    ('salbutamol', 'Salbutamol', None, [('Albuterol', 'en', 'synonym'), ('Сальбутамол', 'ru', 'local')]),
    ('salbutamol-sulfate', 'Salbutamol sulfate', 'salbutamol', []),
    ('nifedipine', 'Nifedipine', None, [('Нифедипин', 'ru', 'local')]),
]

MANUFACTURERS = [('m1', 'Demo Labs (fictional)'), ('m2', 'Sample Pharma (fictional)'),
                 ('m3', 'Fictiva Pharmaceuticals (fictional)'), ('m4', 'Mockline Health (fictional)'),
                 ('m5', 'Testaro Generics (fictional)')]


def _l(ingredient, text, value, unit, den=None, den_unit=None, basis='as_listed'):
    return {'ingredient': ingredient, 'strength_text': text, 'numerator': {'value': value, 'unit': unit},
            'denominator': {'value': den or '1', 'unit': den_unit} if den_unit else None, 'basis': basis}


ORAL = ['oral']
# id, brand, form, routes, release, lines, manufacturer, registration, rx, (package text, qty, unit), extra
PRODUCTS = [
    # --- paracetamol: same characteristics, exact g/mg conversion, strength, form, route, country, unknown
    ('para-500-tab', 'Demora Paracetamol 500', 'tablet', ORAL, 'immediate', [_l('paracetamol', '500 mg', '500', 'mg')],
     'm1', 'TJ', 'otc', ('20 tablets', '20', 'tablet'), {'catalog_items': ['para-500-tab']}),
    ('para-500-tab-b', 'Fictiva Paracetamol 500', 'tablet', ORAL, 'immediate', [_l('paracetamol', '500 mg', '500', 'mg')],
     'm3', 'TJ', 'otc', ('10 tablets', '10', 'tablet'), {}),
    ('para-500-tab-c', 'Sampla Paracetamol 0.5 g', 'tablet', ORAL, 'immediate', [_l('paracetamol', '0.5 g', '0.5', 'g')],
     'm2', 'TJ', 'otc', ('30 tablets', '30', 'tablet'), {}),
    ('para-1000-tab', 'Demora Paracetamol 1000', 'tablet', ORAL, 'immediate', [_l('paracetamol', '1000 mg', '1000', 'mg')],
     'm1', 'TJ', 'otc', ('10 tablets', '10', 'tablet'), {}),
    ('para-500-eff', 'Fictiva Paracetamol 500 Effervescent', 'effervescent-tablet', ORAL, 'immediate',
     [_l('paracetamol', '500 mg', '500', 'mg')], 'm3', 'TJ', 'otc', ('16 tablets', '16', 'tablet'), {}),
    ('para-120-syr', 'Demora Paracetamol Syrup', 'syrup', ORAL, 'immediate',
     [_l('paracetamol', '120 mg/5 ml', '120', 'mg', '5', 'ml')], 'm1', 'TJ', 'otc', ('100 ml', '100', 'ml'),
     {'catalog_items': ['para-120-syr']}),
    ('para-24-syr', 'Sampla Paracetamol Syrup 24 mg/ml', 'syrup', ORAL, 'immediate',
     [_l('paracetamol', '24 mg/ml', '24', 'mg', '1', 'ml')], 'm2', 'TJ', 'otc', ('60 ml', '60', 'ml'), {}),
    ('para-250-supp', 'Mocklin Paracetamol 250 Suppositories', 'suppository', ['rectal'], 'immediate',
     [_l('paracetamol', '250 mg', '250', 'mg', '1', 'suppository')], 'm4', 'TJ', 'otc', ('10 suppositories', '10', 'suppository'), {}),
    ('para-10-inf', 'Testaro Paracetamol Infusion', 'injection-solution', ['intravenous'], 'immediate',
     [_l('paracetamol', '10 mg/ml', '10', 'mg', '1', 'ml')], 'm5', 'TJ', 'rx', ('100 ml vial', '1', 'vial'), {}),
    ('para-500-kz', 'Demora Paracetamol 500 (KZ)', 'tablet', ORAL, 'immediate', [_l('paracetamol', '500 mg', '500', 'mg')],
     'm1', 'KZ', 'otc', ('20 tablets', '20', 'tablet'), {}),
    ('para-500-unknown', 'Mocklin Paracetamol 500', 'tablet', ORAL, 'unknown', [_l('paracetamol', '500 mg', '500', 'mg')],
     'm4', 'TJ', 'unknown', ('20 tablets', '20', 'tablet'), {}),
    ('para-caff', 'Fictiva Paracetamol + Caffeine', 'tablet', ORAL, 'immediate',
     [_l('paracetamol', '500 mg', '500', 'mg'), _l('caffeine', '65 mg', '65', 'mg')], 'm3', 'TJ', 'otc',
     ('20 tablets', '20', 'tablet'), {}),
    ('para-500-withdrawn', 'Testaro Paracetamol 500', 'tablet', ORAL, 'immediate', [_l('paracetamol', '500 mg', '500', 'mg')],
     'm5', 'TJ', 'otc', ('20 tablets', '20', 'tablet'), {'status': 'withdrawn'}),
    # --- ibuprofen
    ('ibu-200-tab', 'Demora Ibuprofen 200', 'tablet', ORAL, 'immediate', [_l('ibuprofen', '200 mg', '200', 'mg')],
     'm1', 'TJ', 'otc', ('20 tablets', '20', 'tablet'), {'catalog_items': ['ibu-200-tab']}),
    ('ibu-400-tab', 'Demora Ibuprofen 400', 'tablet', ORAL, 'immediate', [_l('ibuprofen', '400 mg', '400', 'mg')],
     'm1', 'TJ', 'otc', ('20 tablets', '20', 'tablet'), {'catalog_items': ['ibu-400-tab']}),
    ('ibu-200-cap', 'Sampla Ibuprofen 200 Soft Capsules', 'capsule', ORAL, 'immediate',
     [_l('ibuprofen', '200 mg', '200', 'mg')], 'm2', 'TJ', 'otc', ('20 capsules', '20', 'capsule'),
     {'catalog_items': ['ibu-200-cap-b']}),
    ('ibu-200-fc', 'Fictiva Ibuprofen 200 Film-coated', 'film-coated-tablet', ORAL, 'immediate',
     [_l('ibuprofen', '200 mg', '200', 'mg')], 'm3', 'TJ', 'otc', ('24 tablets', '24', 'tablet'), {}),
    ('ibu-800-sr', 'Mocklin Ibuprofen 800 Retard', 'tablet', ORAL, 'extended', [_l('ibuprofen', '800 mg', '800', 'mg')],
     'm4', 'TJ', 'rx', ('30 tablets', '30', 'tablet'), {}),
    ('ibu-gel', 'Demora Ibuprofen Gel 5%', 'gel', ['cutaneous'], 'immediate', [_l('ibuprofen', '50 mg/g', '50', 'mg', '1', 'g')],
     'm1', 'TJ', 'otc', ('50 g tube', '50', 'g'), {}),
    ('ibu-susp', 'Sampla Ibuprofen Suspension', 'oral-suspension', ORAL, 'immediate',
     [_l('ibuprofen', '100 mg/5 ml', '100', 'mg', '5', 'ml')], 'm2', 'TJ', 'otc', ('100 ml', '100', 'ml'), {}),
    ('ibu-incomplete', 'Testaro Ibuprofen (incomplete record)', None, [], 'unknown', [_l('ibuprofen', '200 mg', '200', 'mg')],
     'm5', None, 'unknown', ('', None, ''), {}),
    # --- amoxicillin (salt expressed as moiety), combinations, duplicate line
    ('amox-500-cap', 'Demora Amoxicillin 500', 'capsule', ORAL, 'immediate',
     [_l('amoxicillin-trihydrate', '500 mg (as amoxicillin)', '500', 'mg', basis='as_moiety')], 'm1', 'TJ', 'rx',
     ('16 capsules', '16', 'capsule'), {'catalog_items': ['amox-500-cap']}),
    ('amox-500-cap-b', 'Fictiva Amoxicillin 500', 'capsule', ORAL, 'immediate',
     [_l('amoxicillin-trihydrate', '500 mg (as amoxicillin)', '500', 'mg', basis='as_moiety')], 'm3', 'TJ', 'rx',
     ('20 capsules', '20', 'capsule'), {}),
    ('amox-500-cap-c', 'Mocklin Amoxicillin 500', 'capsule', ORAL, 'immediate',
     [_l('amoxicillin-trihydrate', '500 mg', '500', 'mg', basis='unknown')], 'm4', 'TJ', 'rx',
     ('16 capsules', '16', 'capsule'), {}),
    ('amox-250-susp', 'Demora Amoxicillin 250 mg/5 ml', 'powder-oral-suspension', ORAL, 'immediate',
     [_l('amoxicillin-trihydrate', '250 mg/5 ml (as amoxicillin)', '250', 'mg', '5', 'ml', basis='as_moiety')],
     'm1', 'TJ', 'rx', ('100 ml after mixing', '100', 'ml'), {'catalog_items': ['amox-250-susp']}),
    ('amoxclav-875', 'Demora Amoxiclav 875/125', 'film-coated-tablet', ORAL, 'immediate',
     [_l('amoxicillin-trihydrate', '875 mg', '875', 'mg', basis='as_moiety'),
      _l('potassium-clavulanate', '125 mg', '125', 'mg', basis='as_moiety')], 'm1', 'TJ', 'rx',
     ('14 tablets', '14', 'tablet'), {}),
    ('amoxclav-875-b', 'Sampla Amoxiclav 875/125', 'film-coated-tablet', ORAL, 'immediate',
     [_l('potassium-clavulanate', '125 mg', '125', 'mg', basis='as_moiety'),
      _l('amoxicillin-trihydrate', '875 mg', '875', 'mg', basis='as_moiety')], 'm2', 'TJ', 'rx',
     ('14 tablets', '14', 'tablet'), {}),
    ('amoxclav-500', 'Fictiva Amoxiclav 500/125', 'film-coated-tablet', ORAL, 'immediate',
     [_l('amoxicillin-trihydrate', '500 mg', '500', 'mg', basis='as_moiety'),
      _l('potassium-clavulanate', '125 mg', '125', 'mg', basis='as_moiety')], 'm3', 'TJ', 'rx',
     ('20 tablets', '20', 'tablet'), {}),
    ('amoxclav-dup', 'Testaro Amoxiclav (record with a repeated line)', 'film-coated-tablet', ORAL, 'immediate',
     [_l('amoxicillin-trihydrate', '875 mg', '875', 'mg', basis='as_moiety'),
      _l('amoxicillin-trihydrate', '875 mg', '875', 'mg', basis='as_moiety'),
      _l('potassium-clavulanate', '125 mg', '125', 'mg', basis='as_moiety')], 'm5', 'TJ', 'rx',
     ('14 tablets', '14', 'tablet'), {}),
    # --- metformin: IR vs XR
    ('metf-850-tab', 'Demora Metformin 850', 'film-coated-tablet', ORAL, 'immediate',
     [_l('metformin-hydrochloride', '850 mg', '850', 'mg')], 'm1', 'TJ', 'rx', ('60 tablets', '60', 'tablet'),
     {'catalog_items': ['metf-850-tab']}),
    ('metf-850-tab-b', 'Fictiva Metformin 850', 'film-coated-tablet', ORAL, 'immediate',
     [_l('metformin-hydrochloride', '850 mg', '850', 'mg')], 'm3', 'TJ', 'rx', ('30 tablets', '30', 'tablet'), {}),
    ('metf-850-xr', 'Sampla Metformin 850 XR', 'film-coated-tablet', ORAL, 'extended',
     [_l('metformin-hydrochloride', '850 mg', '850', 'mg')], 'm2', 'TJ', 'rx', ('60 tablets', '60', 'tablet'), {}),
    ('metf-1000-xr', 'Demora Metformin 1000 XR', 'film-coated-tablet', ORAL, 'extended',
     [_l('metformin-hydrochloride', '1000 mg', '1000', 'mg')], 'm1', 'TJ', 'rx', ('30 tablets', '30', 'tablet'), {}),
    # --- omeprazole: salt and conflicting sources
    ('ome-20-cap', 'Demora Omeprazole 20', 'capsule', ORAL, 'delayed', [_l('omeprazole', '20 mg', '20', 'mg')],
     'm1', 'TJ', 'otc', ('28 capsules', '28', 'capsule'), {'catalog_items': ['ome-20-cap']}),
    ('ome-20-mag', 'Fictiva Omeprazole Magnesium 20', 'capsule', ORAL, 'delayed',
     [_l('omeprazole-magnesium', '20 mg (as omeprazole)', '20', 'mg', basis='as_moiety')], 'm3', 'TJ', 'otc',
     ('14 capsules', '14', 'capsule'), {}),
    ('ome-20-conflict', 'Mocklin Omeprazole 20', 'capsule', ORAL, 'delayed', [_l('omeprazole', '20 mg', '20', 'mg')],
     'm4', 'TJ', 'otc', ('28 capsules', '28', 'capsule'),
     {'evidence': [('release', 'gastro-resistant capsule'), ('release', 'immediate-release capsule')]}),
    # --- cetirizine, loratadine
    ('cet-10-tab', 'Demora Cetirizine 10', 'film-coated-tablet', ORAL, 'immediate',
     [_l('cetirizine-dihydrochloride', '10 mg', '10', 'mg')], 'm1', 'TJ', 'otc', ('10 tablets', '10', 'tablet'),
     {'catalog_items': ['cet-10-tab']}),
    ('cet-10-tab-b', 'Sampla Cetirizine 10', 'film-coated-tablet', ORAL, 'immediate',
     [_l('cetirizine-dihydrochloride', '10 mg', '10', 'mg')], 'm2', 'TJ', 'otc', ('20 tablets', '20', 'tablet'), {}),
    ('cet-drops', 'Demora Cetirizine Drops 10 mg/ml', 'oral-drops', ORAL, 'immediate',
     [_l('cetirizine-dihydrochloride', '10 mg/ml', '10', 'mg', '1', 'ml')], 'm1', 'TJ', 'otc', ('20 ml', '20', 'ml'), {}),
    ('lor-10-tab', 'Demora Loratadine 10', 'tablet', ORAL, 'immediate', [_l('loratadine', '10 mg', '10', 'mg')],
     'm1', 'TJ', 'otc', ('10 tablets', '10', 'tablet'), {'catalog_items': ['lor-10-tab']}),
    ('lor-syr', 'Fictiva Loratadine Syrup 1 mg/ml', 'syrup', ORAL, 'immediate',
     [_l('loratadine', '1 mg/ml', '1', 'mg', '1', 'ml')], 'm3', 'TJ', 'otc', ('100 ml', '100', 'ml'), {}),
    # --- amlodipine: two salts, a combination
    ('aml-5-tab', 'Demora Amlodipine 5', 'tablet', ORAL, 'immediate',
     [_l('amlodipine-besilate', '5 mg (as amlodipine)', '5', 'mg', basis='as_moiety')], 'm1', 'TJ', 'rx',
     ('30 tablets', '30', 'tablet'), {'catalog_items': ['aml-5-tab']}),
    ('aml-10-tab', 'Demora Amlodipine 10', 'tablet', ORAL, 'immediate',
     [_l('amlodipine-besilate', '10 mg (as amlodipine)', '10', 'mg', basis='as_moiety')], 'm1', 'TJ', 'rx',
     ('30 tablets', '30', 'tablet'), {'catalog_items': ['aml-10-tab']}),
    ('aml-5-tab-b', 'Fictiva Amlodipine 5', 'tablet', ORAL, 'immediate',
     [_l('amlodipine-besilate', '5 mg (as amlodipine)', '5', 'mg', basis='as_moiety')], 'm3', 'TJ', 'rx',
     ('28 tablets', '28', 'tablet'), {}),
    ('aml-5-maleate', 'Mocklin Amlodipine 5 (maleate)', 'tablet', ORAL, 'immediate',
     [_l('amlodipine-maleate', '5 mg (as amlodipine)', '5', 'mg', basis='as_moiety')], 'm4', 'TJ', 'rx',
     ('30 tablets', '30', 'tablet'), {}),
    ('aml-val', 'Demora Amlodipine + Valsartan 5/160', 'film-coated-tablet', ORAL, 'immediate',
     [_l('amlodipine-besilate', '5 mg', '5', 'mg', basis='as_moiety'), _l('valsartan', '160 mg', '160', 'mg')],
     'm1', 'TJ', 'rx', ('28 tablets', '28', 'tablet'), {}),
    # --- vitamin D: IU vs µg (never converted)
    ('vitd-1000-cap', 'Demora Vitamin D3 1000 IU', 'capsule', ORAL, 'immediate',
     [_l('colecalciferol', '1000 IU', '1000', 'IU')], 'm1', 'TJ', 'otc', ('60 capsules', '60', 'capsule'),
     {'catalog_items': ['vitd-1000-cap']}),
    ('vitd-25mcg-cap', 'Sampla Vitamin D3 25 µg', 'capsule', ORAL, 'immediate',
     [_l('colecalciferol', '25 µg', '25', 'µg')], 'm2', 'TJ', 'otc', ('60 capsules', '60', 'capsule'), {}),
    ('vitd-drops', 'Fictiva Vitamin D3 Drops 500 IU', 'oral-drops', ORAL, 'immediate',
     [_l('colecalciferol', '500 IU per drop', '500', 'IU', '1', 'drop')], 'm3', 'TJ', 'otc', ('10 ml', '10', 'ml'), {}),
    # --- diclofenac: salts, release, route
    ('diclo-50-gr', 'Demora Diclofenac Sodium 50', 'tablet', ORAL, 'delayed', [_l('diclofenac-sodium', '50 mg', '50', 'mg')],
     'm1', 'TJ', 'rx', ('20 tablets', '20', 'tablet'), {}),
    ('diclo-50-pot', 'Fictiva Diclofenac Potassium 50', 'tablet', ORAL, 'immediate',
     [_l('diclofenac-potassium', '50 mg', '50', 'mg')], 'm3', 'TJ', 'rx', ('20 tablets', '20', 'tablet'), {}),
    ('diclo-100-sr', 'Mocklin Diclofenac Sodium 100 Retard', 'tablet', ORAL, 'extended',
     [_l('diclofenac-sodium', '100 mg', '100', 'mg')], 'm4', 'TJ', 'rx', ('20 tablets', '20', 'tablet'), {}),
    ('diclo-gel', 'Sampla Diclofenac Gel 1%', 'gel', ['cutaneous'], 'immediate',
     [_l('diclofenac-sodium', '10 mg/g', '10', 'mg', '1', 'g')], 'm2', 'TJ', 'otc', ('50 g tube', '50', 'g'), {}),
    # --- metoprolol: salt + release
    ('meto-tart-50', 'Demora Metoprolol Tartrate 50', 'tablet', ORAL, 'immediate',
     [_l('metoprolol-tartrate', '50 mg', '50', 'mg')], 'm1', 'TJ', 'rx', ('30 tablets', '30', 'tablet'), {}),
    ('meto-succ-47', 'Fictiva Metoprolol Succinate 47.5 XR', 'tablet', ORAL, 'extended',
     [_l('metoprolol-succinate', '47.5 mg', '47.5', 'mg')], 'm3', 'TJ', 'rx', ('30 tablets', '30', 'tablet'), {}),
    # --- salbutamol: route
    ('salb-inh', 'Sampla Salbutamol Inhaler 100 µg', 'inhalation-powder', ['inhalation'], 'immediate',
     [_l('salbutamol-sulfate', '100 µg per dose (as salbutamol)', '100', 'µg', '1', 'dose', basis='as_moiety')],
     'm2', 'TJ', 'rx', ('200 doses', '200', 'dose'), {}),
    ('salb-tab', 'Mocklin Salbutamol 2', 'tablet', ORAL, 'immediate',
     [_l('salbutamol-sulfate', '2 mg (as salbutamol)', '2', 'mg', basis='as_moiety')], 'm4', 'TJ', 'rx',
     ('30 tablets', '30', 'tablet'), {}),
    # --- nifedipine: IR vs XR
    ('nif-10-cap', 'Demora Nifedipine 10', 'capsule', ORAL, 'immediate', [_l('nifedipine', '10 mg', '10', 'mg')],
     'm1', 'TJ', 'rx', ('30 capsules', '30', 'capsule'), {}),
    ('nif-30-xr', 'Fictiva Nifedipine 30 XL', 'tablet', ORAL, 'extended', [_l('nifedipine', '30 mg', '30', 'mg')],
     'm3', 'TJ', 'rx', ('28 tablets', '28', 'tablet'), {}),
    ('nif-10-inactive', 'Testaro Nifedipine 10', 'capsule', ORAL, 'immediate', [_l('nifedipine', '10 mg', '10', 'mg')],
     'm5', 'TJ', 'rx', ('30 capsules', '30', 'capsule'), {'status': 'inactive'}),
]


def payload():
    products = []
    for (ext, brand, form, routes, release, lines, man, reg, rx, (pack, qty, pack_unit), extra) in PRODUCTS:
        evidence = [{'attribute': attribute, 'value': value, 'status': ProductEvidence.Status.UNVERIFIED,
                     'retrieved_at': UPDATED} for attribute, value in extra.get('evidence', [])]
        products.append({
            'id': ext, 'brand_name': brand, 'updated_at': UPDATED, 'status': extra.get('status', 'active'),
            'dose_form': form, 'routes': routes, 'release': release, 'manufacturer': man,
            'marketing_holder': '', 'registration_country': reg,
            'registration_number': f'DEMO-{reg}-{ext}' if reg else '', 'prescription_status': rx,
            'package': {'text': pack, 'quantity': qty, 'unit': pack_unit}, 'ingredients': lines,
            'evidence': evidence, 'catalog_items': extra.get('catalog_items', []),
        })
    return {
        'snapshot': 'complete', 'catalog_source': 'demo',
        'ingredients': [{'id': i, 'name': n, 'moiety': m, 'updated_at': UPDATED,
                         'names': [{'name': s, 'language': lang, 'kind': kind} for s, lang, kind in names]}
                        for i, n, m, names in INGREDIENTS],
        'manufacturers': [{'id': i, 'name': n, 'country_text': 'Fictional'} for i, n in MANUFACTURERS],
        'products': products,
    }


def load(dry_run=False):
    from apps.pharmacies.models import DataSource
    return run_import(DataSource.objects.get(code='demo-medicines'), payload(), adapter='demo', dry_run=dry_run)
