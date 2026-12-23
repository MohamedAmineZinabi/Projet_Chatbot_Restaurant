"""Vocabulaire (français, anglais, arabe, darija) : reconnaître et afficher les mots du menu."""

import re
from difflib import SequenceMatcher
from typing import Literal

from security import fold

# "ary" est le code ISO de la darija marocaine.
Lang = Literal["fr", "en", "ar", "ary"]

# Autres façons d'écrire les valeurs du menu.
_SYNONYMS = {
    "Tacos": ["taco", "طاكوس", "تاكوس", "طاكو"],
    "Sandwich": ["sandwichs", "ساندويتش", "سندويتش", "ساندويش", "سندويش", "صندويش"],
    "petit": ["small", "ptit", "s", "صغير", "sghir", "sghira", "صغار", "sghar"],
    "moyen": ["medium", "m", "متوسط", "وسط", "moyenne", "متوسطين"],
    "grand": ["large", "big", "l", "كبير", "kbir", "kbira", "كبار", "kbar"],
    "poulet": ["chicken", "دجاج", "djaj", "djej", "dajaj"],
    "thon": ["tuna", "تونة", "طون", "تون", "ton"],
    "viande hachee": [
        "hachee", "hache", "beef", "boeuf", "minced", "ground", "kefta", "مفروم", "كفتة", "لحم",
    ],
    "tomate": ["tomato", "tomatoes", "طماطم", "مطيشة", "ماطيشة", "matisha", "maticha"],
    "oignon": ["onion", "بصل", "بصلة", "bsla", "lbsla"],
    "carotte": ["carrot", "جزر", "خيزو", "khizo", "khizzou"],
    "lettuce": ["laitue", "salade", "salad", "خس", "شلاضة", "chlada"],
    "mayonnaise": ["mayo", "مايونيز"],
    "ketchup": ["كاتشب", "كيتشب", "كتشب"],
    "algerienne": ["algerian", "جزائرية"],
    "biggy": ["بيغي", "بيجي", "بيكي"],
}  # fmt: skip

_ARABIC_LABELS = {
    "Tacos": "طاكوس", "Sandwich": "ساندويتش", "petit": "صغير", "moyen": "متوسط",
    "grand": "كبير", "poulet": "دجاج", "thon": "تونة", "viande hachee": "لحم مفروم",
    "tomate": "طماطم", "oignon": "بصل", "carotte": "جزر", "lettuce": "خس",
    "mayonnaise": "مايونيز", "ketchup": "كاتشب", "algerienne": "جزائرية", "biggy": "بيغي",
}  # fmt: skip
_LABELS: dict[Lang, dict[str, str]] = {
    "fr": {"viande hachee": "viande hachée", "lettuce": "laitue", "algerienne": "algérienne"},
    "en": {
        "petit": "small", "moyen": "medium", "grand": "large", "poulet": "chicken",
        "thon": "tuna", "viande hachee": "minced meat", "tomate": "tomato", "oignon": "onion",
        "carotte": "carrot", "algerienne": "algerian",
    },
    "ar": _ARABIC_LABELS,
    "ary": _ARABIC_LABELS
    | {"viande hachee": "كفتة", "tomate": "مطيشة", "oignon": "بصلة", "carotte": "خيزو"},
}  # fmt: skip


def _group(text: str) -> frozenset[str]:
    return frozenset(fold(w) for w in text.split())


_NUMBERS = {
    word: value
    for value, group in enumerate(
        (
            "un une one واحد واحدة وحدة wahed wahd",
            "deux two جوج زوج اثنان اثنين jouj joj",
            "trois three ثلاثة تلاتة ثلاث tlata",
            "quatre four أربعة ربعة أربع reb3a rb3a",
            "cinq five خمسة خمس khamsa",
            "six ستة ست setta",
            "sept seven سبعة سبع seb3a sb3a",
            "huit eight ثمانية تمنية ثماني tmnya tmenya",
            "neuf nine تسعة تسعود تسع tes3oud",
            "dix ten عشرة عشر 3achra",
        ),
        start=1,
    )
    for word in _group(group)
}

