"""Mémoire de la commande et réponses du chatbot, sans LLM.

Le LLM propose une analyse du message (`Extraction`). Ce module n'accepte que les valeurs qui
figurent au menu ET que le client a réellement citées, calcule les prix à partir du menu et
compose toutes les réponses.
"""

import re
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from replies import CURRENCY, TEXTS
from security import fold
from vocabulary import (
    EVERYTHING,
    FIELD_WORDS,
    FILLER,
    NOT_IN_MENU,
    NOTHING,
    PLAIN,
    PRICE,
    PROMO,
    REMOVAL,
    REMOVE_ITEM,
    Lang,
    contains_any,
    detect_language,
    is_number,
    is_table_word,
    label,
    mentions,
    refuses,
    split_numbers,
    tokenize,
)

Dish = dict[str, Any]
Menu = list[Dish]
Search = Callable[[str], Menu]

MAX_QUANTITY = 20
MAX_ITEMS = 10

# Champ de la commande -> clé des options dans le menu.
OPTION_KEYS = {
    "viande": "types_viande",
    "taille": "taille",
    "legumes": "legumes_possibles",
    "sauces": "sauces_possibles",
}


class Focus(BaseModel):
    """Dernier article évoqué : donne un sens à « j'en veux deux »."""

    model_config = ConfigDict(extra="forbid")

    plat: str | None = None
    viande: str | None = None
    taille: str | None = None


class Item(BaseModel):
    """Article de la commande. None = pas encore demandé ; [] = le client n'en veut pas."""

    model_config = ConfigDict(extra="forbid")

    plat: str | None = None
    viande: str | None = None
    taille: str | None = None
    legumes: list[str] | None = None
    sauces: list[str] | None = None
    quantite: int = 1


class State(BaseModel):
    lang: Lang = "fr"
    items: list[Item] = []
    table: int | None = None
    focus: Focus = Focus()
    allergies: list[str] = []


class Extraction(BaseModel):
    """Réponse structurée du LLM."""

    model_config = ConfigDict(extra="forbid")

    language: Literal["fr", "en", "ar", "ary", "other"]
    intent: Literal["order", "question", "recap", "cancel", "greeting", "other"]
    topic: Literal["none", "menu", "price", "composition", "contains", "promo", "other_info"]
    search_query: str
    about: Focus
    items: list[Item] | None
    table: int | None
    unavailable: list[str]
    allergies: list[str]


def _options(menu: Menu, key: str) -> list[str]:
    return list(dict.fromkeys(option for dish in menu for option in dish[key]))


def _names(menu: Menu) -> list[str]:
    return [dish["nom"] for dish in menu]


def _all_values(menu: Menu) -> list[str]:
    return _names(menu) + [v for key in OPTION_KEYS.values() for v in _options(menu, key)]


def _tables(menu: Menu) -> list[int]:
    return sorted({t for dish in menu for t in dish["tables_disponibles"]})


def _dish(name: str | None, menu: Menu) -> Dish | None:
    return next((d for d in menu if d["nom"] == name), None)


def extraction_schema(menu: Menu) -> dict[str, Any]:
    """Schéma JSON strict : le LLM ne peut pas produire une valeur de commande hors menu."""

    def obj(properties: dict[str, Any]) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        }

    def one_of(values: list[str]) -> dict[str, Any]:
        return {"type": ["string", "null"], "enum": [*values, None]}

    def many_of(values: list[str]) -> dict[str, Any]:
        return {"type": ["array", "null"], "items": {"type": "string", "enum": values}}

    strings = {"type": "array", "items": {"type": "string"}}
    focus = {
        "plat": one_of(_names(menu)),
        "viande": one_of(_options(menu, "types_viande")),
        "taille": one_of(_options(menu, "taille")),
    }
    item = focus | {
        "legumes": many_of(_options(menu, "legumes_possibles")),
        "sauces": many_of(_options(menu, "sauces_possibles")),
        "quantite": {"type": "integer"},
    }
    fields = Extraction.model_json_schema()["properties"]
    return obj(
        {
            "language": {"type": "string", "enum": fields["language"]["enum"]},
            "intent": {"type": "string", "enum": fields["intent"]["enum"]},
            "topic": {"type": "string", "enum": fields["topic"]["enum"]},
            "search_query": {"type": "string"},
            "about": obj(focus),
            "items": {"type": ["array", "null"], "items": obj(item)},
            "table": {"type": ["integer", "null"]},
            "unavailable": strings,
            "allergies": strings,
        }
    )


