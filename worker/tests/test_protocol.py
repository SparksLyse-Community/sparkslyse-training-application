import io
import time
from pathlib import Path

from sparkslyse_worker import config, hardware, protocol

ROOT = Path(__file__).resolve().parents[2]


def test_parse_command_accepts_known_commands():
    assert protocol.parse_command('{"command": "pause"}') == {"command": "pause"}
    assert protocol.parse_command('{"command": "set_vram_limit", "gib": 6}')["gib"] == 6


def test_parse_command_rejects_garbage():
    for line in ("", "   ", "pause", "[1, 2]", '{"command": "rm -rf"}', '{"cmd": "pause"}'):
        assert protocol.parse_command(line) is None


def test_reader_queues_commands_then_stops_on_eof():
    reader = protocol.CommandReader(io.StringIO('{"command": "pause"}\nn\'importe quoi\n{"command": "resume"}\n'))
    assert reader.closed.wait(2)
    time.sleep(0.05)
    commands = [c["command"] for c in reader.poll()]
    assert commands == ["pause", "resume", "stop"]


def test_run_toml_loads_and_fingerprint_is_stable():
    cfg = config.load(ROOT / "run.toml")
    assert cfg.run.id == "sparkslyse-336m-v1"
    assert cfg.model.preset == "336m"
    first = cfg.fingerprint()
    cfg.run.initial_peers = ["/ip4/1.2.3.4/tcp/31337/p2p/Qm"]
    cfg.checkpoint.local_every = 99
    assert cfg.fingerprint() == first, "les pairs d'entrée et les intervalles ne changent pas le run"
    cfg.optim.lr = 1e-3
    assert cfg.fingerprint() != first


def _hw(device="cuda", vram=24.0, bf16=True):
    return hardware.Hardware(device, "GPU", vram, bf16, False, 8, 100.0)


def test_batch_plan_scales_with_vram():
    big = hardware.plan_batch(_hw(vram=24), "336m")
    small = hardware.plan_batch(_hw(vram=6), "336m")
    assert big.micro_batch > small.micro_batch
    assert not big.gradient_checkpointing and small.gradient_checkpointing
    assert big.amp_dtype == "bfloat16"
    assert hardware.plan_batch(_hw(bf16=False), "336m").amp_dtype == "float16"


def test_vram_limit_caps_the_plan():
    assert hardware.plan_batch(_hw(vram=24), "336m", vram_limit_gib=8).gradient_checkpointing


def test_cpu_plan_has_no_amp():
    plan = hardware.plan_batch(_hw(device="cpu", vram=0, bf16=False), "debug")
    assert plan.amp_dtype is None and plan.batch_size_per_step >= 8
