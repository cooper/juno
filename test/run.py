#!/usr/bin/env python3
# Runs the integration tests in test/cases/ against the servers that test/run.sh
# set up. Every file there is found by itself; there is no list to add a new one to.
#
# usage: run.py [--list] [--wait-link] [file or test name ...]
#
#   run.py                  every test
#   run.py cap monitor      the tests in cases/cap.py and cases/monitor.py
#   run.py cap_req_case_sensitive    one test, by name
#
# a name that is both a file and a test means the file
import os, re, sys, glob, time, importlib, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
sys.path.insert(0, HERE)

from lib import harness

TEST = re.compile(r'^@test\ndef (\w+)\(', re.M)

# the case files and the tests each one has
def cases():
    found = {}
    for path in sorted(glob.glob(os.path.join(HERE, 'cases', '*.py'))):
        name = os.path.basename(path)[:-3]
        if name != '__init__':
            with open(path) as f:
                found[name] = TEST.findall(f.read())
    return found

# a test name has to mean one test
def check_names(found):
    seen = {}
    for name, tests in found.items():
        for t in tests:
            if t in seen:
                sys.exit(f'test {t} is in both cases/{seen[t]}.py and cases/{name}.py')
            seen[t] = name
    return seen

# wait for the servers to be linked
def wait_link():
    end = time.time() + 30
    links = [(harness.A, 'b.test')]
    if os.environ.get('JUNO_TEST_E'):
        links.append((int(os.environ['JUNO_TEST_C']), 'e.test'))
    while time.time() < end:
        links = [l for l in links if not harness.linked(*l)]
        if not links:
            return
        time.sleep(1)
    sys.exit('servers did not link')

def main(args):
    found = cases()
    where = check_names(found)
    if '--wait-link' in args:
        return wait_link()
    if '--list' in args:
        for name, tests in found.items():
            print(f'{name}: {" ".join(tests)}')
        return

    files, tests = [], set()
    for a in args:
        a = re.sub(r'^(test/)?cases/|\.py$', '', a)
        if a in found:
            files.append(a)
        elif a in where:
            tests.add(a)
            files.append(where[a])
        else:
            sys.exit(f'{a} is not a file in test/cases/ or a test in one')
    harness.only.update(tests)
    for f in files:                 # a file named whole runs all of its tests
        if not tests.intersection(found[f]):
            harness.only.update(found[f])
    todo = [n for n in found if not args or n in files]

    # a file that sets LAST = True runs after the others
    def last(name):
        with open(os.path.join(HERE, 'cases', name + '.py')) as f:
            return bool(re.search(r'^LAST = True\b', f.read(), re.M))
    todo.sort(key=last)

    for name in todo:
        print(f'== {name}')
        try:
            importlib.import_module('cases.' + name)
        except Exception as e:
            harness.results.append((name, False, repr(e)))
            print(f'ERROR cases/{name}.py: {e!r}')
            traceback.print_exc()

    print()
    fails = [r for r in harness.results if not r[1]]
    print(f'{len(harness.results) - len(fails)}/{len(harness.results)} passed')
    for name, _, why in fails:
        print(f'  failed: {name}')
    sys.exit(1 if fails else 0)

if __name__ == '__main__':
    main(sys.argv[1:])