# --- Progression de la commande ------------------------------------------------------------------

_ITEM_FIELDS = ("plat", "viande", "taille", "legumes", "sauces")


def _missing(state: State) -> tuple[int, str] | None:
    """(indice de l'article, champ manquant), ou None si la commande est complète."""
    if not state.items:
        return 0, "plat"
    for i, item in enumerate(state.items):
        for field in _ITEM_FIELDS:
            if getattr(item, field) is None:
                return i, field
    return (0, "table") if state.table is None else None


def is_complete(state: State) -> bool:
    return _missing(state) is None


# --- Mise à jour de la commande ------------------------------------------------------------------


class _Updater:
    """Applique une extraction à la commande en vérifiant chaque valeur dans le message."""

    def __init__(self, state: State, message: str, words: list[str], menu: Menu) -> None:
        self.state = state
        self.words = words
        self.menu = menu
        self.text = TEXTS[state.lang]
        self.notes: list[str] = []
        self.names_a_dish = any(mentions(words, n) for n in _names(menu))
        self.table_number, self.numbers = split_numbers(words)
        self.removal = contains_any(words, REMOVAL)
        missing = _missing(state)
        self.pending = missing[1] if missing else None
        # « 4 » en réponse à « Quelle table ? » n'est pas une quantité.
        if self.pending == "table" and self.table_number is None and not self.names_a_dish:
            if len(self.numbers) == 1:
                self.table_number, self.numbers = self.numbers[0], []

    def _one(self, field: str, old: str | None, new: str | None) -> str | None:
        if new is None or new == old:
            return old
        if mentions(self.words, new):
            return new
        # Référence implicite : « j'en veux deux » reprend l'article évoqué juste avant.
        if not self.names_a_dish and new == getattr(self.state.focus, field):
            return new
        return old

    def _many(self, field: str, old: list[str] | None, new: list[str] | None) -> list[str] | None:
        words = self.words
        allowed = _options(self.menu, OPTION_KEYS[field])
        cited = [o for o in allowed if mentions(words, o)]
        nothing = contains_any(words, NOTHING)
        if new is None:
            return old
        if not new:
            targeted = contains_any(words, FIELD_WORDS[field]) or contains_any(words, PLAIN)
            others = any(contains_any(words, g) for f, g in FIELD_WORDS.items() if f != field)
            answering = self.pending == field and not others
            all_removed = bool(old) and set(old or []) <= set(cited)
            refused = nothing or self.removal
            return [] if refused and (targeted or all_removed or answering) else old
        everything = contains_any(words, EVERYTHING)
        previous = old or []
        kept = [o for o in allowed if o in new and (o in previous or everything or o in cited)]
        if not (nothing or self.removal):
            # Un légume déjà choisi ne disparaît pas sans que le client le demande.
            kept = [o for o in allowed if o in kept or o in previous]
        return kept or old

    def _quantity(self, old: int, new: int) -> int:
        if new == old or new not in self.numbers:
            return old
        if not 1 <= new <= MAX_QUANTITY:
            self.notes.append(self.text["bad_quantity"].format(max=MAX_QUANTITY))
            return old
        return new

    def _merge(self, old: Item, new: Item) -> Item:
        item = Item(
            plat=self._one("plat", old.plat, new.plat),
            viande=self._one("viande", old.viande, new.viande),
            taille=self._one("taille", old.taille, new.taille),
            legumes=self._many("legumes", old.legumes, new.legumes),
            sauces=self._many("sauces", old.sauces, new.sauces),
            quantite=self._quantity(old.quantite, new.quantite),
        )
        dish = _dish(item.plat, self.menu)
        if dish is None:
            return item
        # Les options dépendent du plat : pas de thon dans un tacos, par exemple.
        for field, key in OPTION_KEYS.items():
            value = getattr(item, field)
            values = value if isinstance(value, list) else [value] if value else []
            refused = [v for v in values if v not in dish[key]]
            if refused:
                self._note_item("not_with", refused, dish)
                kept = [v for v in values if v in dish[key]]
                setattr(item, field, (kept or None) if isinstance(value, list) else None)
        return item

    def _note_item(self, key: str, values: list[str], dish: Dish) -> None:
        lang = self.state.lang
        self.notes.append(
            self.text[key].format(item=_join(values, lang), plat=label(dish["nom"], lang))
        )

    def _asked_to_remove(self, item: Item, others_kept: bool) -> bool:
        """Un oubli du LLM ne doit jamais vider la commande."""
        if not contains_any(self.words, REMOVE_ITEM):
            return False
        if self.names_a_dish:
            return bool(item.plat) and mentions(self.words, item.plat or "")
        # « retire le deuxième » : aucun plat ni ingrédient cité, le LLM désigne l'article.
        return others_kept and not any(mentions(self.words, v) for v in _all_values(self.menu))

    def _complete_refusals(self, proposed: list[Item]) -> list[Item]:
        """Rattrape un refus évident (« sans sauce ») que le LLM n'aurait pas relevé."""
        for field in FIELD_WORDS:
            options = _options(self.menu, OPTION_KEYS[field])
            if not refuses(self.words, field) or any(mentions(self.words, o) for o in options):
                continue
            unknown = [i for i, item in enumerate(proposed) if getattr(item, field) is None]
            attributed = any(getattr(item, field) == [] for item in proposed)
            # Avec plusieurs articles possibles, mieux vaut poser la question.
            if len(unknown) == 1 and not attributed:
                index = unknown[0]
                changed = proposed[index].model_copy(update={field: []})
                proposed = [*proposed[:index], changed, *proposed[index + 1 :]]
        return proposed

    def update_items(self, proposed: list[Item]) -> None:
        if not proposed and not contains_any(self.words, REMOVE_ITEM):
            proposed = self.state.items
        proposed = self._complete_refusals(proposed)
        old_items = self.state.items
        matched: dict[int, Item] = {}
        added: list[Item] = []
        for position, new in enumerate(proposed[:MAX_ITEMS]):
            free = [i for i in range(len(old_items)) if i not in matched]
            same_dish = [i for i in free if old_items[i].plat == new.plat]
            if same_dish:
                index = max(same_dish, key=lambda i: _similarity(old_items[i], new))
            elif len(proposed) == len(old_items) and position in free:
                index = position  # le client change de plat
            else:
                item = self._merge(Item(), new)
                if item.plat:
                    added.append(item)
                continue
            matched[index] = self._merge(old_items[index], new)
        # Un article ne disparaît que si le client l'a demandé.
        kept = [
            matched.get(i, item)
            for i, item in enumerate(old_items)
            if i in matched or not self._asked_to_remove(item, bool(proposed))
        ]
        items = [*kept, *added][:MAX_ITEMS]
        changed = [i for i in items if i not in old_items]
        if changed:
            last = changed[-1]
            self.state.focus = Focus(plat=last.plat, viande=last.viande, taille=last.taille)
        self.state.items = items

    def update_table(self) -> None:
        if self.table_number is None:
            return
        if self.table_number in _tables(self.menu):
            self.state.table = self.table_number
        else:
            self.notes.append(self.text["bad_table"].format(table=self.table_number))

    def add_allergies(self, proposed: list[str]) -> None:
        new = [a for a in self._quoted(proposed) if a not in self.state.allergies]
        if new:
            self.state.allergies = [*self.state.allergies, *new][:10]
            self.notes.append(self.text["allergy_noted"].format(values=", ".join(new)))

    def enforce_allergies(self) -> None:
        words = [w for a in self.state.allergies for w in tokenize(a)]
        if not words:
            return
        removed: list[str] = []
        for item in self.state.items:
            for field in ("legumes", "sauces"):
                values = getattr(item, field) or []
                bad = [v for v in values if mentions(words, v)]
                if bad:
                    removed += bad
                    setattr(item, field, [v for v in values if v not in bad])
            if item.viande and mentions(words, item.viande):
                removed.append(item.viande)
                item.viande = None
        if removed:
            names = _join(list(dict.fromkeys(removed)), self.state.lang)
            self.notes.append(self.text["allergy_removed"].format(item=names))

    def update_focus(self, about: Focus) -> None:
        old = self.state.focus
        named = [n for n in _names(self.menu) if mentions(self.words, n)]
        # Le plat écrit par le client l'emporte sur l'avis du LLM.
        plat = about.plat if about.plat in named else named[0] if named else None
        base = Focus() if plat and plat != old.plat else old
        values = {
            field: value
            for field in ("viande", "taille")
            if (value := getattr(about, field)) and mentions(self.words, value)
        }
        self.state.focus = base.model_copy(update=values | ({"plat": plat} if plat else {}))

    def _quoted(self, proposed: list[str]) -> list[str]:
        """Ne garde que les expressions réellement écrites par le client."""
        return [
            p.strip()
            for p in proposed[:5]
            if len(p) <= 40 and (w := tokenize(p)) and all(x in self.words for x in w)
        ]

    def off_menu(self, proposed: list[str]) -> list[str]:
        known = _all_values(self.menu)
        # « bla » (sans) ou « sauce » ne sont pas des produits.
        common = NOTHING | REMOVAL | FIELD_WORDS["legumes"] | FIELD_WORDS["sauces"]
        proposed = [p for p in proposed if not set(tokenize(p)) <= common]
        return [
            p for p in self._quoted(proposed) if not any(mentions(tokenize(p), k) for k in known)
        ]


