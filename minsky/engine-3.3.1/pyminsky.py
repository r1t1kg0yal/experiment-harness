"""Minsky 3.3.1 has no pyminsky. This has the same calls and sends them to its REST engine, which build.sh makes."""
import json, subprocess
from pathlib import Path
P = subprocess.Popen([str(Path(__file__).parent.parent / 'test-engine/minsky-3.3.1'), '-batch'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)


def ask(path, *args):
    line = path + (' ' + json.dumps(args[0] if len(args) == 1 else list(args)) if args else '')
    P.stdin.write(line + '\n'); P.stdin.flush()
    extra = []
    while True:
        got = P.stdout.readline()
        if not got:
            raise RuntimeError(f'engine stopped at {line}: exit {P.wait()} {extra[-3:]}')
        if got.startswith(path + '=>'):
            got = got[len(path) + 2:].strip()
            if got.startswith('Exception: '):
                raise RuntimeError(f'{line}: {got}')
            return json.loads(got) if got else None
        if got.startswith('Exception: '):
            raise RuntimeError(f'{line}: {got.strip()}')
        extra.append(got)


class Values:
    def keys(self): return list(ask('/dumpValues'))
    def __getitem__(self, k):
        class V:
            value = staticmethod(lambda: ask('/dumpValues')[k])
        return V


class Node:
    def __init__(self, path): self.__dict__['path'] = path
    def __getattr__(self, name):
        if name == '_properties': return lambda: ask(self.path)
        return Node(f'{self.path}/{name}')
    def __call__(self, *a):
        a = tuple(x for x in a)
        return ask(self.path, *a)
    def __len__(self):
        n = ask(self.path + '/@size')
        return n if isinstance(n, int) else 0
    def __getitem__(self, k):
        if k >= len(self): raise IndexError(k)
        return Node(f'{self.path}/@elem/{k}')


class Root(Node):
    variableValues = Values()


minsky = Root('/minsky')
