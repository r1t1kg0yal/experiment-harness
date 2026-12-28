"""
Several sessions on mky.py and GUIDE.md at once, each in a folder and branch of its own. Run without arguments for a menu.

    worktree.py list              every session: what it has that main does not, and whether it is ready to land
    worktree.py new canvas        a folder and branch called canvas, from main, with the test engines
    worktree.py prepare canvas    take main in, rebuild every .mky, run qa.py full against main (about 5 min)
    worktree.py land canvas       move main forward to what prepare tested, and push it
    worktree.py remove canvas     delete the folder and branch once they have landed

The main folder is only for landing. prepare can be run in several sessions at once; land refuses if main has moved since.
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path


def stop(text):
    raise SystemExit(text)


def git(place, *args):
    p = subprocess.run(['git', '-C', str(place), *args], capture_output=True, text=True)
    if p.returncode:
        stop(f"git {' '.join(args)} in {place} failed:\n{(p.stdout + p.stderr).strip()}")
    return p.stdout.strip()


COMMON = Path(git(Path(__file__).resolve().parent, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
MAIN = COMMON.parent                                    # the main folder, also when this runs from a worktree
TREES = MAIN.parent / f'{MAIN.name}-wt'
MODELS = 'minsky/mky/demo/*.yml', 'minsky/cases/*/model.yml'      # proof/out is rebuilt by qa.py full


def folder(name):
    place = TREES / name
    if not (place / '.git').exists():
        stop(f"no session called {name}; there are {', '.join(names()) or 'none'}")
    return place


def names():
    return sorted(p.parent.name for p in TREES.glob('*/.git'))


def changes(place):
    return git(place, 'status', '--porcelain').splitlines()


def tested(place):
    """The file that holds the commit prepare last passed; git deletes it with the worktree."""
    return Path(git(place, 'rev-parse', '--path-format=absolute', '--git-dir')) / 'tested'


def is_tested(place):
    return tested(place).exists() and tested(place).read_text() == git(place, 'rev-parse', 'HEAD')


def apart(place):
    """Commits only main has, and commits only this session has."""
    return tuple(map(int, git(place, 'rev-list', '--left-right', '--count', 'main...HEAD').split()))


def settings():
    """A merge keeps this side's .mky, since every one is rebuilt afterwards. Kept in .git, so it holds for every worktree."""
    git(MAIN, 'config', 'merge.ours.driver', 'true')
    path, line = COMMON / 'info/attributes', '*.mky merge=ours'
    text = path.read_text() if path.exists() else ''
    if line not in text.splitlines():
        path.parent.mkdir(exist_ok=True)
        path.write_text(text + ('\n' if text and not text.endswith('\n') else '') + line + '\n')


def new(name):
    if not re.fullmatch(r'[a-z0-9]+(-[a-z0-9]+)*', name) or name == 'main':
        stop('A name is small letters, digits and hyphens, such as canvas or guide-loops.')
    settings()
    if changes(MAIN):
        print(f'The main folder has {len(changes(MAIN))} uncommitted files. They are not in the new session.')
    git(MAIN, 'worktree', 'add', str(TREES / name), '-b', name, 'main')
    subprocess.run(['cp', '-Rc', str(MAIN / 'minsky/test-engine'), str(TREES / name / 'minsky/test-engine')], check=True)
    print(f'{TREES / name}\n\nStart the session with:\n\n  Work only in {TREES / name}\n  Never edit {MAIN}')
    return 0