def _similarity(a: Item, b: Item) -> int:
    return sum(getattr(a, f) == getattr(b, f) for f in Item.model_fields)


# --- Rédaction -----------------------------------------------------------------------------------


def _join(values: list[str], lang: Lang, last: str = ", ") -> str:
    names = [label(v, lang) for v in values]
    return last.join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else names[0]


def _money(amount: int, lang: Lang) -> str:
    return f"{amount} {CURRENCY[lang]}"


def unit_price(dish: Dish, taille: str) -> int:
    prices = dish["prix_MAD"]
    return prices[taille] if taille in prices else prices["normal"]


def item_total(item: Item, menu: Menu) -> int | None:
    dish = _dish(item.plat, menu)
    if dish is None or item.taille is None:
        return None
    return unit_price(dish, item.taille) * item.quantite


def _item_line(item: Item, menu: Menu, lang: Lang) -> str:
    text = TEXTS[lang]
    parts = [f"{item.quantite} × {label(item.plat or '', lang)}"]
    if item.viande:
        parts[0] += f" ({label(item.viande, lang)})"
    if item.taille:
        parts.append(text["taille"].format(values=label(item.taille, lang)))
    for field in ("legumes", "sauces"):
        values = getattr(item, field)
        if values is not None:
            names = _join(values, lang) if values else text["none"]
            parts.append(text[field].format(values=names))
    line = "- " + (" ; " if lang == "fr" else "; " if lang == "en" else "، ").join(parts)
    total = item_total(item, menu)
    return f"{line} = {_money(total, lang)}" if total is not None else line


