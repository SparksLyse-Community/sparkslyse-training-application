"""Flux de séquences d'entraînement.

Gabarit "336m" : Wikipédia fr et en en streaming, alternées, tokenisées puis
mises bout à bout en séquences de seq_len tokens, séparées par </s>. Rien n'est
téléchargé à l'avance. Chaque pair mélange avec sa propre graine pour ne pas voir
les mêmes articles que les autres au même moment.

Gabarit "debug" : séquences synthétiques qu'un petit modèle apprend en quelques
minutes sur CPU. Elles servent aux tests de l'essaim, sans réseau vers le Hub.
"""

from __future__ import annotations

from collections.abc import Iterator

import torch

from .config import RunConfig

SHUFFLE_BUFFER = 10_000


def synthetic_batches(batch: int, seq_len: int, vocab: int, seed: int) -> Iterator[torch.Tensor]:
    """Suites arithmétiques modulo vocab : chaque token se déduit des deux précédents."""
    gen = torch.Generator().manual_seed(seed)
    positions = torch.arange(seq_len)
    while True:
        start = torch.randint(3, vocab, (batch, 1), generator=gen)
        step = torch.randint(1, 8, (batch, 1), generator=gen)
        yield (start + step * positions) % vocab


def load_tokenizer(cfg: RunConfig):
    from transformers import AutoTokenizer

    return AutoTokenizer.from_pretrained(cfg.model.tokenizer, subfolder=cfg.model.tokenizer_subfolder or None)


def text_stream(cfg: RunConfig, seed: int) -> Iterator[str]:
    from datasets import interleave_datasets, load_dataset

    parts = [
        load_dataset(cfg.data.dataset, subset, split="train", streaming=True).select_columns(["text"])
        for subset in cfg.data.subsets
    ]
    mixed = interleave_datasets(parts, seed=seed, stopping_strategy="all_exhausted")
    epoch = 0
    while True:
        mixed.set_epoch(epoch)
        for row in mixed.shuffle(seed=seed, buffer_size=SHUFFLE_BUFFER):
            yield row["text"]
        epoch += 1


def packed_batches(cfg: RunConfig, batch: int, seed: int, tokenizer=None) -> Iterator[torch.Tensor]:
    tokenizer = tokenizer or load_tokenizer(cfg)
    seq_len = cfg.data.seq_len
    eos = tokenizer.eos_token_id
    buffer: list[int] = []
    rows: list[list[int]] = []
    for text in text_stream(cfg, seed):
        buffer.extend(tokenizer(text, add_special_tokens=False).input_ids)
        buffer.append(eos)
        while len(buffer) >= seq_len:
            rows.append(buffer[:seq_len])
            del buffer[:seq_len]
            if len(rows) == batch:
                yield torch.tensor(rows, dtype=torch.long)
                rows = []


def batches(cfg: RunConfig, batch: int, seed: int) -> Iterator[torch.Tensor]:
    if cfg.model.preset == "debug":
        from .model import PRESETS

        p = PRESETS["debug"]
        return synthetic_batches(batch, min(cfg.data.seq_len, p["max_position_embeddings"]), p["vocab_size"], seed)
    return packed_batches(cfg, batch, seed)


def rows(cfg: RunConfig, seed: int) -> Iterator[torch.Tensor]:
    """Une séquence à la fois : le worker peut changer de taille de lot sans relancer le flux."""
    for batch in batches(cfg, 1, seed):
        yield batch[0]
