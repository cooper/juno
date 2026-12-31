# MONITOR and extended-monitor.
from lib.harness import *
from lib.common import *

@test
def monitor_isupport_and_duplicates():
    c = client('ma', A, caps=[])
    c.send('VERSION')
    lines = c.read(1)
    assert find(lines, lambda l: ' 005 ' in l and 'MONITOR' in l), 'MONITOR token missing'
    t = nick('mt')
    c.send(f'MONITOR + {t},{t}')
    c.read(0.5)
    c.send('MONITOR L')
    lst = find(c.read(0.8), lambda l: ' 732 ' in l)
    assert lst and lst[0].split(' :', 1)[1].lower().split(',').count(t.lower()) == 1, lst

@test
def monitor_skips_empty_targets():
    c = client('me', A, caps=[])
    t1, t2 = nick('mt'), nick('mt')
    c.send(f'MONITOR + {t1},,{t2},')
    c.read(0.5)
    c.send('MONITOR L')
    lst = find(c.read(0.8), lambda l: ' 732 ' in l)
    got = ','.join(l.split(' :', 1)[1] for l in lst).lower().split(',')
    assert sorted(got) == sorted([t1.lower(), t2.lower()]), lst

@test
def monitor_quit_is_offline_and_remove_is_per_user():
    tn = nick('mq')
    w1 = client('mw', A, caps=[])
    w2 = client('mw', A, caps=[])
    w3 = client('mw', B, caps=[])
    for w in (w1, w2, w3):
        w.send(f'MONITOR + {tn}')
    drain(w1, w2, w3)
    t = C(tn, A)
    l1, l2, l3 = drain(w1, w2, w3, t=1.2)
    for l in (l1, l2, l3):
        assert find(l, lambda x: ' 730 ' in x and tn in x), f'no 730 on signon: {l}'
    w1.send(f'MONITOR - {tn}')
    w1.read(0.3)
    t.send('QUIT :bye')
    l1, l2, l3 = drain(w1, w2, w3, t=1.2)
    assert not find(l1, lambda x: ' 73' in x and tn in x), f'removed watcher still notified: {l1}'
    off = find(l2, lambda x: ' 731 ' in x)
    assert off and off[0].split(' :', 1)[1] == tn, f'quit should be 731 with nick only: {l2}'
    assert not find(l2, lambda x: ' 730 ' in x), f'quit sent 730: {l2}'
    assert find(l3, lambda x: ' 731 ' in x and tn in x), f'remote watcher: {l3}'

@test
def monitor_clear_stops_notifications():
    tn = nick('mc')
    w = client('mx', A, caps=[])
    w.send(f'MONITOR + {tn}')
    w.read(0.5)
    w.send('MONITOR C')
    w.read(0.3)
    t = C(tn, A)
    lw = drain(w, t=1.0)[0]
    assert not find(lw, lambda x: ' 730 ' in x), f'cleared list still notified: {lw}'

EM_CAPS = ['extended-monitor', 'away-notify', 'account-notify', 'chghost',
           'setname']

@test
def extended_monitor_notifications():
    assert 'extended-monitor' in CAPS, f'extended-monitor not offered: {CAPS}'
    t = client('et', A, caps=['setname'])
    r = client('er', B, caps=[])
    w = client('ew', A, caps=EM_CAPS)                       # gets everything
    p = client('ep', A, caps=EM_CAPS[1:])                   # no extended-monitor
    n = client('en', A, caps=['extended-monitor'])          # no notify caps
    for c in (w, p, n):
        c.send(f'MONITOR + {t.nick},{r.nick}')
    drain(w, p, n)
    cmds = ('AWAY', 'ACCOUNT', 'CHGHOST', 'SETNAME', 'QUIT', 'JOIN')

    t.send('AWAY :gone')
    lw, lp, ln = drain(w, p, n)
    away = from_nick(lw, t.nick, 'AWAY')
    assert away and params_of(away[0]) == ['gone'], f'no AWAY: {lw}'
    assert not from_nick(lp, t.nick, *cmds), f'watcher without the cap: {lp}'
    assert not from_nick(ln, t.nick, *cmds), f'watcher without away-notify: {ln}'

    t.send('AWAY')
    lw = drain(w)[0]
    away = from_nick(lw, t.nick, 'AWAY')
    assert away and params_of(away[0]) == [], f'no AWAY on return: {lw}'

    t.send('SETNAME :Watched Name')
    lw = drain(w)[0]
    assert from_nick(lw, t.nick, 'SETNAME'), f'no SETNAME: {lw}'

    t.send(f'MODE {t.nick} -x')                             # +x on connect
    lw, lp = drain(w, p)
    chg = from_nick(lw, t.nick, 'CHGHOST')
    assert len(chg) == 1, f'no CHGHOST: {lw}'
    assert not from_nick(lw, t.nick, 'QUIT', 'JOIN'), f'host change emulated: {lw}'
    assert not from_nick(lp, t.nick, *cmds), f'watcher without the cap: {lp}'

    r.send('AWAY :far away')
    lw = drain(w, t=1.2)[0]
    away = from_nick(lw, r.nick, 'AWAY')
    assert away and params_of(away[0]) == ['far away'], f'remote target: {lw}'

    w.send(f'MONITOR - {t.nick}')
    w.read(0.3)
    t.send('AWAY :again')
    lw = drain(w)[0]
    assert not from_nick(lw, t.nick, *cmds), f'removed watcher still told: {lw}'

@test
def extended_monitor_once_with_shared_channel():
    t = client('es', A, caps=[])
    w = client('ex', A, caps=EM_CAPS)
    join(f'#em{next(_n)}', t, w)
    w.send(f'MONITOR + {t.nick}')
    w.read(0.5)
    t.send('AWAY :here and there')
    lw = drain(w)[0]
    assert len(from_nick(lw, t.nick, 'AWAY')) == 1, f'not exactly one AWAY: {lw}'

@test
def extended_monitor_account():
    t = client('ea', A, caps=[])
    w = client('ey', A, caps=EM_CAPS)
    w.send(f'MONITOR + {t.nick}')
    w.read(0.5)
    f = Fake()
    try:
        uid = f.uid(t.nick)
        f.send(f':9 SASLSET a.test {uid} * * * emacct')
        lw = drain(w)[0]
        acct = from_nick(lw, t.nick, 'ACCOUNT')
        assert acct and params_of(acct[0]) == ['emacct'], f'no login: {lw}'
        f.send(f':9 SASLSET a.test {uid} * * * *')
        lw = drain(w)[0]
        acct = from_nick(lw, t.nick, 'ACCOUNT')
        assert acct and params_of(acct[0]) == ['*'], f'no logout: {lw}'
    finally:
        f.close()
