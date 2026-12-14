"""auto-sim CLI: nTop case -> mesh -> operator review -> grouped mesh export.

One case = one folder under ``cases/`` (versions v1, v2, ...)::

    python run.py --case v1                      # run / resume case v1
    python run.py --case v1 --only intake,build   # just rebuild the notebook
    python run.py --case v1 --from review_geom    # reopen the review gate
    python run.py --case v2 --new --notebook "D:\\some\\geom.ntop"   # import a notebook

Adding a case by hand is also fine::

    cases\\v2\\input\\geom.ntop      <- drop your geometry notebook here
    python run.py --case v2          <- case.yaml is created on that first run

Everything below ``cases/`` stays ASCII: the case id becomes the folder name, so
keep it to letters, digits, ``-`` and ``_``.  The notebook itself may come from a
Chinese path; ``--new --notebook`` copies it to ``input/geom.ntop``.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

def _app_root() -> Path:
    """Repo root in source mode; the EXE folder when frozen by PyInstaller."""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


ROOT = _app_root()
sys.path.insert(0, str(ROOT))

from core.engine import Engine, dir_label, set_dir_lang  # noqa: E402
from core import cfg  # noqa: E402

DEFAULT_WF = ROOT / 'workflows' / 'ntop_review.yaml'
CASE_ROOT = ROOT / 'cases'


def _case_dir(raw: str) -> Path:
    """``--case v1`` lives under cases/; an absolute path is used as given."""
    p = Path(raw)
    if p.is_absolute():
        return p
    if len(p.parts) > 1:            # e.g. cases\v1 or selftest\smoke
        return (ROOT / p).resolve()
    return (CASE_ROOT / p).resolve()


def _existing_cases() -> list[str]:
    if not CASE_ROOT.is_dir():
        return []
    return sorted(d.name for d in CASE_ROOT.iterdir()
                  if d.is_dir() and (d / 'input').is_dir())


def _print_case_help() -> int:
    cases = _existing_cases()
    print('no case selected.')
    print('\ncases/ right now:', ', '.join(cases) if cases else '(empty)')
    print("""
two ways to add your .ntop:

  A) let the tool copy it in (notebook may live on a Chinese path):

       python run.py --case v2 --new --notebook "D:\\some\\your_geometry.ntop"

     it becomes cases\\v2\\input\\geom.ntop and cases\\v2\\case.yaml is written.

  B) put the file there yourself, then just run the case:

       copy your notebook to:  cases\\v2\\input\\geom.ntop
       python run.py --case v2

     case.yaml is created on the first run; it prints the body names found in
     your notebook so you can set export.bodies (fluid / solid).

then:
       python run.py --case v2               # mesh -> nTop review gate -> export
       python run.py --case v2 --from review_geom   # reopen the gate, no re-mesh
