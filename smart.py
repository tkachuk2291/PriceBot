import json
import os
import re
import threading
from collections import Counter
from pathlib import Path

VOCAB_FILE = Path(os.getenv("VOCAB_FILE", "/app/data/vocab.json"))
WORD_RE = re.compile(r"[a-zа-яіїєґ']+|\d+(?:[.,]\d+)?%?")

SLANG = {
    "семки": "насіння", "семечки": "насіння", "сємки": "насіння", "семачки": "насіння", "насиння": "насіння",
    "сыр": "сир", "сырок": "сирок", "творог": "сир", "творожок": "сирок", "яйца": "яйця", "яйцо": "яйця",
    "хлеб": "хліб", "батон": "батон", "булка": "булка", "курица": "курка", "куриное": "куряче", "курячье": "куряче",
    "филе": "філе", "фарш": "фарш", "свинина": "свинина", "говядина": "яловичина", "колбаса": "ковбаса",
    "колбаска": "ковбаски", "сосиски": "сосиски", "сардельки": "сардельки", "сало": "сало", "рыба": "риба",
    "селедка": "оселедець", "сельдь": "оселедець", "креветки": "креветки", "сахар": "цукор", "соль": "сіль",
    "мука": "борошно", "крупа": "крупа", "гречка": "гречана", "рис": "рис", "макароны": "макарони",
    "спагетти": "спагеті", "масло": "масло", "подсолнечное": "соняшникова", "растительное": "олія", "олия": "олія",
    "майонез": "майонез", "кетчуп": "кетчуп", "горчица": "гірчиця", "уксус": "оцет", "чай": "чай", "кофе": "кава",
    "кофи": "кава", "кафе": "кава", "кофеек": "кава", "кофеёк": "кава", "кофейок": "кава", "кофейку": "кава", "какао": "какао", "сок": "сік", "соки": "сік", "вода": "вода", "минералка": "мінеральна",
    "газировка": "газований", "пиво": "пиво", "пивко": "пиво", "водка": "горілка", "водяра": "горілка",
    "вино": "вино", "коньяк": "коньяк", "ром": "ром", "виски": "віскі", "вискарь": "віскі", "шампанское": "ігристе",
    "шоколад": "шоколад", "шоколадка": "шоколад", "конфеты": "цукерки", "конфета": "цукерки", "печенье": "печиво",
    "печенька": "печиво", "вафли": "вафлі", "пряники": "пряники", "мороженое": "морозиво", "мороженко": "морозиво",
    "чипсы": "чипси", "сухарики": "сухарики", "орехи": "горіхи", "орешки": "горіхи", "арахис": "арахіс",
    "картошка": "картопля", "картофель": "картопля", "лук": "цибуля", "чеснок": "часник", "морковь": "морква",
    "морковка": "морква", "капуста": "капуста", "помидоры": "томати", "помидор": "томати", "томаты": "томати",
    "огурцы": "огірки", "огурец": "огірки", "перец": "перець", "яблоки": "яблука", "яблоко": "яблука",
    "груши": "груші", "бананы": "банани", "банан": "банани", "апельсины": "апельсини", "мандарины": "мандарини",
    "лимон": "лимон", "виноград": "виноград", "клубника": "полуниця", "грибы": "гриби", "шампиньоны": "печериці",
    "сметана": "сметана", "кефир": "кефір", "ряженка": "ряжанка", "йогурт": "йогурт", "молоко": "молоко",
    "сливки": "вершки", "сгущенка": "згущене", "сгущёнка": "згущене", "пельмени": "пельмені", "вареники": "вареники",
    "мыло": "мило", "шампунь": "шампунь", "порошок": "порошок", "стиралка": "пральний", "туалетная": "туалетний",
    "туалетка": "туалетний", "бумага": "папір", "салфетки": "серветки", "подгузники": "підгузки",
    "памперсы": "підгузки", "прокладки": "прокладки", "зубная": "зубна", "паста": "паста", "щетка": "щітка",
    "корм": "корм", "кошек": "котів", "кошачий": "котів", "собак": "собак", "собачий": "собак",
    "сигареты": "сигарети", "сиги": "сигарети", "энергетик": "енергетичний", "энергетики": "енергетичний",
    "газиков": "газований", "кола": "cola", "колу": "cola", "пепси": "pepsi", "фанта": "fanta", "спрайт": "sprite",
}

