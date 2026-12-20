"""Local consistency checks. Feed a fresh instance in chapter reading order."""

from collections import Counter, defaultdict
import re


_KANA = re.compile(r"[ァ-ヺー]{3,}")
_NAME = re.compile(r"\b[A-Z][a-z]{2,}\b")
_CONFUSIONS = str.maketrans({"ト": "ツ", "シ": "ツ", "ソ": "ン"})


def _near_name(a, b):
    """Require a common initial and at most one insertion, deletion or substitution."""
    if a[0] != b[0] or min(len(a), len(b)) < 4 or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    if len(a) > len(b):
        a, b = b, a
    i = next((i for i, c in enumerate(a) if b[i] != c), len(a))
    return a[i:] == b[i + 1:]


class ChapterTerms:
    def __init__(self, glossary):
        self.glossary = {
            key.strip(): value.strip() for key, value in (glossary or {}).items()
            if isinstance(key, str) and isinstance(value, str) and key.strip() and value.strip()
        }
        self._votes = defaultdict(Counter)
        self._seen = defaultdict(set)
        self._examples = {}
        self._crops = {}
        for key in self.glossary:
            if _KANA.fullmatch(key):
                self._seen[key.translate(_CONFUSIONS)].add(key)

    def ocr_conflicts(self, source):
        """Only propose alternatives already seen in this project."""
        for term in sorted(set(_KANA.findall(source))):
            seen = self._seen[term.translate(_CONFUSIONS)]
            if term not in self.glossary and term not in seen:
                for previous in sorted(seen):
                    if sum(a != b for a, b in zip(previous, term)) == 1:
                        yield term, previous, self._examples.get(previous, ('', self.glossary.get(previous, '')))

    def remember_crop(self, source, crop):
        """Bound reference storage; never retain an entire page via a NumPy view."""
        for term in sorted(set(_KANA.findall(source))):
            if term in self._crops or self._examples.get(term, (None,))[0] != source:
                continue
            if len(self._crops) >= 64:
                self._crops.pop(next(iter(self._crops)))
            if 0 < crop.size <= 512 * 1024:
                self._crops[term] = crop.copy()

    def reference_crop(self, term):
        return self._crops.get(term)

    def check(self, source: str, translation: str, *, learn=True) -> tuple[str, list[str]]:
        warnings = []
        if not source or not translation or translation.startswith("[TRANSLATION ERROR"):
            return translation, warnings
        terms = set(_KANA.findall(source))
        names = list(_NAME.finditer(translation))
        warnings.extend(f"OCR: {term} mirip {previous}" for term, previous, _ in self.ocr_conflicts(source))
        if learn and not warnings:
            for term in terms:
                self._seen[term.translate(_CONFUSIONS)].add(term)
                self._examples.setdefault(term, (source[:160], translation[:240]))

        # Only learn from unambiguous alignments. An ordinary sentence opener
        # is weak evidence unless it stands alone or carries an honorific.
        if len(terms) != 1:
            return translation, warnings
        term = next(iter(terms))
        explicit = self.glossary.get(term)
        if any(key and key != term and term in key and key in source for key in self.glossary):
            return translation, warnings
        votes = self._votes[term]
        ranked = votes.most_common(2)
        expected = explicit
        if (not expected and ranked and ranked[0][1] >= 2
                and (len(ranked) == 1 or ranked[0][1] > ranked[1][1])):
            expected = ranked[0][0]
        candidates = []
        honorific = []
        for m in names:
            before = translation[:m.start()].rstrip()
            after = translation[m.end():]
            if re.match(r"-(?:sama|san|chan|kun|dono|sensei)\b", after, re.I):
                honorific.append(m)
            if (any(_near_name(m.group(), prior) for prior in votes) or m.group() in votes
                    or (before and before[-1] not in ".!?…")
                    or not after.strip(" .!?…") or after.startswith("-")):
                candidates.append(m)
        if len(honorific) == 1 and re.search(re.escape(term) + r"\s*(?:様|さん|ちゃん|君|くん|殿|先生)", source):
            candidates = honorific
        # Keep counting the *raw* spelling, even when an earlier provisional
        # choice wins this page. The final chapter pass uses all evidence.
        if learn and not explicit and len(candidates) == 1:
            votes[candidates[0].group()] += 1
        if expected and _NAME.fullmatch(expected) and expected not in [m.group() for m in names]:
            matches = [m for m in candidates if _near_name(m.group(), expected)]
            if len(matches) == 1:
                m = matches[0]
                return translation[:m.start()] + expected + translation[m.end():], warnings
            if explicit or matches:
                warnings.append(f"Periksa ejaan {term} ({expected})")
        if not learn and not expected and len(ranked) > 1 and _near_name(ranked[0][0], ranked[1][0]):
            warnings.append(f"Periksa ejaan {term} ({ranked[0][0]} / {ranked[1][0]})")
        return translation, warnings
