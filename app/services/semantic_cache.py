"""Cache sémantique des réponses du copilote (US-10), stocké dans Redis.

Principe
    1. Recherche EXACTE : même question normalisée (casse, accents, ponctuation, espaces) -> réponse en
       quelques millisecondes, sans calculer d'embedding.
    2. Recherche SÉMANTIQUE : embedding de la question (le même modèle que le RAG, bge-m3) et cosinus avec les
       questions déjà en cache ; réponse réutilisée si cosinus >= CACHE_THRESHOLD (0,95 par défaut).

Garde-fou propre à la BI (anti faux positifs)
    « CA de septembre 2020 » et « CA d'août 2020 » ont un cosinus > 0,95 avec presque tous les modèles, mais pas la
    même réponse. On ne compare donc que des questions de même SIGNATURE : mêmes nombres, mêmes mois et mots de
    période (jour, semaine, hier...), même sens (plus/moins, hausse/baisse), même famille de mesure (CA, unités,
    panier...), mêmes axes (couleur, catégorie...), mêmes valeurs citées (Menswear, noir...) et même négation.
    La signature sert aussi de « seau » Redis : la recherche ne compare que quelques vecteurs.

Invalidation configurable
    - CACHE_TTL_S : durée de vie d'une entrée (24 h par défaut) ;
    - génération : POST /api/v1/cache/invalidate ou ``scripts/kpi_views.py --refresh`` incrémentent un compteur
      Redis ; toutes les anciennes entrées deviennent invisibles d'un coup (puis expirent seules) ;
    - CACHE_VERSION : à changer dans le .env quand le prompt ou le modèle change ;
    - empreinte des données (max(date_key) et nombre de ventes) incluse dans l'espace de noms : recharger la base
      vide le cache.

Redis absent ou en panne : le cache se désactive 30 s (disjoncteur) et le copilote répond normalement.
"""

from __future__ import annotations

import base64
import builtins
import hashlib
import json
import logging
import math
import os
import re
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

logger = logging.getLogger("retailbi.cache")

DEFAULT_THRESHOLD = 0.95
DEFAULT_TTL_S = 24 * 3600
MAX_PER_BUCKET = 50
BREAKER_S = 30.0