NOTHING = _group(
    "sans aucun aucune rien pas non ni nature no not none nothing without plain dont nope "
    "بدون بلا لا والو ماشي بغيتش bla walo walou"
)
# Mots sans effet sur le sens d'une réponse courte (« grand s'il vous plaît »).
FILLER = _group(
    "et and avec with la le les de du des the svp plait vous il please merci thanks je veux "
    "voudrais want would like taille size viande meat من فضلك عافاك شكرا مع بغيت الحجم 3afak bghit"
)
_UNGARNISHED = _group("nature plain")
PLAIN = _group("nature plain rien nothing والو walo walou")
EVERYTHING = _group("tout tous toute toutes complet all everything كل كلشي جميع kolchi")
# Verbes qui retirent un article entier : « sans » ou « بلا » ne suffisent pas.
REMOVE_ITEM = _group(
    "enleve enlever retire retirer supprime supprimer annule annuler remove delete drop cancel "
    "احذف حذف حيد شيل ازل 7ayed hayed hiyed"
)
REMOVAL = _group(
    "enleve enlever retire retirer supprime supprimer annule remove delete drop cancel sans "
    "seulement juste only just plutot instead replace change without "
    "احذف حذف حيد شيل ازل فقط غير بدل بلا بدون 7ayed hayed hiyed ghir bla"
)
FIELD_WORDS = {
    "legumes": _group(
        "legume legumes crudite crudites vegetable vegetables veggies خضار خضر خضروات خضرة khodra"
    ),
    "sauces": _group("sauce sauces صلصة صلصات صوص لاصوص"),
}
PROMO = _group(
    "promo promos promotion promotions remise remises reduction reductions rabais coupon coupons "
    "discount discounts تخفيض تخفيضات خصم خصومات برومو بروموسيون"
)
# Informations absentes du menu : le bot répond toujours qu'il ne les connaît pas.
NOT_IN_MENU = _group(
    "epice epicee epices piquant piquante spicy halal hallal vegan gluten calorie calories "
    "allergene allergenes allergen allergens horaire horaires livraison livrez delivery deliver "
    "حار حارة حلال سعرات غلوتين توصيل التوصيل 7arr"
)
PRICE = _group(
    "prix tarif tarifs combien coute coutent cher price prices cost costs much "
    "سعر سعره سعرها أسعار ثمن الثمن ثمنه بكم كم شحال بشحال chhal ch7al taman tamane"
)
_TABLE = _group("table طاولة طابلة طبلة tabla")
_NOT_CARROT = _group("carte cartes")

_ARABIC = re.compile(r"[\u0600-\u06ff]")
_ARABIC_PREFIX = re.compile(r"^(وال|بال|فال|لل|ال|و|ب|ل|ف)(?=\w{2})")


def has_arabic(text: str) -> bool:
    return bool(_ARABIC.search(text))


def tokenize(text: str) -> list[str]:
    words = re.findall(r"\w+", fold(text).replace("don't", "dont"))
    # Une lettre isolée n'est une taille que seule ou après « taille » : pas dans « l'oignon ».
    return [
        w
        for i, w in enumerate(words)
        if len(w) > 1 or w.isdigit() or len(words) == 1 or words[i - 1] in ("taille", "size")
    ]


def _forms(word: str) -> set[str]:
    """Le mot arabe avec et sans préfixe (« بالدجاج » contient « دجاج »)."""
    return {word, _ARABIC_PREFIX.sub("", word)} if has_arabic(word) else {word}


def contains_any(words: list[str], group: frozenset[str]) -> bool:
    return any(_forms(w) & group for w in words)


def mentions(words: list[str], value: str) -> bool:
    """La valeur du menu est-elle citée ? Tolère fautes de frappe, accords et traductions."""
    names = [fold(n) for n in _SYNONYMS.get(value, [])]
    if " " not in value:
        names.append(fold(value))
    forms = {f for w in words if w not in _NOT_CARROT for f in _forms(w)}
    return any(
        form == name
        or (min(len(form), len(name)) >= 4 and SequenceMatcher(None, form, name).ratio() >= 0.8)
        for form in forms
        for name in names
    )