CYR_LAT = {"а": "a", "б": "b", "в": "v", "г": "h", "ґ": "g", "д": "d", "е": "e", "є": "ye", "ж": "zh", "з": "z",
           "и": "y", "і": "i", "ї": "yi", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p",
           "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh",
           "щ": "shch", "ь": "", "ю": "yu", "я": "ya", "ы": "y", "э": "e", "ё": "yo", "ъ": "", "'": ""}
RU_UA = str.maketrans({"ы": "и", "э": "е", "ё": "е", "ъ": "'"})
LAT_LOOSE = str.maketrans({"h": "g", "y": "i", "w": "v", "x": "ks", "q": "k", "c": "k", "j": "i", "o": "a", "e": "i"})

STOP = {"і", "й", "та", "з", "із", "зі", "для", "в", "у", "на", "и", "с", "со", "по", "the", "and"}
_lock = threading.Lock()
_vocab: Counter = Counter()
_dirty = {"n": 0}


def fold(text: str) -> str:
    return (text or "").lower().replace("ʼ", "'").replace("’", "'").replace("ё", "е")


HOMOGLYPHS = str.maketrans({"a": "а", "e": "е", "o": "о", "p": "р", "c": "с", "x": "х", "y": "у", "i": "і",
                            "k": "к", "m": "м", "t": "т", "h": "н", "b": "в"})
CYR = re.compile(r"[а-яіїєґ]")


def unmix(word: str) -> str:
    latin_letters = sum(ch.isascii() and ch.isalpha() for ch in word)
    if latin_letters and len(CYR.findall(word)) >= latin_letters:
        return word.translate(HOMOGLYPHS)
    return word


def pure(word: str) -> bool:
    has_latin = any(ch.isascii() and ch.isalpha() for ch in word)
    return not (has_latin and CYR.search(word))


def words(text: str) -> list[str]:
    return [unmix(w) for w in WORD_RE.findall(fold(text).replace("-", " "))]


def query_words(text: str) -> list[str]:
    return [w for w in words(text) if w not in STOP]


def latin(word: str) -> str:
    return "".join(CYR_LAT.get(ch, ch) for ch in word)


def loose(word: str) -> str:
    base = latin(word).translate(LAT_LOOSE)
    return re.sub(r"(.)\1+", r"\1", base)


def distance(a: str, b: str, limit: int) -> int:
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous2, previous = None, list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i] + [0] * len(b)
        best = current[0]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            current[j] = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost)
            if previous2 is not None and i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                current[j] = min(current[j], previous2[j - 2] + 1)
            best = min(best, current[j])
        if best > limit:
            return limit + 1
        previous2, previous = previous, current
    return previous[-1]


def allowance(word: str) -> int:
    return 0 if len(word) <= 3 else 1 if len(word) <= 6 else 2


def stem(word: str) -> str:
    if len(word) <= 4 or word[0].isdigit():
        return word
    if len(word) >= 7:
        return word[:max(4, len(word) - 3)]
    return word[:max(3, len(word) - 2)]


def load_vocab() -> None:
    try:
        data = json.loads(VOCAB_FILE.read_text(encoding="utf-8"))
        clean: Counter = Counter()
        for key, value in data.items():
            word = unmix(key)
            if pure(word):
                clean[word] += int(value)
        with _lock:
            _vocab.update(clean)
    except (OSError, ValueError, TypeError, AttributeError):
        pass


