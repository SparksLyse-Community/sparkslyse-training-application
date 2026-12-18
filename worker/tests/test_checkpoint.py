import json

import pytest
import torch

from sparkslyse_worker import checkpoint


def _save(directory, epoch, fingerprint="abc", keep=2):
    return checkpoint.save(
        directory,
        epoch=epoch,
        model_state={"w": torch.full((2,), float(epoch))},
        optimizer_state={"state": {}, "param_groups": []},
        fingerprint=fingerprint,
        loss=1.0 / (epoch + 1),
        keep=keep,
    )


def test_save_writes_pt_and_json(tmp_path):
    info = _save(tmp_path, 7)
    assert info.epoch == 7
    assert (tmp_path / "ckpt-000007.pt").exists()
    meta = json.loads((tmp_path / "ckpt-000007.json").read_text())
    assert meta["epoch"] == 7 and meta["fingerprint"] == "abc"
    assert not list(tmp_path.glob("*.tmp"))


def test_rotation_keeps_most_recent(tmp_path):
    for epoch in (3, 10, 6, 12):
        _save(tmp_path, epoch, keep=2)
    assert [c.epoch for c in checkpoint.list_checkpoints(tmp_path)] == [12, 10]
    assert not (tmp_path / "ckpt-000003.json").exists()


def test_load_latest_skips_corrupted_file(tmp_path):
    _save(tmp_path, 4, keep=5)
    _save(tmp_path, 8, keep=5)
    (tmp_path / "ckpt-000008.pt").write_bytes(b"coupure de courant")
    payload = checkpoint.load_latest(tmp_path, "abc")
    assert payload["epoch"] == 4
    assert payload["model"]["w"][0].item() == 4.0


def test_load_latest_ignores_other_runs(tmp_path):
    _save(tmp_path, 9, fingerprint="autre-run", keep=5)
    _save(tmp_path, 2, fingerprint="abc", keep=5)
    assert checkpoint.load_latest(tmp_path, "abc")["epoch"] == 2
    assert checkpoint.load_latest(tmp_path, "inconnu") is None


def test_rotate_removes_leftover_tmp(tmp_path):
    (tmp_path / "ckpt-000001.pt.tmp").write_bytes(b"x")
    _save(tmp_path, 1)
    assert not list(tmp_path.glob("*.tmp"))


def test_missing_directory_lists_nothing(tmp_path):
    assert checkpoint.list_checkpoints(tmp_path / "absent") == []
    assert checkpoint.load_latest(tmp_path / "absent", "abc") is None


@pytest.mark.parametrize(
    "local, swarm, expected",
    [
        (None, None, "fresh"),
        (None, 0, "fresh"),
        (None, 12, "peers"),
        (10, None, "local"),
        (10, 0, "local"),
        (10, 10, "local"),
        (10, 11, "peers"),
        (30, 12, "local"),
    ],
)
def test_choose_source(local, swarm, expected):
    assert checkpoint.choose_source(local, swarm) == expected
