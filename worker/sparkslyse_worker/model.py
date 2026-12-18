"""Gabarits du modèle.

"336m" reprend la forme de SparksLyse-336M : 24 couches, largeur 1024, 16 têtes,
contexte 512. L'original est un Transformer à FFN ReLU de 4096 ; ici on prend
l'architecture Llama (SwiGLU de 2816, RoPE, RMSNorm) pour un nombre de paramètres
proche et un modèle chargeable tel quel dans transformers.

Le vocabulaire suit le tokenizer CamemBERT du dépôt SparksLyse-336M-Instruct
(32 014 tokens), arrondi à 32 064 pour des matrices multiples de 64.
"debug" est minuscule et tourne sur CPU pour les tests.
"""

from __future__ import annotations

from transformers import LlamaConfig, LlamaForCausalLM

PRESETS: dict[str, dict] = {
    "336m": dict(
        hidden_size=1024,
        intermediate_size=2816,
        num_hidden_layers=24,
        num_attention_heads=16,
        num_key_value_heads=16,
        max_position_embeddings=512,
        vocab_size=32064,
    ),
    "debug": dict(
        hidden_size=64,
        intermediate_size=176,
        num_hidden_layers=2,
        num_attention_heads=4,
        num_key_value_heads=4,
        max_position_embeddings=64,
        vocab_size=512,
    ),
}


def build_config(preset: str) -> LlamaConfig:
    if preset not in PRESETS:
        raise ValueError(f"gabarit inconnu : {preset} (connus : {', '.join(PRESETS)})")
    return LlamaConfig(
        **PRESETS[preset],
        tie_word_embeddings=True,
        rms_norm_eps=1e-5,
        rope_theta=10000.0,
        initializer_range=0.02,
        attention_dropout=0.0,
        # identifiants du tokenizer CamemBERT : <s>=5, </s>=6, <pad>=1
        bos_token_id=5,
        eos_token_id=6,
        pad_token_id=1,
        use_cache=False,
    )


def build_model(preset: str, seed: int = 0) -> LlamaForCausalLM:
    """Tous les pairs partent des mêmes poids : la graine est fixe."""
    import torch

    torch.manual_seed(seed)
    return LlamaForCausalLM(build_config(preset))


def count_parameters(model) -> int:
    # Les embeddings liés ne comptent qu'une fois
    return sum(p.numel() for p in {id(p): p for p in model.parameters()}.values())
