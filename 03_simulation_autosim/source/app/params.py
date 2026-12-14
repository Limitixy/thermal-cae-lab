"""Compose cases/<id>/case.yaml from an nTop notebook + two parameter tables.

The package has no PyYAML and ``core.cfg`` is a read-only mini parser, so the
composition is described as text surgery on the two templates:

* the nTop table supplies everything except the ``fluent:`` block,
* the Fluent table supplies the ``fluent:`` block (from its top-level
  ``fluent:`` line to the end of the file),
* ``case_id`` and ``input.template`` are rewritten for the chosen notebook.

The merged text is parsed and validated with ``core.cfg`` before it is
written, so typos in either table are reported in the window instead of
failing later inside a stage.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from core import cfg

_FLUENT_BLOCK = re.compile(r'(?ms)^fluent:[ \t]*$.*\Z')
_FLUENT_START = re.compile(r'(?m)^fluent:[ \t]*$')
_CASE_ID = re.compile(r'(?m)^case_id:\s*.*$')
# only the first ``template:`` line (input.template); ``chain_template:``
# does not match because of the leading characters.
_TEMPLATE_LINE = re.compile(r'(?m)^(\s*template:\s*)\S.*$')
_CHAIN_LINE = re.compile(r'(?m)^(\s*chain_template:\s*)(\S.*)$')

_SAFE = re.compile(r'[^A-Za-z0-9._-]+')


class ComposeError(ValueError):
    """Parameter tables cannot be composed into a case."""


def sanitize_id(text: str) -> str:
    """Case folder names must stay ASCII (nTop/Fluent are happier that way)."""
    out = _SAFE.sub('-', (text or '').strip()).strip('-._')
    return out or 'case'


def notebook_name(src: Path) -> str:
    """ASCII-safe file name for the copy inside the case's input/ folder."""
    stem = _SAFE.sub('_', Path(src).stem).strip('._') or 'geom'
    suffix = _SAFE.sub('', Path(src).suffix) or '.ntop'
    return stem + suffix


def _read(path: Path) -> str:
    return Path(path).read_text(encoding='utf-8')


def find_case(root, case_id: str, out_dir=None) -> Path:
    base = Path(out_dir) if out_dir else Path(root) / 'cases'
    return base / sanitize_id(case_id)


def compose_case(root, notebook, ntop_params, fluent_params, case_id=None,
                 out_dir=None) -> dict:
    """Write ``cases/<id>/case.yaml`` + copy the notebook into ``input/``.

    Returns a dict with case_id / case_dir / params / input / warnings.
    Raises ComposeError with a human readable message on bad input.
    """
    root = Path(root)
    notebook = Path(notebook)
    ntop_params = Path(ntop_params)
    fluent_params = Path(fluent_params)

    if not notebook.is_file():
        raise ComposeError(f'nTop 文件不存在: {notebook}')
    if not ntop_params.is_file():
        raise ComposeError(f'nTop 参数表不存在: {ntop_params}')
    if not fluent_params.is_file():
        raise ComposeError(f'Fluent 参数表不存在: {fluent_params}')

    cid = sanitize_id(case_id or notebook.stem)
    case_dir = find_case(root, cid, out_dir)
    input_dir = case_dir / 'input'
    input_dir.mkdir(parents=True, exist_ok=True)

    target = input_dir / notebook_name(notebook)
    shutil.copyfile(notebook, target)

    ntext = _read(ntop_params)
    # a merged nTop table may already carry a fluent: block -> replace it
    ntext = _FLUENT_BLOCK.sub('', ntext)
    ntext = _CASE_ID.sub(f'case_id: {cid}', ntext, count=1)
    ntext = _TEMPLATE_LINE.sub(rf'\1input/{target.name}', ntext, count=1)

    # The chain template is resolved relative to the case folder, but the
    # output folder can live anywhere; copy the package chain next to the
    # case and point at it, so cases stay self-contained.
    chain_match = _CHAIN_LINE.search(ntext)
    if chain_match:
        raw_chain = chain_match.group(2).strip()
        chain_src = Path(raw_chain)
        if not chain_src.is_absolute():
            package_chain = root / 'templates' / chain_src.name
            if package_chain.is_file():
                local_chain = case_dir / chain_src.name
                shutil.copyfile(package_chain, local_chain)
                ntext = _CHAIN_LINE.sub(rf'\1{local_chain.name}', ntext, count=1)

    ftext = _read(fluent_params)
    m = _FLUENT_START.search(ftext)
    if not m:
        raise ComposeError('Fluent 参数表中没有找到顶层的 "fluent:" 段')
    fblock = ftext[m.start():]

    merged = ntext.rstrip() + '\n\n' + fblock.strip('\n') + '\n'

    try:
        data = cfg.parse(merged)
    except Exception as exc:  # noqa: BLE001 - parsed text is user supplied
        raise ComposeError(f'参数表合并失败: {exc}') from exc
    if not isinstance(data, dict):
        raise ComposeError('参数表合并后不是键值结构')
    resolved, errs, warns = cfg.validate(dict(data))
    if errs:
        raise ComposeError('参数校验失败:\n  - ' + '\n  - '.join(errs))

    params_path = case_dir / 'case.yaml'
    params_path.write_text(merged, encoding='utf-8')
    return {
        'case_id': cid,
        'case_dir': str(case_dir),
        'params': str(params_path),
        'input': str(target),
        'warnings': list(warns),
        'resolved': resolved,
    }
