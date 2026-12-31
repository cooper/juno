# Restarting and reloading the test servers. These disturb every connection, so they run after everything else.
from lib.harness import *
from lib.common import *
from lib.accounts import *

LAST = True   # run after every other file

@test
def reload_by_hup_signal():
    if not LOG:
        raise Skip('JUNO_TEST_LOG is not set')
    import signal
    run = os.path.dirname(os.path.dirname(os.path.dirname(LOG)))
    hup = os.path.join(run, 'etc', 'HUP')
    with open(os.path.join(run, 'etc', 'juno.pid')) as f:
        pid = int(f.read().strip())
    c = client('rl', A, caps=[])
    pos = log_size()
    with open(hup, 'w') as f:
        f.write('reload\n')
    os.kill(pid, signal.SIGHUP)
    deadline = time.time() + 30
    while time.time() < deadline and 'by a HUP signal' not in log_since(pos):
        time.sleep(0.3)
    log = log_since(pos)
    assert 'reloaded by a HUP signal' in log, f'no reload notice: {log[-800:]}'
    assert 'Rehash success' not in log, f'it rehashed instead: {log[-800:]}'
    assert not os.path.exists(hup), 'etc/HUP was left behind'
    assert alive(c), 'a client connected before the reload was dropped'
    assert alive(client('rm', A, caps=[])), 'no new connections after the reload'
    assert not re.search(r'uncaught exception|DIE:', log), log[-800:]

# kill c.test without letting it shut down, start it again in the same
# directory, and wait until it takes clients
def restart_c():
    import signal, subprocess, atexit
    run = os.path.dirname(os.path.dirname(os.path.dirname(C_LOG)))
    with open(os.path.join(run, 'etc', 'juno.pid')) as f:
        pid = int(f.read().strip())
    os.kill(pid, signal.SIGKILL)
    time.sleep(1)
    with open(os.path.join(run, 'out.log'), 'ab') as out:
        p = subprocess.Popen(['perl', 'bin/ircd', run, 'NOFORK'], cwd=run,
                             stdout=out, stderr=subprocess.STDOUT)
    atexit.register(p.kill)
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            if alive(client('rs', C_PORT, caps=[])):
                return
        except Exception:
            time.sleep(0.5)
    raise AssertionError('c.test did not come back after the restart')

@test
def permanent_channel_survives_restart():
    # a permanent channel comes back after a restart, empty, with its time,
    # modes, list entries and topic. one that stopped being permanent doesn't.
    need_c()
    if not C_LOG:
        raise Skip('JUNO_TEST_C_LOG is not set')
    o = oper('pc', C_PORT)
    o.send('JOIN #kept')
    o.wait(' 366 ')
    o.send('MODE #kept +Pkl sekrit 20')
    o.wait(' MODE #kept ')
    o.send('MODE #kept +b bad!*@*')
    o.wait(' MODE #kept ')
    o.send('TOPIC #kept :kept across restarts')
    o.wait(' TOPIC #kept ')
    o.send('MODE #kept')
    created = wait_for(o, lambda l: ' 329 ' in l).split()[-1]
    o.send('JOIN #gone')
    o.wait(' 366 ')
    o.send('MODE #gone +P')
    o.wait(' MODE #gone ')
    o.send('MODE #gone -P')
    o.wait(' MODE #gone ')
    o.send('PART #kept')
    o.send('PART #gone')
    o.wait(' PART #gone')
    o.sock.close()

    restart_c()

    c = client('pj', C_PORT, caps=[])
    def reply(cmd, until):
        mark = len(c.log)
        c.send(cmd)
        c.wait(until)
        return {l.split()[1]: l for l in c.log[mark:]}
    got = reply('JOIN #kept sekrit', ' 366 ')
    assert got.get('332', '').endswith(':kept across restarts'), f'topic: {got}'
    assert got['353'].split(':')[-1].split() == [c.nick], f'names: {got}'
    got = reply('MODE #kept', ' 329 ')
    modes = got['324'].split()
    assert set('Pkl') <= set(modes[4]) and 'sekrit' in modes and '20' in modes, \
        f'modes: {modes}'
    assert got['329'].split()[-1] == created, 'channel time changed'
    ban = reply('MODE #kept +b', ' 368 ')['367'].split()
    assert ban[4] == 'bad!*@*' and ban[5].startswith(o.nick + '!'), f'ban: {ban}'

    reply('JOIN #gone', ' 366 ')
    modes = reply('MODE #gone', ' 329 ')['324'].split()
    assert 'P' not in modes[4], f'#gone came back: {modes}'

