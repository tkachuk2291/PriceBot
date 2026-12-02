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
    "кофи": "кава", "какао": "какао", "сок": "сік", "соки": "сік", "вода": "вода", "минералка": "мінеральна",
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
LAT_LOOSE = str.maketrans({"h": "g", "y": "i", "w": "v", "x": "ks", "q": "k", "c": "k", "j": "y"})

STOP = {"і", "й", "та", "з", "із", "зі", "для", "в", "у", "на", "и", "с", "со", "по", "the", "and"}
_lock = threading.Lock()
_vocab: Counter = Counter()
_dirty = {"n": 0}


def fold(text: str) -> str:
    return (text or "").lower().replace("ʼ", "'").replace("’", "'").replace("ё", "е")


def words(text: str) -> list[str]:
    return WORD_RE.findall(fold(text))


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
    return word[:max(3, len(word) - 2)] if len(word) > 4 and not word[0].isdigit() else word


def load_vocab() -> None:
    try:
        data = json.loads(VOCAB_FILE.read_text(encoding="utf-8"))
        with _lock:
            _vocab.update({k: int(v) for k, v in data.items()})
    except (OSError, ValueError, TypeError, AttributeError):
        pass


def save_vocab() -> None:
    with _lock:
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
                if len(word) >= 3 and not word[0].isdigit():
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
    with _lock:
        if _vocab.get(word, 0) >= 2:
            return word
        limit = allowance(word)
        best, best_score = word, None
        key = loose(word)
        for candidate, count in _vocab.items():
            if count < 2 or abs(len(candidate) - len(word)) > limit + 2:
                continue
            gap = distance(word, candidate, limit)
            if gap > limit:
                gap = distance(key, loose(candidate), limit) if candidate[0].isascii() != word[0].isascii() else limit + 1
            if gap <= limit:
                score = (gap, -count)
                if best_score is None or score < best_score:
                    best, best_score = candidate, score
    return best


def understand(query: str) -> tuple[str, list[str]]:
    original = query_words(query)
    fixed = [correct(w) for w in original]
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