""")
    return 3


def _scaffold_in_place(case_dir: Path) -> int:
    """``cases/<id>/input/geom.ntop`` exists but case.yaml does not."""
    from new_case import describe_bodies, scaffold
    ok = scaffold(case_dir)
    if ok != 0:
        return ok
    nb = case_dir / 'input' / 'geom.ntop'
    print('\nbodies found in your notebook (use these in export.bodies):')
    for line in describe_bodies(nb):
        print('  ', line)
    print('\nnext: check', case_dir / 'case.yaml', '(mesh sizes, export.bodies), then')
    print('      python run.py --case', case_dir.name if case_dir.parent == CASE_ROOT
          else case_dir)
    return 1


def _approve(args) -> int:
    """Bind an operator decision to the artifact digests of the pending request."""
    import json
    from datetime import datetime
    run_dir = _case_dir(args.case)
    set_dir_lang((cfg.load_params(Path(args.params) if args.params
                                 else run_dir / 'case.yaml').get('ui') or {}).get('dir_labels'))
    review_dir = run_dir / dir_label('30_review')
    req_path = review_dir / f'request_{args.approve}.json'
    if not req_path.exists():
        print(f'no pending request: {req_path}')
        return 3
    req = json.loads(req_path.read_text(encoding='utf-8'))
    appr = {'approved': True, 'reviewer': args.reviewer,
            'ts': datetime.now().isoformat(timespec='seconds'),
            'artifacts': {a['path']: a['sha256'] for a in req['artifacts']}}
    out = review_dir / f'approval_{args.approve}.json'
    out.write_text(json.dumps(appr, indent=2, ensure_ascii=False), encoding='utf-8')
    print(f'approved {args.approve} -> {out}')
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog='auto-sim')
    ap.add_argument('--case', default=None,
                    help='case folder under cases/ (e.g. v1); omit to see how to add one')
    ap.add_argument('--params', default=None,
                    help='params file (default <case>/case.yaml, else params.template.yaml)')
    ap.add_argument('--workflow', default=str(DEFAULT_WF))
    ap.add_argument('--only', help='comma separated stage ids')
    ap.add_argument('--from', dest='from_stage', help='start at this stage (inclusive)')
    ap.add_argument('--force', action='store_true', help='re-run stages already done')
    ap.add_argument('--approve', metavar='KIND', help='approve a pending review, e.g. geom')
    ap.add_argument('--reviewer', default='operator')
    ap.add_argument('--check-env', action='store_true',
                    help='resolve nTopCL / nTop GUI / Fluent paths and exit')
    ap.add_argument('--new', action='store_true',
                    help='scaffold cases/<case> (no run); combine with --notebook/--template-case')
    ap.add_argument('--notebook', help='with --new: bodies-only notebook to copy into input/geom.ntop')
    ap.add_argument('--template-case', help='with --new: copy settings from this existing case')
    args = ap.parse_args(argv)

    if args.check_env:
        from core import paths
        data = paths.check()
        for key in ('ntopcl', 'ntop', 'fluent'):
            if data.get(key):
                print(f'{key:<8} OK  {data[key]}')
            else:
                print(f'{key:<8} MISSING')
                print(data.get(f'{key}_error') or '')
        return 0 if all(data.get(k) for k in ('ntopcl', 'ntop', 'fluent')) else 1

    if not args.case:
        return _print_case_help()

    case_dir = _case_dir(args.case)
    args.case = str(case_dir)
    if args.new:
        from new_case import describe_bodies, scaffold
        rc = scaffold(case_dir, notebook=args.notebook,
                      template_case=args.template_case, params=args.params)
        nb = case_dir / 'input' / 'geom.ntop'
        if rc == 0 and nb.exists():
            print('\nbodies found in your notebook (use these in export.bodies):')
            for line in describe_bodies(nb):
                print('  ', line)
            print('\nset mesh sizes / export.bodies in', case_dir / 'case.yaml')
        return rc

    if not (case_dir / 'case.yaml').exists():
        if (case_dir / 'input' / 'geom.ntop').exists():
            return _scaffold_in_place(case_dir)
        print(f'case folder not usable: {case_dir}')
        if args.notebook and (case_dir / 'input').is_dir():
            shutil.copy2(args.notebook, case_dir / 'input' / 'geom.ntop')
        return _print_case_help()

    params = Path(args.params) if args.params else case_dir / 'case.yaml'
    if not params.exists():
        params = ROOT / 'params.template.yaml'
    if args.approve:
        args.params = str(params)
        return _approve(args)

    wf_ids = [s['id'] for s in Engine(args.workflow, params, args.case).stages()]
    only = None
    if args.only:
        only = [s.strip() for s in args.only.split(',') if s.strip()]
    elif args.from_stage:
        only = wf_ids[wf_ids.index(args.from_stage):]

    eng = Engine(args.workflow, params, args.case)
    res = eng.run(only=only, force=args.force)
    bad = [k for k, v in res.items() if v.get('status') not in ('done', 'skipped')]
    print('\ncase dir:', args.case)
    for k, v in res.items():
        print(f"  {k:<12} {v.get('status'):<8} {v.get('seconds', '')}s")
    for k in bad:
        st = res[k].get('status')
        if st == 'pending':
            kind = (res[k].get('outputs') or {}).get('review', 'geom')
            print(f'\nhint: {k} is waiting for you in the review window.')
            print(f'      after you finish the nTop edits/export and confirm:'
                  f'  python run.py --case {args.case} --from {k}')
            print(f'      headless equivalent:      '
                  f'  python run.py --case {args.case} --approve {kind}')
        elif st == 'blocked':
            print(f'\nhint: {k} needs earlier stages: {res[k].get("error")}')
            print(f'      run:  python run.py --case {args.case}')
    return 2 if bad else 0


if __name__ == '__main__':
    raise SystemExit(main())