@test
def backup_restores_onto_a_fresh_server():
    # bin/backup copies c.test's database while it runs. a fresh server,
    # f.test, with its own name and ports, started from the copy has the
    # accounts and permanent channels c.test had then, and nothing newer.
    need_c()
    if not C_LOG:
        raise Skip('JUNO_TEST_C_LOG is not set')
    import shutil, subprocess, atexit
    run = os.path.dirname(os.path.dirname(os.path.dirname(C_LOG)))
    f = os.path.join(os.path.dirname(run), 'f')
    copy = os.path.join(os.path.dirname(run), 'backup.db')

    # an account and a permanent channel
    act = nick('bk')
    s, _, ls = register(C_PORT, f'{act} * hunter2hunter2')
    assert reg_reply(ls, 'SUCCESS'), f'register: {ls}'
    s.close()
    o = oper('bk', C_PORT)
    o.send('JOIN #backup')
    o.wait(' 366 ')
    o.send('MODE #backup +P')
    o.wait(' MODE #backup ')
    o.send('TOPIC #backup :from the backup')
    o.wait(' TOPIC #backup ')

    got = subprocess.run(['perl', os.path.join(run, 'bin', 'backup'), run, copy],
                         capture_output=True, text=True, timeout=60)
    assert got.returncode == 0, f'backup failed: {got.stdout}{got.stderr}'
    assert 'Backed up' in got.stdout, got.stdout
    assert os.stat(copy).st_mode & 0o077 == 0, 'others can read the copy'
    got = subprocess.run(['perl', os.path.join(run, 'bin', 'backup'), run, copy],
                         capture_output=True, text=True, timeout=60)
    assert got.returncode != 0 and 'already exists' in got.stderr, \
        f'overwrote the copy: {got.stdout}{got.stderr}'

    # registered after the backup, so not in the copy
    later = nick('bk')
    s, _, ls = register(C_PORT, f'{later} * hunter2hunter2')
    assert reg_reply(ls, 'SUCCESS'), f'register: {ls}'
    s.close()

    # f.test: c.test's configuration with its own name, id and port
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    sock.close()
    for d in ('etc', 'db', os.path.join('var', 'log')):
        os.makedirs(os.path.join(f, d))
    for x in ('bin', 'lib', 'modules', 'VERSION'):
        os.symlink(os.path.realpath(os.path.join(run, x)), os.path.join(f, x))
    for x in ('default.conf', 'class.conf', 'ircd.motd.example'):
        shutil.copy(os.path.join(run, 'etc', x), os.path.join(f, 'etc', x))
    with open(c_conf()) as fh:
        conf = fh.read()
    conf, n1 = re.subn(r"^(\s*name\s*=\s*)'c\.test'", r"\1'f.test'", conf, flags=re.M)
    conf, n2 = re.subn(r'^(\s*id\s*=\s*)2[ \t]*$', r'\g<1>5', conf, flags=re.M)
    conf, n3 = re.subn(r'^(\s*)port\s*=\s*\[.*\][ \t]*$', rf'\1port = [ {port} ]',
                       conf, flags=re.M)
    conf, n4 = re.subn(r'^\s*ts6port\s*=.*\n', '', conf, flags=re.M)
    assert (n1, n2, n3, n4) == (1, 1, 1, 1), \
        f"c.test's configuration isn't as expected: {(n1, n2, n3, n4)}"
    with open(os.path.join(f, 'etc', 'ircd.conf'), 'w') as fh:
        fh.write(conf)
    shutil.copy(copy, os.path.join(f, 'db', 'conf.db'))

    with open(os.path.join(f, 'out.log'), 'ab') as out:
        p = subprocess.Popen(['perl', 'bin/ircd', f, 'NOFORK'], cwd=f,
                             stdout=out, stderr=subprocess.STDOUT)
    atexit.register(p.kill)
    try:
        deadline, up = time.time() + 60, False
        while time.time() < deadline and not up:
            try:
                up = alive(client('fs', port, caps=[]))
            except Exception:
                time.sleep(0.5)
        assert up, 'f.test did not start'

        assert plain_ok(port, act, 'hunter2hunter2'), 'the account is not there'
        assert not plain_ok(port, later, 'hunter2hunter2'), \
            'an account registered after the backup is there'

        c = client('fj', port, caps=[])
        mark = len(c.log)
        c.send('JOIN #backup')
        c.wait(' 366 ')
        got = {l.split()[1]: l for l in c.log[mark:]}
        assert got.get('332', '').endswith(':from the backup'), f'topic: {got}'
        mark = len(c.log)
        c.send('MODE #backup')
        c.wait(' 324 ')
        modes = find(c.log[mark:], lambda l: ' 324 ' in l)[0].split()
        assert 'P' in modes[4], f'#backup is not permanent: {modes}'
    finally:
        p.kill()
        p.wait()

@test
def reload_keeps_accounts():
    # c.test runs Account, the SASL agent. reloading it in place must leave
    # SASL working: the old SaslServ and numerics go before the new ones come.
    need_c()
    if not C_LOG:
        raise Skip('JUNO_TEST_C_LOG is not set')
    import signal
    run = os.path.dirname(os.path.dirname(os.path.dirname(C_LOG)))
    with open(os.path.join(run, 'etc', 'juno.pid')) as f:
        pid = int(f.read().strip())
    with open(C_LOG, 'rb') as f:
        pos = len(f.read())
    with open(os.path.join(run, 'etc', 'HUP'), 'w') as f:
        f.write('reload\n')
    os.kill(pid, signal.SIGHUP)
    deadline = time.time() + 60
    log = ''
    while time.time() < deadline and 'by a HUP signal' not in log:
        time.sleep(0.3)
        with open(C_LOG, 'rb') as f:
            log = f.read()[pos:].decode('utf-8', 'replace')
    assert 'reloaded by a HUP signal' in log, f'no reload notice: {log[-800:]}'
    assert 'Initialization canceled' not in log, f'a module failed to load: {log[-1500:]}'
    assert 'nick collision' not in log, f'old SaslServ left behind: {log[-1500:]}'

    # a client that doesn't use SASL still registers.
    assert alive(client('rp', C_PORT, caps=[])), 'no registration after the reload'

    # SASL is still offered, and works.
    s = raw(C_PORT)
    s.sendall(b'CAP LS 302\r\n')
    ls = raw_read(s, 1)
    assert find(ls, lambda l: ' LS ' in l and 'sasl=EXTERNAL,OAUTHBEARER,PLAIN' in l), \
        f'sasl after reload: {ls}'
    s, me, ls = c_register_as('alice', 'app-password-1')