def prepare(name):
    place = folder(name)
    if changes(place):
        stop(f'{name} has uncommitted files; commit them first:\n' + '\n'.join(changes(place)))
    settings()
    print(f'1/3  taking in {apart(place)[0]} commits from main', flush=True)
    p = subprocess.run(['git', '-C', str(place), 'merge', '--no-edit', 'main'], capture_output=True, text=True)
    if p.returncode:
        stop(f'{p.stdout}{p.stderr}\nSettle these in {place}, commit, and run prepare again.')
    if not apart(place)[1]:
        stop(f'{name} has nothing that main does not.')
    print('2/3  rebuilding the models', flush=True)
    for model in sorted(m for pattern in MODELS for m in place.glob(pattern)):
        subprocess.run([sys.executable, str(place / 'minsky/mky/mky.py'), 'build', str(model), '-o', str(model.with_suffix('.mky'))], check=True, stdout=subprocess.DEVNULL)
    print('3/3  qa.py full against main\n', flush=True)
    failed = subprocess.run([sys.executable, str(place / 'minsky/qa/qa.py'), 'full', '--before', 'main']).returncode
    if any(c.endswith('.mky') for c in changes(place)):
        git(place, 'add', '*.mky')
        git(place, 'commit', '-m', 'Models rebuilt')
    if failed:
        stop(f'\n{name} is not ready: see what failed above.')
    if changes(place):
        stop(f'\n{name} is not ready: these files changed during the tests:\n' + '\n'.join(changes(place)))
    tested(place).write_text(git(place, 'rev-parse', 'HEAD'))
    print(f"\n{name} is ready to land:\n{git(place, 'log', '--no-merges', '--format=  %h  %s', 'main..HEAD')}")
    return 0


def land(name):
    place = folder(name)
    if changes(place):
        stop(f'{name} has uncommitted files:\n' + '\n'.join(changes(place)))
    if not is_tested(place):
        stop(f'{name} has changed since it was last tested, or never was. Run prepare first.')
    if apart(place)[0]:
        stop('Another session has landed since. Run prepare again.')
    if git(MAIN, 'branch', '--show-current') != 'main' or changes(MAIN):
        stop(f'{MAIN} must be on main with nothing uncommitted.')
    git(MAIN, 'merge', '--ff-only', name)
    print(f"main is now {git(MAIN, 'log', '-1', '--format=%h  %s')}", flush=True)
    git(MAIN, 'push', 'origin', 'main')
    print('Pushed.')
    return 0


def remove(name):
    place = folder(name)
    if apart(place)[1] or changes(place):
        stop(f'{name} has work that is not in main: {apart(place)[1]} commits, {len(changes(place))} uncommitted files.')
    git(MAIN, 'worktree', 'remove', str(place))
    git(MAIN, 'branch', '-d', name)
    print(f'{name} is gone; its work is in main.')
    return 0


def list_():
    rows = [('session', 'new commits', 'behind main', 'uncommitted', 'state')]
    for name in names():
        place = TREES / name
        behind, ahead = apart(place)
        dirty = len(changes(place))
        state = 'nothing to land' if not ahead and not dirty else 'ready to land' if is_tested(place) and not behind and not dirty else 'run prepare' if not dirty else 'working'
        rows.append((name, ahead, behind, dirty, state))
    widths = [max(len(str(r[i])) for r in rows) for i in range(5)]
    for r in rows:
        print('  '.join(str(c).ljust(w) for c, w in zip(r, widths)).rstrip())
    print(f"\nmain  {git(MAIN, 'log', '-1', '--format=%h  %s', 'main')}\n      {len(changes(MAIN))} uncommitted files in {MAIN}")
    return 0


COMMANDS = {'list': list_, 'new': new, 'prepare': prepare, 'land': land, 'remove': remove}


def interactive():
    while True:
        print('\nSessions on mky\n  1  List them\n  2  Start one\n  3  Prepare one to land: take main in, rebuild, test\n  4  Land one and push\n  5  Remove one that has landed\n  q  Quit')
        pick = input('> ').strip().lower()
        if pick in ('q', ''):
            return 0
        try:
            if pick == '1':
                list_()
            elif pick == '2':
                new(input('Name, such as canvas: ').strip())
            elif pick in ('3', '4', '5'):
                print('  ' + '\n  '.join(names() or ['there are none']))
                {'3': prepare, '4': land, '5': remove}[pick](input('Which: ').strip())
            else:
                print('Pick a number from the list.')
        except SystemExit as e:
            print(e)


def main():
    if len(sys.argv) == 1:
        return interactive()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='command', required=True)
    for name in COMMANDS:
        p = sub.add_parser(name)
        if name != 'list':
            p.add_argument('name')
    a = vars(ap.parse_args())
    return COMMANDS[a.pop('command')](**a)


if __name__ == '__main__':
    sys.exit(main())