def refuses(words: list[str], field: str) -> bool:
    """« sans sauce », « no vegetables », « nature » : refus explicite de toute une catégorie."""
    if field == "legumes" and contains_any(words, _UNGARNISHED):
        return True
    return any(
        contains_any([word], FIELD_WORDS[field]) and contains_any(words[max(0, i - 2) : i], NOTHING)
        for i, word in enumerate(words)
    )


def _number(word: str) -> int | None:
    if word.isdecimal():
        return int(word)
    return next((_NUMBERS[f] for f in _forms(word) if f in _NUMBERS), None)


def is_number(word: str) -> bool:
    return _number(word) is not None


def is_table_word(word: str) -> bool:
    return contains_any([word], _TABLE)


def split_numbers(words: list[str]) -> tuple[int | None, list[int]]:
    """(numéro suivant le mot « table », autres nombres du message)."""
    numbers = [n for w in words if (n := _number(w)) is not None]
    position = next((i for i, w in enumerate(words) if _forms(w) & _TABLE), None)
    if position is None:
        return None, numbers
    after = words[position + 1 :][:4]
    table = next((n for w in after if (n := _number(w)) is not None), None)
    if table is not None:
        numbers.remove(table)
    return table, numbers


def label(value: str, lang: Lang) -> str:
    return _LABELS[lang].get(value, value)


_DARIJA = _group(
    "بغيت بغينا شحال ديال ديالي واش كاين كاينة عافاك واخا جوج حيد زيد زيدي شنو شنوا اش عندكم هاد "
    "هادو هاداك دابا بزاف والو ماكاينش مابغيتش كنأكد نأكد طابلة مطيشة خيزو عطيني "
    "bghit bghina chhal ch7al dyal dyali wach wash kayn kayna 3afak afak wakha jouj 7ayed hayed "
    "zid zidni chno chnou achno hadchi daba bzaf walo walou makaynch mabghitch n2akked 3tini "
    "labas slm matisha maticha bsla lbsla khizo khizzou djaj djej sghir sghira kbir kbira bla"
)
_STANDARD_ARABIC = _group(
    "كم سعر سعره سعرها أريد اريد نريد هل ماذا ما هي أضف اضف لدي لديكم أيضا بدون ليس الذي يمكنني"
)
_SHORT: dict[Lang, frozenset[str]] = {
    "en": _group("yes no none hello hi thanks confirm small large medium chicken tuna please"),
    "fr": _group("oui non aucun aucune bonjour salut merci confirme valide petit grand moyen"),
}

# Mots propres à une seule des deux langues : plus fiables que l'avis du LLM.
_COMMON: dict[Lang, frozenset[str]] = {
    "en": _group(
        "the and you your all are is my what how much many with without this that those it to of "
        "make for have has does do give want would like can could please also add remove change "
        "which one two three four five some any no none not yes hello thanks "
        "small medium chicken tuna beef tomato tomatoes onion onions carrot carrots sandwiches"
    ),
    "fr": _group(
        "le la les un une des et ou vous votre vos je tu tes mes mon ma ce cette avec sans pour "
        "est sont du de au aux moi combien quel quelle quels quelles veux voudrais ajoute enleve "
        "deux trois quatre cinq aucun aucune oui non pas bonjour merci "
        "petit petite moyen moyenne grand grande poulet thon viande tomate oignon carotte"
    ),
}


def detect_language(message: str, words: list[str], proposed: str, current: Lang) -> Lang:
    """Langue de la réponse. Un message neutre (« ok », « 5 », « tacos ») garde la langue."""
    if contains_any(words, _DARIJA):
        return "ary"
    letters = [w for w in words if not w.isdecimal()]
    if has_arabic(message):
        if contains_any(words, _STANDARD_ARABIC):
            return "ar"
        # « دجاج » s'écrit pareil en arabe et en darija.
        stays = current == "ary" and len(letters) <= 2
        return "ary" if stays or proposed == "ary" else "ar"
    for lang, markers in _SHORT.items():
        if len(letters) <= 2 and markers & set(letters):
            return lang
    english, french = (sum(w in _COMMON[lang] for w in letters) for lang in ("en", "fr"))
    if english != french:
        return "en" if english > french else "fr"
    if len(letters) >= 2:
        if proposed == "ar":
            return "ary"  # de l'arabe écrit en lettres latines
        for lang in _LABELS:
            if proposed == lang:
                return lang
    return current