def _cart(state: State, menu: Menu, title: str) -> str:
    text = TEXTS[state.lang]
    lines = [text[title], *(_item_line(i, menu, state.lang) for i in state.items)]
    if state.table is not None:
        lines.append(text["table"].format(table=state.table))
    if state.allergies:
        lines.append(text["allergies"].format(values=", ".join(state.allergies)))
    if is_complete(state):
        total = sum(item_total(i, menu) or 0 for i in state.items)
        lines.append(text["total"].format(total=_money(total, state.lang)))
    return "\n".join(lines)


def next_step(state: State, menu: Menu) -> str:
    """La question suivante, ou le récapitulatif à confirmer si tout est connu."""
    text = TEXTS[state.lang]
    missing = _missing(state)
    if missing is None:
        return f"{_cart(state, menu, 'summary')}\n\n{text['confirm']}"
    index, field = missing
    if field == "table":
        tables = _tables(menu)
        return text["ask_table"].format(first=tables[0], last=tables[-1])
    if field == "plat":
        return text["ask_plat"].format(options=_join(_names(menu), state.lang, text["or"]))
    item = state.items[index]
    dish = _dish(item.plat, menu)
    options = dish[OPTION_KEYS[field]] if dish else _options(menu, OPTION_KEYS[field])
    prefix = ""
    if len(state.items) > 1:
        prefix = text["for_item"].format(n=index + 1, plat=label(item.plat or "", state.lang))
    question = text[f"ask_{field}"].format(options=_join(options, state.lang, text["or"]))
    return prefix + question


def saved_message(state: State, menu: Menu) -> str:
    return f"{TEXTS[state.lang]['saved']}\n\n{_cart(state, menu, 'summary')}"