def save_vocab() -> None:
    try:
        stored = json.loads(VOCAB_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    with _lock:
        for key, value in stored.items():
            word = unmix(key)
            if pure(word) and isinstance(value, int) and value > _vocab.get(word, 0):
                _vocab[word] = value
        data = dict(_vocab.most_common(60000))
        _dirty["n"] = 0
    VOCAB_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = VOCAB_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    temp.replace(VOCAB_FILE)


def learn(titles: list[str]) -> None:
    with _lock:
        for title in titles:
            for word in words(title):
                if len(word) >= 3 and not word[0].isdigit() and pure(word):
                    _vocab[word] += 1
                    _dirty["n"] += 1
    if _dirty["n"] > 500:
        save_vocab()


def vocab_size() -> int:
    return len(_vocab)


def correct(word: str) -> str:
    if word in SLANG:
        return SLANG[word]
    plain = word.translate(RU_UA)
    if plain in SLANG:
        return SLANG[plain]
    if len(word) < 4 or word[0].isdigit():
        return word
    single = re.sub(r"(.)\1+", r"\1", word)
    if single != word and _vocab.get(word, 0) < 2:
        return correct(single)
    limit = allowance(word)
    slang = [(distance(plain, key, limit + 1), key) for key in SLANG
             if len(plain) >= 5 and abs(len(key) - len(plain)) <= limit + 1]
    slang = [(gap, key) for gap, key in slang
             if gap <= limit or (gap == limit + 1 and key[:3] == plain[:3])]
    with _lock:
        if any(c.startswith(word) for c, n in _vocab.items() if n >= 2 and len(c) > len(word)):
            return word
        if slang and _vocab.get(word, 0) < 2:
            gap, key = min(slang)
            if gap == 1 or not any(distance(word, c, gap - 1) < gap for c, n in _vocab.items() if n >= 2 and abs(len(c) - len(word)) < gap):
                return SLANG[key]
        if _vocab.get(word, 0) >= 2:
            return word
        limit = allowance(word)
        best, best_score = word, None
        key = loose(word)
        for candidate, count in _vocab.items():
            if count < 2 or abs(len(candidate) - len(word)) > limit + 2:
                continue
            gap, penalty = distance(word, candidate, limit), 0.0
            if gap > limit and (len(word) >= 5 or candidate[0].isascii() == word[0].isascii()):
                gap = distance(key, loose(candidate), limit)
                penalty = 0.5 if candidate[0].isascii() == word[0].isascii() else 1.1
            if gap <= limit:
                score = (gap + penalty, -count)
                if best_score is None or score < best_score:
                    best, best_score = candidate, score
    return best


BRANDS = {
    "кока кола": "coca cola", "кока-кола": "coca cola", "кокакола": "coca cola", "пепси": "pepsi", "пепсі": "pepsi",
    "фанта": "fanta", "спрайт": "sprite", "швепс": "schweppes", "моршинська": "моршинська", "боржоми": "borjomi",
    "лейс": "lay's", "лэйс": "lay's", "лейз": "lay's", "лэйз": "lay's", "принглс": "pringles", "читос": "cheetos",
    "нескафе": "nescafe", "голд": "gold", "нескафэ": "nescafe", "якобс": "jacobs", "якобз": "jacobs", "лаваца": "lavazza",
    "лавацца": "lavazza", "чибо": "tchibo", "жокей": "жокей", "ахмад": "ahmad", "липтон": "lipton", "грінфілд": "greenfield",
    "гринфилд": "greenfield", "мілка": "milka", "милка": "milka", "сникерс": "snickers", "снікерс": "snickers",
    "марс": "mars", "твикс": "twix", "твікс": "twix", "баунти": "bounty", "кіндер": "kinder", "киндер": "kinder",
    "нутелла": "nutella", "рошен": "roshen", "орео": "oreo", "мівіна": "мівіна", "мивина": "мівіна",
    "хайнц": "heinz", "торчин": "торчин", "кальве": "calve", "данон": "danone", "активиа": "activia",
    "актівіа": "activia", "чудо": "чудо", "растішка": "растішка", "президент": "president", "хохланд": "hochland",
    "ферреро": "ferrero", "рафаэлло": "raffaello", "рафаелло": "raffaello", "ред булл": "red bull", "редбул": "red bull",
    "монстр": "monster", "бёрн": "burn", "берн": "burn", "оболонь": "оболонь", "стелла": "stella artois",
    "хайнекен": "heineken", "карлсберг": "carlsberg", "туборг": "tuborg", "будвайзер": "budweiser",
    "хортица": "хортиця", "немиров": "nemiroff", "немірофф": "nemiroff", "абсолют": "absolut", "джек дэниелс": "jack daniel's",
    "джемесон": "jameson", "джеймсон": "jameson", "мартини": "martini", "мартіні": "martini", "бейлис": "baileys",
    "пампепрс": "pampers", "памперс": "pampers", "хаггис": "huggies", "хагіс": "huggies", "ариэль": "ariel",
    "аріель": "ariel", "персил": "persil", "тайд": "tide", "фейри": "fairy", "фейрі": "fairy", "колгейт": "colgate",
    "бленд а мед": "blend-a-med", "хед энд шолдерс": "head & shoulders", "пантин": "pantene", "дав": "dove",
    "нивея": "nivea", "нівея": "nivea", "олд спайс": "old spice", "жиллетт": "gillette", "жилет": "gillette",
    "вискас": "whiskas", "віскас": "whiskas", "фрискис": "friskies", "фріскіс": "friskies", "педигри": "pedigree",
    "роял канин": "royal canin", "пурина": "purina", "шеба": "sheba", "кіт кет": "kitekat", "китекат": "kitekat",
}


def apply_brands(text: str) -> str:
    text = " " + " ".join(words(text)) + " "
    for spoken, brand in sorted(BRANDS.items(), key=lambda kv: -len(kv[0])):
        text = text.replace(f" {spoken} ", f" {brand} ")
    return text.strip()


def understand(query: str) -> tuple[str, list[str]]:
    original = query_words(apply_brands(query))
    brand_words = {w for brand in BRANDS.values() for w in words(brand)}
    fixed = [w if w in brand_words else correct(w) for w in original]
    text = " ".join(fixed)
    variants = [text]
    latin_text = " ".join(latin(w) if not w.isascii() and w not in SLANG.values() and w[0].isalpha() else w for w in fixed)
    if latin_text != text:
        variants.append(latin_text)
    return text, variants


def word_matches(query_word: str, title_words: list[str]) -> bool:
    head = stem(query_word)
    if any(w.startswith(head) or head in w for w in title_words):
        return True
    limit = allowance(query_word)
    if not limit:
        return False
    key = loose(query_word)
    for word in title_words:
        piece = word[:len(query_word) + 1]
        if distance(query_word, piece, limit) <= limit or distance(query_word, word, limit) <= limit:
            return True
        if distance(key, loose(word), limit) <= limit:
            return True
    return False


def match_level(query: str, title: str) -> int:
    asked = query_words(query)
    title_words = words(title)
    if not asked or not title_words:
        return 0
    def same(t: str, w: str) -> bool:
        return t == w or (len(w) > 3 and abs(len(t) - len(w)) <= 1 and t[:len(w) - 1] == w[:len(w) - 1])

    def position(w: str) -> int:
        return next((i for i, t in enumerate(title_words) if same(t, w)), 9)

    if all(any(same(t, w) for t in title_words) for w in asked):
        if same(title_words[0], asked[0]):
            return 30
        return 20 - min(position(asked[0]), 9)
    if all(any(t.startswith(stem(w)) or stem(w) in t for t in title_words) for w in asked):
        return 10
    return 0


def relevant(query: str, title: str) -> bool:
    title_words = words(title)
    return all(word_matches(w, title_words) for w in query_words(query))


def suggest(text: str, limit: int = 8) -> dict:
    typed = words(text)
    if not typed:
        return {"fixed": "", "complete": []}
    understood, _ = understand(text)
    fixed = understood if understood != " ".join(w for w in typed if w not in STOP) else ""
    last = typed[-1]
    head = understand(" ".join(typed[:-1]))[0] if len(typed) > 1 else ""
    found: list[str] = []
    if len(last) >= 2 and not last[0].isdigit():
        found += [value for key, value in SLANG.items() if key.startswith(last) and len(last) >= 3]
        found += [value for key, value in BRANDS.items() if key.startswith(last) and len(last) >= 3]
        prefixes = {last, latin(last)} if not last.isascii() and len(last) >= 3 else {last}
        with _lock:
            options = sorted(((n, w) for w, n in _vocab.items()
                              if n >= 2 and w != last and any(w.startswith(p) for p in prefixes)), reverse=True)
        found += [w for _, w in options]
    complete, seen = [], set()
    for word in found:
        phrase = f"{head} {word}".strip()
        if phrase not in seen and phrase != fixed and phrase != " ".join(typed):
            seen.add(phrase)
            complete.append(phrase)
        if len(complete) >= limit:
            break
    return {"fixed": fixed, "complete": complete}


def unknown_words(query: str) -> list[str]:
    result = []
    with _lock:
        for word in query_words(query):
            if len(word) < 3 or word[0].isdigit() or word in SLANG or word.translate(RU_UA) in SLANG:
                continue
            if _vocab.get(word, 0) >= 2 or any(c.startswith(word) for c, n in _vocab.items() if n >= 2):
                continue
            result.append(word)
    return result


def neighbors(query: str, per_word: int = 8) -> list[str]:
    found: list[str] = []
    with _lock:
        items = [(c, n) for c, n in _vocab.items() if n >= 2]
    for word in query_words(query):
        if len(word) < 3 or word[0].isdigit():
            continue
        key = loose(word)
        scored = []
        for candidate, count in items:
            if abs(len(candidate) - len(word)) > 3:
                continue
            gap = min(distance(word, candidate, 2), distance(key, loose(candidate), 2))
            if gap <= 2:
                scored.append((gap, -count, candidate))
        found += [c for _, _, c in sorted(scored)[:per_word]]
    return list(dict.fromkeys(found))
