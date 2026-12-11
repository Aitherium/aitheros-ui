"""Wesyn Security, AitherZeal LoRA & Company Brain tool pack registration."""

from __future__ import annotations

from importlib import util
from pathlib import Path


def _load_tools_module():
    tools_path = Path(__file__).resolve().parent / "tools.py"
    spec = util.spec_from_file_location("wesyn_pack_tools", tools_path)
    mod = util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


_MOD = _load_tools_module()

TOOLS = [
    _MOD.wesyn_whoami,
    _MOD.wesyn_threat_status,
    _MOD.wesyn_threat_advisories,
    _MOD.wesyn_threat_advisory_detail,
    _MOD.wesyn_threat_feed,
    _MOD.wesyn_threat_rulepacks,
    _MOD.wesyn_brain_query,
    _MOD.wesyn_public_feed,
    _MOD.wesyn_aitherzeal_setup,
    _MOD.wesyn_lora_train,
    _MOD.wesyn_lora_convert,
    _MOD.wesyn_lora_list,
    _MOD.wesyn_lora_apply,
    _MOD.wesyn_lora_prove,
    _MOD.wesyn_lora_targets,
    _MOD.wesyn_bench_run,
]


def register(registry) -> int:
    """Register all 16 Wesyn tools with an awdk ToolRegistry or callable."""
    count = 0
    for fn in TOOLS:
        try:
            if hasattr(registry, "register_function"):
                registry.register_function(fn)
            elif hasattr(registry, "register"):
                registry.register(fn)
            elif callable(registry):
                registry(fn)
            else:
                continue
            count += 1
        except Exception:
            continue
    return count