def _price_line(dish: Dish, lang: Lang, taille: str | None = None) -> str:
    prices = dish["prix_MAD"]
    name = label(dish["nom"], lang)
    if taille and taille in dish["taille"]:
        return f"- {name} ({label(taille, lang)}) : {_money(unit_price(dish, taille), lang)}"
    if set(prices) == {"normal"}:
        price = TEXTS[lang]["one_price"].format(prix=_money(prices["normal"], lang))
    else:
        price = ", ".join(f"{label(size, lang)} {_money(p, lang)}" for size, p in prices.items())
    return f"- {name} : {price}"


def _composition(dish: Dish, lang: Lang) -> str:
    text = TEXTS[lang]
    keys = ("types_viande", "legumes_possibles", "sauces_possibles")
    return "\n".join(
        [
            _price_line(dish, lang),
            *(f"  {text[k].format(values=_join(dish[k], lang))}" for k in keys),
        ]
    )


def _alternatives(menu: Menu, lang: Lang) -> str:
    return "\n".join([TEXTS[lang]["we_have"], *(_price_line(d, lang) for d in menu)])


def _unavailable(names: list[str], lang: Lang) -> str:
    return "\n".join(TEXTS[lang]["unavailable"].format(item=n) for n in names)


def menu_message(menu: Menu, lang: Lang) -> str:
    return "\n".join([TEXTS[lang]["menu"], *(_composition(d, lang) for d in menu)])


def _answer(
    extraction: Extraction, state: State, updater: _Updater, menu: Menu, search: Search
) -> list[str]:
    """Répond à une question uniquement avec les données du menu retrouvées."""
    lang, text, words = state.lang, TEXTS[state.lang], updater.words
    off_menu = updater.off_menu(extraction.unavailable)
    if off_menu and not updater.names_a_dish and extraction.topic != "contains":
        # « Combien coûte la pizza ? » : ne pas répondre avec le prix du dernier plat évoqué.
        return [_unavailable(off_menu, lang), _alternatives(menu, lang)]
    not_in_menu = extraction.topic == "other_info" or contains_any(words, NOT_IN_MENU)
    if not_in_menu and not extraction.about.plat:
        return [text["no_info"]]
    if extraction.topic in ("menu", "none") and not not_in_menu:
        return [menu_message(menu, lang)]
    if extraction.topic == "promo":
        return [_alternatives(menu, lang)]

    focused = _dish(state.focus.plat, menu)
    named = [d for d in menu if mentions(words, d["nom"])]
    dishes = named or ([focused] if focused else search(extraction.search_query))
    if not dishes:
        return [text["no_match"], _alternatives(menu, lang)]

    if not_in_menu:
        return [text["no_info"], *(_composition(d, lang) for d in dishes)]
    # Sans mot de prix (« quelles viandes ? »), la fiche complète répond dans tous les cas.
    if extraction.topic == "price" and contains_any(words, PRICE):
        size = next((t for t in _options(menu, "taille") if mentions(words, t)), None)
        return ["\n".join(_price_line(d, lang, size or state.focus.taille) for d in dishes)]

    # composition (« qu'y a-t-il dedans ? ») ou contains (« y a-t-il du fromage ? »)
    replies = []
    keys = ("types_viande", "legumes_possibles", "sauces_possibles")
    asked: list[str] = []
    if extraction.topic == "contains":
        asked = [v for k in keys for v in _options(menu, k) if mentions(words, v)]
    for dish in dishes:
        offered = [v for k in keys for v in dish[k]]
        plat = label(dish["nom"], lang)
        replies += [
            text["has" if v in offered else "not_with"].format(item=label(v, lang), plat=plat)
            for v in asked
        ]
        replies += [text["not_listed"].format(item=i, plat=plat) for i in off_menu]
        replies.append(_composition(dish, lang))
    return replies


# --- Tour de conversation ------------------------------------------------------------------------