# --------------------------------------------------------------------------- #
# Normalisation et signature
# --------------------------------------------------------------------------- #
def ascii_fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower().replace("’", "'"))
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def normalize_question(text: str) -> str:
    """« Quel est le CA, en Septembre 2020 ? » -> « quel est le ca en septembre 2020 »."""
    text = ascii_fold(text)
    text = re.sub(r"[^\w%]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


# fmt: off
_MONTHS = {
    "janvier": "01", "janv": "01", "jan": "01", "fevrier": "02", "fevr": "02", "fev": "02", "mars": "03",
    "avril": "04", "avr": "04", "mai": "05", "juin": "06", "juillet": "07", "juil": "07", "aout": "08",
    "septembre": "09", "sept": "09", "octobre": "10", "oct": "10", "novembre": "11", "nov": "11",
    "decembre": "12", "dec": "12",
}
_NUMBER_WORDS = {
    "deux": "2", "trois": "3", "quatre": "4", "cinq": "5", "six": "6", "sept": "7",
    "huit": "8", "neuf": "9", "dix": "10", "douze": "12", "quinze": "15", "vingt": "20", "trente": "30",
    "cent": "100",
}
# mot (après normalisation) -> classe ; plusieurs mots d'une même classe sont équivalents
_TIME_WORDS = {
    "aujourd": "t:jour0", "hier": "t:jour-1", "avant": "t:avant", "veille": "t:jour-1",
    "jour": "t:jour", "jours": "t:jour", "journee": "t:jour", "journalier": "t:jour", "quotidien": "t:jour",
    "quotidienne": "t:jour", "semaine": "t:semaine", "semaines": "t:semaine", "hebdomadaire": "t:semaine",
    "hebdo": "t:semaine", "weekend": "t:weekend", "mois": "t:mois", "mensuel": "t:mois", "mensuelle": "t:mois",
    "trimestre": "t:trimestre", "trimestres": "t:trimestre", "trimestriel": "t:trimestre", "semestre": "t:semestre",
    "annee": "t:annee", "annees": "t:annee", "an": "t:annee", "ans": "t:annee", "annuel": "t:annee",
    "annuelle": "t:annee", "dernier": "t:dernier", "derniere": "t:dernier", "derniers": "t:dernier",
    "dernieres": "t:dernier", "precedent": "t:precedent", "precedente": "t:precedent", "passe": "t:precedent",
    "passee": "t:precedent", "prochain": "t:futur", "prochaine": "t:futur", "suivant": "t:futur",
    "ci": "t:courant", "cette": "t:courant", "courant": "t:courant", "actuel": "t:courant",
    "depuis": "t:depuis", "entre": "t:entre", "avant-hier": "t:jour-2", "debut": "t:debut", "fin": "t:fin",
    "lundi": "t:lundi", "mardi": "t:mardi", "mercredi": "t:mercredi", "jeudi": "t:jeudi", "vendredi": "t:vendredi",
    "samedi": "t:samedi", "dimanche": "t:dimanche", "hiver": "t:hiver", "printemps": "t:printemps",
    "ete": "t:ete", "automne": "t:automne", "noel": "t:noel", "soldes": "t:soldes", "glissant": "t:glissant",
    "glissante": "t:glissant", "cumul": "t:cumul", "cumule": "t:cumul",
}
_POLARITY_WORDS = {
    "plus": "p:plus", "meilleur": "p:plus", "meilleurs": "p:plus", "meilleures": "p:plus", "top": "p:plus",
    "max": "p:plus", "maximum": "p:plus", "premiers": "p:plus", "moins": "p:moins", "pire": "p:moins",
    "pires": "p:moins", "flop": "p:moins", "min": "p:moins", "minimum": "p:moins", "derniers_classement": "p:moins",
    "hausse": "p:hausse", "progresse": "p:hausse", "progressent": "p:hausse", "progression": "p:hausse",
    "augmente": "p:hausse", "augmentent": "p:hausse", "augmentation": "p:hausse", "croissance": "p:hausse",
    "baisse": "p:baisse", "recul": "p:baisse", "reculent": "p:baisse", "diminue": "p:baisse",
    "diminuent": "p:baisse", "diminution": "p:baisse", "chute": "p:baisse", "decroissance": "p:baisse",
    "compare": "p:compare", "comparer": "p:compare", "comparaison": "p:compare", "versus": "p:compare",
    "vs": "p:compare", "evolution": "p:evolution", "tendance": "p:evolution", "variation": "p:evolution",
    "prevision": "p:prevision", "prevoir": "p:prevision", "prevu": "p:prevision", "prevue": "p:prevision",
    "alerte": "p:alerte", "alertes": "p:alerte", "rupture": "p:alerte", "moyenne": "p:moyenne",
    "moyen": "p:moyen", "total": "p:total", "part": "p:part", "parts": "p:part", "pourcentage": "p:part",
    "repartition": "p:part", "mix": "p:part", "pourquoi": "p:pourquoi", "evolue": "p:evolution",
    "evoluent": "p:evolution",
}
_MEASURE_WORDS = {
    "ca": "m:ca", "chiffre": "m:ca", "affaires": "m:ca", "revenu": "m:ca", "revenus": "m:ca", "recette": "m:ca",
    "recettes": "m:ca", "rapporte": "m:ca", "rapportent": "m:ca", "unites": "m:volume", "unite": "m:volume",
    "volume": "m:volume", "volumes": "m:volume", "quantite": "m:volume", "quantites": "m:volume",
    "vendu": "m:volume", "vendus": "m:volume", "vendues": "m:volume", "vendent": "m:volume", "vend": "m:volume", "ventes": "m:ventes", "vente": "m:ventes", "articles_vendus": "m:volume",
    "panier": "m:panier", "paniers": "m:panier", "prix": "m:prix", "client": "m:clients",
    "clients": "m:clients", "acheteurs": "m:clients", "frequence": "m:frequence", "stock": "m:stock",
    "stocks": "m:stock", "couverture": "m:couverture", "rotation": "m:rotation", "ecoulement": "m:ecoulement",
    "marge": "m:marge", "retour": "m:retour", "retours": "m:retour", "mae": "m:mae",
}
_AXIS_WORDS = {
    "couleur": "a:couleur", "couleurs": "a:couleur", "teinte": "a:couleur", "categorie": "a:categorie",
    "categories": "a:categorie", "groupe": "a:groupe", "groupes": "a:groupe", "type": "a:type",
    "types": "a:type", "departement": "a:departement", "departements": "a:departement", "rayon": "a:departement",
    "rayons": "a:departement", "section": "a:section", "sections": "a:section", "gamme": "a:gamme",
    "gammes": "a:gamme", "index": "a:gamme", "article": "a:article", "articles": "a:article",
    "produit": "a:article", "produits": "a:article", "reference": "a:article", "references": "a:article",
    "canal": "a:canal", "canaux": "a:canal", "ligne": "a:canal", "magasin": "a:canal", "age": "a:age",
    "ages": "a:age", "tranche": "a:age", "tranches": "a:age", "membre": "a:club", "club": "a:club",
    "saison": "a:saison", "saisons": "a:saison", "motif": "a:motif", "motifs": "a:motif", "tissu": "a:tissu",
}
_NEGATION_WORDS = {"pas", "sans", "hors", "sauf", "excepte", "exclu", "exclus", "jamais", "aucun", "aucune", "ne"}
# Valeurs citées fréquentes (couleurs, gammes H&M) : une valeur différente = une autre question
_VALUE_WORDS = {
    "noir", "black", "blanc", "white", "rouge", "red", "bleu", "blue", "vert", "green", "jaune", "yellow",
    "rose", "pink", "gris", "grey", "gray", "beige", "marron", "brown", "orange", "violet", "purple", "kaki",
    "khaki", "turquoise", "argent", "silver", "or", "gold", "dark", "light", "fonce", "clair", "marine",
    "ladieswear", "menswear", "divided", "baby", "children", "kids", "enfant", "enfants", "bebe", "femme",
    "femmes", "homme", "hommes", "sport", "lingerie", "accessories", "accessoires", "shoes", "chaussures",
    "trousers", "pantalon", "pantalons", "dress", "robe", "robes", "jeans", "sweater", "pull", "pulls",
    "underwear", "socks", "chaussettes", "garment", "upper", "lower", "body", "swimwear", "maillot",
}
_STOP = {"le", "la", "les", "de", "du", "des", "d", "l", "un", "une", "et", "en", "a", "au", "aux", "par", "pour",
         "sur", "dans", "quel", "quelle", "quels", "quelles", "est", "sont", "ont", "qui", "que", "quoi", "me",
         "moi", "donne", "donner", "montre", "affiche", "liste", "peux", "tu", "vous", "nous", "il", "elle"}


# fmt: on
_DEFINITION_RE = re.compile(
    r"qu est ce qu|c est quoi|\bdefini|\bsignifi|veut dire|\bformule|comment\b.*\bcalcul|\bmethode"
)
_KNOWN = (
    set(_MONTHS)
    | set(_NUMBER_WORDS)
    | set(_TIME_WORDS)
    | set(_POLARITY_WORDS)
    | set(_MEASURE_WORDS)
    | set(_AXIS_WORDS)
    | _NEGATION_WORDS
    | _STOP
)


def question_signature(question: str) -> tuple[str, ...]:
    """Ensemble trié des éléments qui CHANGENT la réponse d'une question BI (voir docstring du module)."""
    text = normalize_question(question)
    tokens = text.split()
    sig: set[str] = set()
    for i, tok in enumerate(tokens):
        if tok.isdigit():
            sig.add(f"n:{int(tok)}")
            continue
        number = re.fullmatch(r"(\d+)(?:e|er|eme|%|k)?", tok)
        if number:
            sig.add(f"n:{int(number.group(1))}")
            continue
        if tok in _MONTHS and not (tok == "sept" and i + 1 < len(tokens) and tokens[i + 1] in _AXIS_WORDS):
            sig.add(f"mois:{_MONTHS[tok]}")
            continue
        if tok in _NUMBER_WORDS and i + 1 < len(tokens) and tokens[i + 1] not in _STOP:
            sig.add(f"n:{_NUMBER_WORDS[tok]}")
        for table in (_TIME_WORDS, _POLARITY_WORDS, _MEASURE_WORDS, _AXIS_WORDS):
            if tok in table:
                sig.add(table[tok])
        if tok in _NEGATION_WORDS:
            sig.add("neg")
        if tok in _VALUE_WORDS:
            sig.add(f"v:{tok}")
    if _DEFINITION_RE.search(text):
        sig.add("p:definition")
    for quoted in re.findall(r"[\"«“']([^\"»”']{2,40})[\"»”']", question):
        sig.add(f"v:{normalize_question(quoted)}")
    for word in re.findall(r"(?<!^)(?<![.?!]\s)\b[A-Z][a-zA-Z]{2,}\b", question.strip()):
        folded = ascii_fold(word)
        if word.upper() != word and folded not in _KNOWN:  # « Menswear » ; pas « CA » ni « Septembre »
            sig.add(f"v:{folded}")
    return tuple(sorted(sig))


def signature_key(signature: Sequence[str]) -> str:
    return hashlib.sha1("|".join(signature).encode("utf-8")).hexdigest()[:16]


def exact_key(normalized: str, mode: str) -> str:
    return hashlib.sha1(f"{mode}|{normalized}".encode()).hexdigest()[:24]


# --------------------------------------------------------------------------- #
# Vecteurs
# --------------------------------------------------------------------------- #
def to_unit_vector(vector: Any) -> list[float]:
    values = [float(v) for v in (vector.tolist() if hasattr(vector, "tolist") else vector)]
    norm = math.sqrt(sum(v * v for v in values))
    return [v / norm for v in values] if norm > 0 else values


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b) or not a:
        return -1.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else -1.0


