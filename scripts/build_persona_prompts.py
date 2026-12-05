#!/usr/bin/env python3
"""Regenerate standalone persona prompts from the runtime source templates."""
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from cira.branding import render_persona
from cira.personas import snapshot
root=ROOT/'src/cira/resources/prompts'
for persona in ('guided','researcher','evaluator'):
    value=render_persona(snapshot(persona)['persona_prompt'])+'\n'+(root/'presentation.zh.md').read_text(encoding='utf-8')
    target=root/'assembled'/f'system-{persona}.zh.md'
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(value, encoding='utf-8', newline='\n')
    print(target)
