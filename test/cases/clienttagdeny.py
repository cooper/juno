# CLIENTTAGDENY: blocking client-only tags.
from lib.harness import *

# test/run.sh blocks +example/blocked and +example/blocked2 with a list that
# has duplicates, a '+' prefix and an exemption which means nothing without *
@test
def clienttagdeny_isupport_deduped():
    c = client('cd', caps=[])
    c.send('VERSION')
    vals = [t.split('=', 1)[1]
            for l in find(c.read(1), lambda l: ' 005 ' in l)
            for t in strip_tags(l).split(' :')[0].split()[3:]
            if t.startswith('CLIENTTAGDENY=')]
    assert vals == ['example/blocked,example/blocked2'], vals

@test
def clienttagdeny_privmsg_tags_stripped():
    a = client('cpa', A, caps=ALL)
    e = client('cpe', A, caps=ALL)
    c = client('cpc', B, caps=ALL)
    ch = f'#ctd{next(_n)}'
    join(ch, a, e, c)
    a.send(f'@+example/blocked=1;+example/blocked2;+ok=1 PRIVMSG {ch} :hi')
    for who, ls in zip(('echo', 'local', 'remote'), drain(a, e, c, t=1.5)):
        p = find(ls, lambda l: cmd_of(l) == 'PRIVMSG')
        assert p, f'{who} did not get the message: {ls}'
        t = tags_of(p[0])
        assert '+example/blocked' not in t and '+example/blocked2' not in t, \
            f'{who}: blocked tag relayed: {p[0]}'
        assert t.get('+ok') == '1', f'{who}: allowed tag lost: {p[0]}'

@test
def clienttagdeny_tagmsg_with_only_blocked_tags_dropped():
    a = client('cta', A, caps=ALL)
    e = client('cte', A, caps=ALL)
    c = client('ctc', B, caps=ALL)
    ch = f'#ctt{next(_n)}'
    join(ch, a, e, c)
    a.send(f'@+example/blocked=1 TAGMSG {ch}')
    a.send(f'@+example/blocked2 TAGMSG {c.nick}')
    for who, ls in zip(('echo', 'local', 'remote'), drain(a, e, c, t=1.5)):
        assert not find(ls, lambda l: cmd_of(l) == 'TAGMSG'), \
            f'{who}: TAGMSG with only blocked tags sent: {ls}'
    a.send(f'@+example/blocked=1;+typing=active TAGMSG {ch}')
    for who, ls in zip(('echo', 'local', 'remote'), drain(a, e, c, t=1.5)):
        p = find(ls, lambda l: cmd_of(l) == 'TAGMSG')
        assert p, f'{who} did not get the TAGMSG: {ls}'
        t = tags_of(p[0])
        assert t.get('+typing') == 'active' and '+example/blocked' not in t, \
            f'{who}: {p[0]}'

@test
def clienttagdeny_from_server_stripped():
    a = client('cs', A, caps=ALL)
    n = next(_n)
    f = Fake()
    try:
        uid = f.uid(a.nick)
        now = int(time.time())
        f.send(f':9 BURST {now}',
               f':9 UID 9aa {now} + ctdfake{n} u fake.host fake.host 127.0.0.9 :Fake',
               f':9 ENDBURST {now}',
               f'@+example/blocked=x;+ok=1 :9aa PRIVMSG {uid} :from a server')
        p = find(drain(a)[0], lambda l: cmd_of(l) == 'PRIVMSG')
        assert p, 'message from the fake server not delivered'
        t = tags_of(p[0])
        assert '+example/blocked' not in t, f'blocked tag relayed: {p[0]}'
        assert t.get('+ok') == '1', f'allowed tag lost: {p[0]}'
    finally:
        f.close()