def pack_vector(vector: Sequence[float]) -> str:
    import array

    return base64.b64encode(array.array("f", vector).tobytes()).decode("ascii")


def unpack_vector(data: str) -> list[float]:
    import array

    arr = array.array("f")
    arr.frombytes(base64.b64decode(data))
    return list(arr)


class MemoEmbedder:
    """Enveloppe l'embedder du RAG : la question encodée pour le cache n'est pas ré-encodée par la recherche.

    Installée sur ``RAGEngine.embedder`` : en cas d'absence dans le cache, la recherche dense réutilise le
    vecteur déjà calculé (aucun surcoût de latence). Les autres appels passent tels quels.
    """

    def __init__(self, inner: Any, size: int = 256) -> None:
        self.inner = inner
        self._memo: OrderedDict[str, Any] = OrderedDict()
        self._size = size
        self._lock = threading.Lock()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def encode(self, texts: Any, *args: Any, **kwargs: Any) -> Any:
        if args or kwargs or not isinstance(texts, list) or len(texts) != 1 or not isinstance(texts[0], str):
            return self.inner.encode(texts, *args, **kwargs)
        key = texts[0]
        with self._lock:
            if key in self._memo:
                self._memo.move_to_end(key)
                return self._memo[key]
        result = self.inner.encode(texts)
        with self._lock:
            self._memo[key] = result
            while len(self._memo) > self._size:
                self._memo.popitem(last=False)
        return result

    def encode_one(self, text: str) -> list[float]:
        result = self.encode([text])
        return to_unit_vector(result[0])


