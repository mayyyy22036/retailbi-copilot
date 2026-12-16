"""Ajoute au reranker deux options pour le CPU (séance 5), sans changer de modèle (bge-reranker-base imposé).

    RERANKER_QUANTIZE=1      poids des couches Linear en int8 (quantification dynamique PyTorch) : plus rapide sur CPU
    RERANKER_MAX_LENGTH=512  longueur maximale question + passage, en tokens

À lancer UNE fois depuis la racine du dépôt (sans effet si c'est déjà fait) :
    python scripts/patch_s5_reranker.py
Ne rien activer dans le .env avant d'avoir mesuré avec scripts/bench_reranker.py (règle anti-vibe-check).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "app" / "services" / "rag_engine.py"

OLD = '''class CrossEncoderReranker:
    """Cross-Encoder sentence-transformers (attention croisée question/passage)."""

    def __init__(self, model_name: str = DEFAULT_RERANKER) -> None:
        from sentence_transformers import CrossEncoder

        self.name = model_name
        self.model = CrossEncoder(model_name, max_length=512)
'''

NEW = '''def quantize_linear_int8(cross_encoder: Any) -> bool:
    """Quantification dynamique int8 des couches Linear (CPU). Renvoie False si impossible (modèle float32 gardé)."""
    try:
        import torch

        target = cross_encoder if isinstance(cross_encoder, torch.nn.Module) else cross_encoder.model
        torch.ao.quantization.quantize_dynamic(target, {torch.nn.Linear}, dtype=torch.qint8, inplace=True)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Quantification int8 du reranker impossible (%s) : modèle float32 gardé", exc)
        return False


class CrossEncoderReranker:
    """Cross-Encoder sentence-transformers (attention croisée question/passage).

    Options du .env : RERANKER_QUANTIZE=1 (int8 sur CPU), RERANKER_MAX_LENGTH (défaut 512).
    """

    def __init__(self, model_name: str = DEFAULT_RERANKER, quantize: bool | None = None,
                 max_length: int | None = None) -> None:
        from sentence_transformers import CrossEncoder

        if quantize is None:
            quantize = os.getenv("RERANKER_QUANTIZE", "0") == "1"
        max_length = max_length or int(os.getenv("RERANKER_MAX_LENGTH", "512"))
        self.model = CrossEncoder(model_name, max_length=max_length, device="cpu" if quantize else None)
        self.quantized = quantize_linear_int8(self.model) if quantize else False
        self.max_length = max_length
        self.name = f"{model_name} (int8)" if self.quantized else model_name
'''


def main() -> int:
    if not TARGET.exists():
        print(f"[ERREUR] {TARGET.relative_to(ROOT)} introuvable : lancez depuis la racine du dépôt.")
        return 1
    with open(TARGET, encoding="utf-8", newline="") as f:
        text = f.read()
    if "def quantize_linear_int8" in text:
        print("[déjà fait] rag_engine.py contient déjà les options du reranker")
        return 0
    crlf = "\r\n" in text
    old, new = (OLD.replace("\n", "\r\n"), NEW.replace("\n", "\r\n")) if crlf else (OLD, NEW)
    if text.count(old) != 1:
        print("[ATTENTION] bloc CrossEncoderReranker attendu introuvable (fichier modifié ?) : rien n'est changé.")
        print("            Envoyez-moi les lignes « class CrossEncoderReranker » à « def predict » de rag_engine.py.")
        return 1
    with open(TARGET, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace(old, new))
    print("[OK] app/services/rag_engine.py : options RERANKER_QUANTIZE et RERANKER_MAX_LENGTH ajoutées")
    return 0


if __name__ == "__main__":
    sys.exit(main())