def simple_answer(state: State, message: str, menu: Menu) -> Extraction | None:
    """Comprend sans LLM une réponse courte à la question posée : « grand », « aucune », « 5 ».

    Au moindre mot inconnu, renvoie None et laisse le LLM analyser le message.
    """
    missing = _missing(state)
    if missing is None or not state.items:
        return None
    index, field = missing
    words = [w for w in tokenize(message) if not contains_any([w], FILLER)]
    if not words:
        return None

    items = [item.model_copy() for item in state.items]
    table = None
    if field == "table":
        numbers = [w for w in words if is_number(w)]
        if len(numbers) != 1 or not all(is_number(w) or is_table_word(w) for w in words):
            return None
        after, others = split_numbers(words)
        table = after if after is not None else others[0]
    elif field == "plat":
        return None
    else:
        options = _options(menu, OPTION_KEYS[field])
        cited = [o for o in options if mentions(words, o)]
        value: Any
        if cited and all(any(mentions([w], o) for o in cited) for w in words):
            value = cited
        elif field not in FIELD_WORDS:
            return None
        elif all(contains_any([w], NOTHING | FIELD_WORDS[field]) for w in words) and contains_any(
            words, NOTHING
        ):
            value = []
        else:
            return None
        if field not in FIELD_WORDS:
            if len(cited) != 1:
                return None
            value = cited[0]
        setattr(items[index], field, value)
    return Extraction(
        language="other",
        intent="order",
        topic="none",
        search_query="",
        about=Focus(),
        items=items,
        table=table,
        unavailable=[],
        allergies=[],
    )


def respond(
    state: State, extraction: Extraction, message: str, menu: Menu, search: Search
) -> tuple[State, str]:
    """Nouvel état et réponse. Une commande complète est toujours suivie de son récapitulatif."""
    words = tokenize(message)
    lang = detect_language(message, words, extraction.language, state.lang)
    text = TEXTS[lang]
    if extraction.intent == "cancel":
        new = State(lang=lang, allergies=state.allergies)
        return new, f"{text['cancelled']}\n\n{next_step(new, menu)}"

    if extraction.intent == "other" and any(mentions(words, n) for n in _names(menu)):
        # Un message qui cite un plat du menu n'est jamais hors sujet.
        extraction = extraction.model_copy(update={"intent": "question", "topic": "composition"})

    before = state.model_copy(update={"lang": lang}, deep=True)
    new = before.model_copy(deep=True)
    updater = _Updater(new, message, words, menu)
    if extraction.intent != "question":
        updater.update_items(extraction.items or [])
        updater.update_table()
    updater.update_focus(extraction.about)
    updater.add_allergies(extraction.allergies)
    updater.enforce_allergies()

    parts = updater.notes
    if extraction.topic == "promo" or contains_any(words, PROMO):
        parts.append(text["no_promo"])
    if extraction.intent == "question":
        parts += _answer(extraction, new, updater, menu, search)
    elif off_menu := updater.off_menu(extraction.unavailable):
        parts += [_unavailable(off_menu, lang), _alternatives(menu, lang)]
    if extraction.intent == "greeting":
        parts.insert(0, text["greeting"])
    elif extraction.intent == "recap" and new.items and not is_complete(new):
        parts.append(_cart(new, menu, "cart"))
    elif not parts and extraction.intent != "recap" and new == before:
        parts.append(text["off_topic" if extraction.intent == "other" else "not_understood"])
    return new, "\n\n".join([*parts, next_step(new, menu)])


_CONFIRMATIONS = re.compile(
    r"(oui|yes|ok|okay|d'accord|نعم|واخا|ايه|اه)?[\s,.!،]*"
    r"(je (le |la )?(confirme|valide)( (la|ma) commande)?|confirme|confirmer|valider"
    r"|i confirm( (the|my|this) order| it)?|confirm( (the|my) order)?|that's (right|correct)"
    r"|oui|yes|ok|okay|c'est bon|d'accord"
    r"|(انا )?(اوكد|اءكد|كناكد|كنءكد|ناكد|تاكيد|موافق)( (ال)?طلب[يه]?)?"
    r"|نعم|واخا|ايه|اه|صحيح"
    r"|wakha|kan2akked|kanakked|n2akked)"
    r"[\s,.!،]*((merci|thanks|thank you|please|شكرا|عافاك|3afak)[\s.!]*)?"
)


def is_confirmation(message: str) -> bool:
    """Le message entier doit être une confirmation : « oui mais sans oignon » n'en est pas une."""
    return bool(_CONFIRMATIONS.fullmatch(fold(message).strip()))


def reply_language(state: State, message: str) -> State:
    """Langue des réponses faites sans LLM (confirmation, message bloqué)."""
    lang = detect_language(message, tokenize(message), "other", state.lang)
    return state.model_copy(update={"lang": lang})