# --------------------------------------------------------------------------- #
# Stockage
# --------------------------------------------------------------------------- #
class CacheBackend(Protocol):
    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, value: str, ttl_s: int) -> None: ...
    async def mget(self, keys: list[str]) -> list[str | None]: ...
    async def sadd(self, key: str, member: str, ttl_s: int) -> None: ...
    async def smembers(self, key: str) -> builtins.set[str]: ...
    async def srem(self, key: str, members: list[str]) -> None: ...
    async def incr(self, key: str) -> int: ...
    async def ping(self) -> bool: ...


class MemoryBackend:
    """Stockage en mémoire du processus (tests, ou CACHE_BACKEND=memory sans Redis). Gère l'expiration."""

    def __init__(self, clock: Any = time.monotonic) -> None:
        self.clock = clock
        self.values: dict[str, tuple[Any, float | None]] = {}

    def _alive(self, key: str) -> Any:
        item = self.values.get(key)
        if item is None:
            return None
        value, expires = item
        if expires is not None and self.clock() >= expires:
            del self.values[key]
            return None
        return value

    async def get(self, key: str) -> str | None:
        value = self._alive(key)
        return None if value is None else str(value)

    async def set(self, key: str, value: str, ttl_s: int) -> None:
        self.values[key] = (value, self.clock() + ttl_s if ttl_s > 0 else None)

    async def mget(self, keys: list[str]) -> list[str | None]:
        return [await self.get(k) for k in keys]

    async def sadd(self, key: str, member: str, ttl_s: int) -> None:
        current = self._alive(key)
        members = set(current) if isinstance(current, set) else set()
        members.add(member)
        self.values[key] = (members, self.clock() + ttl_s if ttl_s > 0 else None)

    async def smembers(self, key: str) -> builtins.set[str]:
        value = self._alive(key)
        return set(value) if isinstance(value, set) else set()

    async def srem(self, key: str, members: list[str]) -> None:
        value = self._alive(key)
        if isinstance(value, set):
            value.difference_update(members)

    async def incr(self, key: str) -> int:
        value = int(self._alive(key) or 0) + 1
        self.values[key] = (str(value), None)
        return value

    async def ping(self) -> bool:
        return True


class RedisBackend:
    """Redis via redis-py asyncio (redis.asyncio). Délais courts : un Redis lent ne doit pas ralentir le chat."""

    def __init__(self, client: Any) -> None:
        self.client = client

    @classmethod
    def from_url(cls, url: str) -> RedisBackend:
        import redis.asyncio as redis_asyncio  # import tardif : la CI n'a pas besoin du paquet redis

        client = redis_asyncio.from_url(
            url, decode_responses=True, socket_timeout=0.25, socket_connect_timeout=0.25, health_check_interval=30
        )
        return cls(client)

    async def get(self, key: str) -> str | None:
        value = await self.client.get(key)
        return None if value is None else str(value)

    async def set(self, key: str, value: str, ttl_s: int) -> None:
        await self.client.set(key, value, ex=ttl_s if ttl_s > 0 else None)

    async def mget(self, keys: list[str]) -> list[str | None]:
        return list(await self.client.mget(keys)) if keys else []

    async def sadd(self, key: str, member: str, ttl_s: int) -> None:
        await self.client.sadd(key, member)
        if ttl_s > 0:
            await self.client.expire(key, ttl_s)

    async def smembers(self, key: str) -> builtins.set[str]:
        return {str(m) for m in await self.client.smembers(key)}

    async def srem(self, key: str, members: list[str]) -> None:
        if members:
            await self.client.srem(key, *members)

    async def incr(self, key: str) -> int:
        return int(await self.client.incr(key))

    async def ping(self) -> bool:
        return bool(await self.client.ping())


# --------------------------------------------------------------------------- #
# Cache
# --------------------------------------------------------------------------- #
@dataclass
class CacheConfig:
    enabled: bool = True
    threshold: float = DEFAULT_THRESHOLD
    ttl_s: int = DEFAULT_TTL_S
    version: str = "v1"
    namespace: str = "retailbi:cache"
    use_signature: bool = True

    @classmethod
    def from_env(cls) -> CacheConfig:
        return cls(
            enabled=os.getenv("CACHE_ENABLED", "1") == "1",
            threshold=float(os.getenv("CACHE_THRESHOLD", str(DEFAULT_THRESHOLD))),
            ttl_s=int(os.getenv("CACHE_TTL_S", str(DEFAULT_TTL_S))),
            version=os.getenv("CACHE_VERSION", "v1"),
            namespace=os.getenv("CACHE_NAMESPACE", "retailbi:cache"),
            use_signature=os.getenv("CACHE_SIGNATURE", "1") == "1",
        )


@dataclass
class CacheHit:
    entry: dict[str, Any]
    kind: str  # "exact" ou "semantic"
    similarity: float
    lookup_ms: float
    embed_ms: float

    def info(self) -> dict[str, Any]:
        return {
            "hit": True,
            "kind": self.kind,
            "similarity": round(self.similarity, 4),
            "matched_question": self.entry.get("question"),
            "age_s": round(time.time() - float(self.entry.get("created_at", time.time())), 1),
            "lookup_ms": self.lookup_ms,
        }


@dataclass
class Lookup:
    """Résultat d'une recherche : hit (ou None), vecteur déjà calculé (réutilisé pour l'écriture)."""

    hit: CacheHit | None
    vector: list[float] | None
    lookup_ms: float
    embed_ms: float
    best_similarity: float | None = None
    reason: str | None = None


@dataclass
class CacheStats:
    hits_exact: int = 0
    hits_semantic: int = 0
    misses: int = 0
    bypassed: int = 0
    stores: int = 0
    errors: int = 0
    near_misses: list[float] = field(default_factory=list)  # meilleurs cosinus sous le seuil (calibrage)

    def as_dict(self) -> dict[str, Any]:
        lookups = self.hits_exact + self.hits_semantic + self.misses
        return {
            "hits_exact": self.hits_exact,
            "hits_semantic": self.hits_semantic,
            "misses": self.misses,
            "bypassed": self.bypassed,
            "stores": self.stores,
            "errors": self.errors,
            "hit_rate": round((self.hits_exact + self.hits_semantic) / lookups, 4) if lookups else None,
            "best_similarity_of_misses": sorted(self.near_misses)[-10:],
        }


EmbedFn = Any  # Callable[[str], list[float]] (synchrone, appelé dans un thread)


class SemanticCache:
    def __init__(
        self,
        backend: CacheBackend,
        config: CacheConfig,
        embed: EmbedFn | None = None,
        data_fingerprint: str = "na",
        clock: Any = time.monotonic,
    ) -> None:
        self.backend, self.config, self.embed = backend, config, embed
        self.data_fingerprint = data_fingerprint
        self.stats = CacheStats()
        self._clock = clock
        self._down_until = 0.0
        self._generation: tuple[int, float] | None = None

    # ---- disjoncteur ------------------------------------------------------- #
    @property
    def available(self) -> bool:
        return self.config.enabled and self._clock() >= self._down_until

    def _fail(self, exc: BaseException) -> None:
        self.stats.errors += 1
        self._down_until = self._clock() + BREAKER_S
        logger.warning("Cache indisponible (%s) : désactivé %.0f s", type(exc).__name__, BREAKER_S)

    # ---- clés -------------------------------------------------------------- #
    def _gen_key(self) -> str:
        return f"{self.config.namespace}:{self.config.version}:generation"

    async def generation(self) -> int:
        cached = self._generation
        if cached and self._clock() - cached[1] < 2.0:  # relu au plus toutes les 2 s
            return cached[0]
        raw = await self.backend.get(self._gen_key())
        gen = int(raw or 0)
        self._generation = (gen, self._clock())
        return gen

    async def _prefix(self) -> str:
        gen = await self.generation()
        return f"{self.config.namespace}:{self.config.version}:{self.data_fingerprint}:g{gen}"

    # ---- lecture ----------------------------------------------------------- #
    async def lookup(self, question: str, mode: str = "auto") -> Lookup:
        import asyncio

        t0 = time.perf_counter()
        if not self.available:
            return Lookup(None, None, 0.0, 0.0, reason="cache désactivé ou indisponible")
        normalized = normalize_question(question)
        signature = question_signature(question) if self.config.use_signature else ()
        try:
            prefix = await self._prefix()
            entry_id = await self.backend.get(f"{prefix}:x:{exact_key(normalized, mode)}")
            if entry_id:
                raw = await self.backend.get(f"{prefix}:e:{entry_id}")
                if raw:
                    ms = round((time.perf_counter() - t0) * 1000, 2)
                    self.stats.hits_exact += 1
                    return Lookup(CacheHit(json.loads(raw), "exact", 1.0, ms, 0.0), None, ms, 0.0)
            if self.embed is None:
                self.stats.misses += 1
                return Lookup(None, None, round((time.perf_counter() - t0) * 1000, 2), 0.0, reason="pas d'embedder")
            t1 = time.perf_counter()
            vector = to_unit_vector(await asyncio.to_thread(self.embed, question))
            embed_ms = round((time.perf_counter() - t1) * 1000, 2)
            bucket = f"{prefix}:b:{mode}:{signature_key(signature)}"
            ids: list[str] = sorted(await self.backend.smembers(bucket))[-MAX_PER_BUCKET:]
            raws = await self.backend.mget([f"{prefix}:e:{i}" for i in ids])
            best: tuple[float, dict[str, Any]] | None = None
            expired: list[str] = []
            for entry_id, raw in zip(ids, raws):
                if raw is None:
                    expired.append(entry_id)
                    continue
                entry = json.loads(raw)
                sim = cosine(vector, unpack_vector(entry["vector"]))
                if best is None or sim > best[0]:
                    best = (sim, entry)
            if expired:
                await self.backend.srem(bucket, expired)
        except Exception as exc:  # noqa: BLE001 - Redis en panne : on répond sans cache
            self._fail(exc)
            return Lookup(None, None, round((time.perf_counter() - t0) * 1000, 2), 0.0, reason="erreur Redis")
        ms = round((time.perf_counter() - t0) * 1000, 2)
        if best is not None and best[0] >= self.config.threshold:
            self.stats.hits_semantic += 1
            return Lookup(CacheHit(best[1], "semantic", best[0], ms, embed_ms), vector, ms, embed_ms, best[0])
        self.stats.misses += 1
        if best is not None:
            self.stats.near_misses = (self.stats.near_misses + [round(best[0], 4)])[-200:]
        return Lookup(None, vector, ms, embed_ms, best[0] if best else None)

    # ---- écriture ---------------------------------------------------------- #
    async def store(self, question: str, mode: str, payload: dict[str, Any], vector: list[float] | None) -> bool:
        import asyncio

        if not self.available:
            return False
        normalized = normalize_question(question)
        signature = question_signature(question) if self.config.use_signature else ()
        try:
            if vector is None and self.embed is not None:
                vector = to_unit_vector(await asyncio.to_thread(self.embed, question))
            prefix = await self._prefix()
            entry_id = hashlib.sha1(f"{mode}|{normalized}|{time.time()}".encode()).hexdigest()[:20]
            entry = {
                "id": entry_id,
                "question": question,
                "mode": mode,
                "signature": list(signature),
                "created_at": time.time(),
                "vector": pack_vector(vector) if vector else "",
                **payload,
            }
            ttl = self.config.ttl_s
            await self.backend.set(f"{prefix}:e:{entry_id}", json.dumps(entry, ensure_ascii=False, default=str), ttl)
            await self.backend.set(f"{prefix}:x:{exact_key(normalized, mode)}", entry_id, ttl)
            if vector:
                await self.backend.sadd(f"{prefix}:b:{mode}:{signature_key(signature)}", entry_id, ttl)
        except Exception as exc:  # noqa: BLE001
            self._fail(exc)
            return False
        self.stats.stores += 1
        return True

    async def invalidate(self) -> int:
        """Rend toutes les entrées actuelles invisibles (nouvelle génération) ; elles expirent ensuite seules."""
        gen = await self.backend.incr(self._gen_key())
        self._generation = (gen, self._clock())
        return gen

    async def describe(self) -> dict[str, Any]:
        ok = False
        gen: int | None = None
        try:
            ok = await self.backend.ping()
            gen = await self.generation()
        except Exception as exc:  # noqa: BLE001
            logger.debug("ping Redis impossible : %s", exc)
        return {
            "enabled": self.config.enabled,
            "backend": type(self.backend).__name__,
            "reachable": ok,
            "threshold": self.config.threshold,
            "ttl_s": self.config.ttl_s,
            "version": self.config.version,
            "generation": gen,
            "data_fingerprint": self.data_fingerprint,
            "signature_guard": self.config.use_signature,
            **self.stats.as_dict(),
        }
